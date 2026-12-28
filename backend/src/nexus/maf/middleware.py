"""MAF middleware: budget enforcement. (Authorizing tool middleware follows in the tools phase.)

Patterns verified by spike S-6: governance failures use MiddlewareTermination carrying a real ChatResponse (never None,
never a plain exception) and record a failure code on RunFailureState for the worker to act on.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from agent_framework import ChatMiddleware, ChatResponse, Message, MiddlewareTermination
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import budget_service as bs
from nexus.domain.budgets import (
    RUN_SCOPE,
    BudgetExceededError,
    Limits,
    Request,
    Reservation,
    UsageUnknownError,
    agent_scope,
)


@dataclass
class RunFailureState:
    """Shared per run. The worker inspects `code` after the agent returns and fails/cancels the run accordingly."""

    code: str | None = None

    def fail(self, code: str) -> None:
        self.code = self.code or code


def rough_input_tokens(messages: Sequence[Message]) -> int:
    """Conservative ESTIMATE used only to size the reservation (about 4 chars/token, rounded up); settlement uses the
    provider-reported usage, never this number."""
    chars = sum(len(str(getattr(c, "text", "") or getattr(c, "result", "") or "")) for m in messages for c in m.contents)
    return chars // 4 + 1


def rough_prompt_tokens(context) -> int:
    """Estimate of the FULL prompt of one call: messages + system instructions + tool schemas (same ~4 chars/token rule).
    Used only for the context-budget check; never for billing."""
    options = getattr(context, "options", None) or {}
    chars = len(str(options.get("instructions") or ""))
    for tool in options.get("tools") or ():
        try:
            chars += len(json.dumps(tool.to_json_schema_spec()))
        except Exception:  # noqa: BLE001 - a tool that cannot describe itself is estimated by its name only
            chars += len(str(getattr(tool, "name", "")))
    return rough_input_tokens(context.messages) + chars // 4


def _stop(code: str) -> MiddlewareTermination:
    msg = f"[stopped: {code}]"
    return MiddlewareTermination(code, result=ChatResponse(messages=[Message("assistant", [msg])]))


class BudgetChatMiddleware(ChatMiddleware):
    def __init__(
        self,
        engine: AsyncEngine,
        run_id: str,
        agent_id: str,
        *,
        run_limits: Limits,
        agent_limits: Limits,
        max_output_tokens: int,
        state: RunFailureState,
        estimate_input: Callable[[Sequence[Message]], int] = rough_input_tokens,
        context_tokens: int | None = None,
    ) -> None:
        self._e, self._run, self._agent = engine, run_id, agent_id
        self._limits = ((RUN_SCOPE, run_limits), (agent_scope(agent_id), agent_limits))
        self._max_out, self._state, self._estimate = max_output_tokens, state, estimate_input
        self._context_tokens = context_tokens  # the agent's context budget (== the provider runtime window where one is set)

    async def process(self, context, call_next) -> None:
        if self._state.code:  # the run is already ending (cancel, budget, denial): no further provider calls
            raise _stop(self._state.code)
        if self._context_tokens is not None and rough_prompt_tokens(context) + self._max_out > self._context_tokens:
            # The prompt (instructions, history, retrieved context, tool schemas) plus the reserved output no longer fits the
            # agent's context budget: stop cleanly instead of letting the provider truncate silently (Ollama) or reject it.
            self._state.fail("llm.context_budget_exceeded")
            raise _stop("llm.context_budget_exceeded")
        est_in = self._estimate(context.messages)
        req = Request(tokens=est_in + self._max_out, turns=1)  # no model prices: nothing is charged against the cost limit
        try:
            async with self._e.begin() as c:
                reservations: list[Reservation] = await bs.reserve_all(c, self._run, self._limits, req)
        except (BudgetExceededError, UsageUnknownError) as exc:
            self._state.fail(exc.code)
            raise _stop(exc.code) from None
        try:
            await call_next()
        except BaseException:
            async with self._e.begin() as c:  # request never produced a billable result we can see
                for r in reservations:
                    await bs.release(c, r)
            raise
        if getattr(context, "stream", False) and hasattr(context, "stream_cleanup_hooks"):
            # Streamed (MAF's orchestrations run their agents streaming): the provider reports usage in the updates, so the
            # reservation is settled once the stream has been consumed, closed early or failed (then: usage unknown).
            stream = context.result

            async def settle_stream() -> None:
                updates = list(getattr(stream, "updates", None) or [])
                await self._settle(reservations, ChatResponse.from_updates(updates) if updates else None)

            context.stream_cleanup_hooks.append(settle_stream)
            return
        await self._settle(reservations, context.result)

    async def _settle(self, reservations: list[Reservation], response: Any) -> None:
        usage = getattr(response, "usage_details", None)
        tokens = None
        if usage and usage.get("input_token_count") is not None and usage.get("output_token_count") is not None:
            i, o = usage["input_token_count"], usage["output_token_count"]
            tokens = i + o
        async with self._e.begin() as c:
            for r in reservations:
                await bs.settle(c, r, actual_tokens=tokens, actual_cost=None if tokens is None else Decimal(0))
