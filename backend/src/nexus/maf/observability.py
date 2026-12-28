"""Token usage recording and tracing for MAF agents (the ONLY place LLM usage is captured).

Where each piece hooks in (installed by AgentFactory.build, one set per Agent instance):

    Agent.run ─ AgentTracingMiddleware ............ one `agent` observation per agent execution
      └ FunctionInvocationLayer (tool loop: N model round-trips)
          └ chat pipeline, per round-trip:
              BudgetChatMiddleware (outer: may refuse -> no provider request -> nothing recorded)
              UsageChatMiddleware  (inner: wraps exactly ONE provider request)
                 -> one `llm_call_usage` row + one `generation` observation
      └ AuthorizingFunctionMiddleware -> traced ToolGate -> one `tool` observation per tool call

Token counts come only from the provider's response (`ChatResponse.usage_details`, or the streamed updates' usage contents).
Agent totals = sum of its own calls; nothing else adds tokens, so nothing is counted twice. SDK retries are disabled
(maf/clients.py), so every provider attempt passes through UsageChatMiddleware and gets its own row.

Prompt components: each call's request is also sized per component (maf/prompt_metrics.py) and exposed as numbers only, on the
generation, agent and run observations and in the `llm_prompt_components` log line. They are not stored in the database.

Failure policy: a usage-row write failure or a tracing failure is logged (by type) and swallowed; it never fails the run.
"""

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from agent_framework import AgentMiddleware, ChatMiddleware, ChatResponse, MiddlewareTermination
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import usage_service
from nexus.application.tracing import NOOP_OBSERVATION, NOOP_TRACER, Observation, Tracer
from nexus.domain.usage import CallCost, CallUsage, Pricing, UsageTotals, cost_of, langfuse_cost, langfuse_usage
from nexus.domain.usage import usage_from_details as _usage_of
from nexus.maf.middleware import RunFailureState
from nexus.maf.prompt_metrics import ComponentTotals, PromptMeasurement, count_load_skill_calls, measure_prompt
from nexus.maf.tools import ToolGate, ToolOutcome, ToolRefusedError

log = structlog.get_logger()


@dataclass
class AgentSlot:
    """Shared by ONE Agent instance's middleware and tool gate: the open agent observation (parent of its generations and
    tools) and the running totals of its calls. A slot, not a contextvar, because streamed model calls run after the agent
    middleware has returned."""

    obs: Observation | None = None
    totals: UsageTotals = field(default_factory=UsageTotals)
    components: ComponentTotals = field(default_factory=ComponentTotals)


@dataclass
class RunObserver:
    """Per-run observability context, built by the worker for each execution attempt."""

    engine: AsyncEngine
    run_id: UUID
    project_id: UUID
    workflow_id: UUID
    attempt: int
    state: RunFailureState
    tracer: Tracer = NOOP_TRACER
    root: Observation = NOOP_OBSERVATION
    providers: Mapping[str, str] = field(default_factory=dict)  # llm_configuration_id -> provider
    totals: UsageTotals = field(default_factory=UsageTotals)  # this attempt, all agents
    components: ComponentTotals = field(default_factory=ComponentTotals)  # this attempt, all agents

    def content(self, value: Any) -> Any:
        return self.tracer.mask(value) if self.tracer.capture_content else None

    def provider_of(self, llm_configuration_id: str) -> str | None:
        return self.providers.get(llm_configuration_id)

    def traced_gate(self, gate: ToolGate, slot: AgentSlot | None, *, agent_name: str | None) -> ToolGate:
        return _TracedGate(gate, self, slot, agent_name)  # type: ignore[return-value]  # duck-typed: only .run is used


def _parent(o: RunObserver, slot: AgentSlot | None) -> Observation:
    return slot.obs if slot is not None and slot.obs is not None else o.root


def _ms(t0: float) -> int:
    return max(0, int((time.monotonic() - t0) * 1000))


class AgentTracingMiddleware(AgentMiddleware):
    def __init__(
        self,
        observer: RunObserver,
        slot: AgentSlot,
        *,
        agent_id: UUID,
        agent_name: str,
        model: str,
        provider: str | None,
        step_key: str | None,
    ) -> None:
        self._o, self._slot = observer, slot
        self._meta = {
            "agent_id": str(agent_id),
            "agent_name": agent_name,
            "agent_type": "chat_agent",
            "step_key": step_key,
            "workflow_run_id": str(observer.run_id),
            "run_attempt": observer.attempt,
            "model_provider": provider,
            "model_name": model,
        }
        self._name = f"agent:{agent_name}"

    async def process(self, context, call_next) -> None:
        o, slot = self._o, self._slot
        slot.totals = UsageTotals()
        slot.components = ComponentTotals()
        slot.obs = o.root.child(
            self._name, "agent", metadata={**self._meta, "status": "running"}, input=o.content(getattr(context, "messages", None))
        )
        t0, started = time.monotonic(), datetime.now(UTC)
        status, error = "completed", None
        try:
            await call_next()
        except MiddlewareTermination:
            status = "stopped"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as e:
            status, error = "failed", type(e).__name__
            raise
        finally:
            if getattr(context, "stream", False) and status == "completed" and hasattr(context, "stream_cleanup_hooks"):

                async def close_after_stream() -> None:  # streamed: model calls happen while the stream is consumed
                    self._close(context, t0, started, "completed", None)

                context.stream_cleanup_hooks.append(close_after_stream)
            else:
                self._close(context, t0, started, status, error)

    def _close(self, context: Any, t0: float, started: datetime, status: str, error: str | None) -> None:
        o, slot = self._o, self._slot
        if status == "completed" and o.state.code:  # a governance stop ends the agent with a placeholder reply
            status = "stopped"
        obs, slot.obs = slot.obs, None
        if obs is None:
            return
        t = slot.totals
        result = getattr(context, "result", None)
        obs.update(
            metadata={
                "status": status,
                "stop_code": o.state.code,
                "error_type": error,
                "execution_start_time": started.isoformat(),
                "execution_end_time": datetime.now(UTC).isoformat(),
                "execution_duration_ms": _ms(t0),
                "input_tokens": t.input_tokens,
                "output_tokens": t.output_tokens,
                "total_tokens": t.total_tokens,
                "cached_input_tokens": t.cached_input_tokens,
                "reasoning_tokens": t.reasoning_tokens,
                "llm_calls": t.llm_calls,
                "calls_without_usage": t.calls_without_usage,
                "estimated_cost": t.cost_dict()["total"],
                "prompt_components_total": slot.components.as_dict(),
            },
            output=o.content(getattr(result, "text", None)) if status == "completed" else None,
            level="ERROR" if status == "failed" else ("WARNING" if status in ("stopped", "cancelled") else None),
            status_message=error or (o.state.code if status != "completed" else None),
        )
        obs.end()


@dataclass
class _Call:
    t0: float
    started: datetime
    gen: Observation
    prompt: PromptMeasurement | None = None
    previous: PromptMeasurement | None = None
    done: bool = False


class UsageChatMiddleware(ChatMiddleware):
    """Innermost chat middleware: wraps exactly one provider request."""

    def __init__(
        self,
        observer: RunObserver,
        slot: AgentSlot,
        *,
        agent_id: UUID,
        agent_name: str,
        llm_configuration_id: str,
        model: str,
        pricing: Pricing,
        step_key: str | None,
        instructions: str | None = None,  # the agent's own, to tell them apart from what context providers append
    ) -> None:
        self._o, self._slot = observer, slot
        self._instructions = instructions
        self._previous: PromptMeasurement | None = None  # this agent instance's last request, for repeated context
        self._agent_id, self._agent_name, self._model, self._step = agent_id, agent_name, model, step_key
        self._provider = observer.provider_of(llm_configuration_id)
        self._pricing = pricing

    async def process(self, context, call_next) -> None:
        o = self._o
        call = _Call(
            time.monotonic(),
            datetime.now(UTC),
            _parent(o, self._slot).child(
                f"llm:{self._model}",
                "generation",
                model=self._model,
                metadata={
                    "agent_id": str(self._agent_id),
                    "agent_name": self._agent_name,
                    "workflow_run_id": str(o.run_id),
                    "step_key": self._step,
                    "run_attempt": o.attempt,
                    "model_provider": self._provider,
                },
                input=o.content(context.messages),
            ),
        )
        self._measure(context, call)
        try:
            await call_next()
        except asyncio.CancelledError:
            await self._finish(call, None, "interrupted", o.state.code or "run.interrupted", streamed=bool(context.stream))
            raise
        except BaseException:
            await self._finish(call, None, "failed", o.state.code or "llm.request_failed", streamed=bool(context.stream))
            raise
        if not context.stream:
            await self._finish(call, context.result, "succeeded", None, streamed=False)
            return
        stream = context.result

        async def record_stream() -> None:  # runs exactly once: after full consumption, on error, or on early close
            updates = list(getattr(stream, "updates", None) or [])
            response = ChatResponse.from_updates(updates) if updates else None
            finished = any(getattr(u, "finish_reason", None) is not None for u in updates)
            usage_seen = response is not None and bool(getattr(response, "usage_details", None))
            ok = finished or usage_seen
            await self._finish(
                call,
                response,
                "succeeded" if ok else "interrupted",
                None if ok else (o.state.code or "llm.stream_interrupted"),
                streamed=True,
            )

        context.stream_cleanup_hooks.append(record_stream)

    def _measure(self, context: Any, call: _Call) -> None:
        """Before the request is made. Read-only, and a failure only means this call has no component metrics."""
        call.previous, self._previous = self._previous, None  # never compare across a call that could not be measured
        try:
            call.prompt = measure_prompt(context.messages, context.options, agent_instructions=self._instructions)
            self._previous = call.prompt
        except Exception as e:  # noqa: BLE001 - measurement must never interrupt model execution
            log.warning("llm_prompt_measure_failed", run_id=str(self._o.run_id), error_type=type(e).__name__)

    def _components(self, call: _Call, usage: CallUsage, response: Any) -> dict[str, Any]:
        try:
            m = call.prompt
            data = m.as_dict(usage, call.previous) if m is not None else {"status": "measurement_failed"}
            loads = count_load_skill_calls(response)
            if m is not None:
                data["load_skill_calls"] = loads
            for t in (self._slot.components, self._o.components):
                t.add(m, data.get("repeated_from_previous_call"), usage, load_skill_calls=loads)
            log.info(
                "llm_prompt_components",
                run_id=str(self._o.run_id),
                agent_id=str(self._agent_id),
                step_key=self._step,
                model=self._model,
                prompt_components=data,
            )
            return data
        except Exception as e:  # noqa: BLE001
            log.warning("llm_prompt_metrics_failed", run_id=str(self._o.run_id), error_type=type(e).__name__)
            return {"status": "measurement_failed"}

    async def _finish(self, call: _Call, response: Any, status: str, error_code: str | None, *, streamed: bool) -> None:
        if call.done:
            return
        call.done = True
        o = self._o
        try:
            usage = _usage_of(getattr(response, "usage_details", None)) if response is not None else CallUsage()
            cost: CallCost | None = cost_of(usage, self._pricing)
            for t in (self._slot.totals, o.totals):
                t.add(usage, cost, status=status)
            duration = _ms(call.t0)
        except Exception as e:  # noqa: BLE001 - accounting arithmetic must never break the call
            log.warning("llm_usage_parse_failed", run_id=str(o.run_id), error_type=type(e).__name__)
            usage, cost, duration = CallUsage(), None, _ms(call.t0)
        try:
            async with o.engine.begin() as c:
                await usage_service.record_call(
                    c,
                    usage_service.CallRecord(
                        run_id=o.run_id,
                        project_id=o.project_id,
                        workflow_id=o.workflow_id,
                        agent_id=self._agent_id,
                        step_key=self._step,
                        run_attempt=o.attempt,
                        provider=self._provider,
                        model=self._model,
                        status=status,
                        streamed=streamed,
                        usage=usage,
                        cost=cost,
                        error_code=error_code,
                        duration_ms=duration,
                        started_at=call.started,
                        finished_at=datetime.now(UTC),
                    ),
                )
        except Exception as e:  # noqa: BLE001 - a lost usage row is logged, never a failed run
            log.error("llm_usage_record_failed", run_id=str(o.run_id), agent_id=str(self._agent_id), error_type=type(e).__name__)
        components = self._components(call, usage, response)
        response_model = getattr(response, "model_id", None) or getattr(response, "model", None)
        call.gen.update(
            metadata={
                "status": status,
                "error_code": error_code,
                "usage_reported": usage.reported,
                "usage_source": "provider" if usage.reported else "unavailable",
                "cached_input_tokens": usage.cached_input_tokens,
                "cache_write_tokens": usage.cache_write_tokens,
                "reasoning_tokens": usage.reasoning_tokens,
                "streamed": streamed,
                "request_duration_ms": duration,
                "response_model": str(response_model) if response_model else None,
                "cost_basis": "configured model pricing (estimate)" if cost else "unavailable",
                "cached_input_priced": bool(cost and cost.cached_input_priced),
                "prompt_components": components,
            },
            usage=langfuse_usage(usage),
            cost=langfuse_cost(cost),
            output=o.content(getattr(response, "text", None)) if response is not None else None,
            level="ERROR" if status != "succeeded" else (None if usage.reported else "WARNING"),
            status_message=error_code or (None if usage.reported else "provider did not report token usage"),
        )
        call.gen.end()


class _TracedGate:
    """Wraps a ToolGate: one `tool` observation per call (agent tool calls AND workflow tool steps). Tools never add tokens."""

    def __init__(self, gate: ToolGate, observer: RunObserver, slot: AgentSlot | None, agent_name: str | None) -> None:
        self._gate, self._o, self._slot, self._agent = gate, observer, slot, agent_name

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gate, name)

    async def run(self, raw_id: Any, name: str, call_id: str, arguments: dict[str, Any], **kw: Any) -> ToolOutcome:
        o = self._o
        obs = _parent(o, self._slot).child(
            f"tool:{name}",
            "tool",
            metadata={
                "tool_name": name,
                "tool_id": str(raw_id) if raw_id is not None else None,
                "agent_name": self._agent,
                "workflow_run_id": str(o.run_id),
                "call_id": call_id,
            },
            input=o.content(arguments),
        )
        t0 = time.monotonic()
        status, code, outcome = "failed", None, None
        try:
            outcome = await self._gate.run(raw_id, name, call_id, arguments, **kw)
            status = "succeeded" if outcome.ok else "failed"
            code = outcome.error_code
            return outcome
        except ToolRefusedError as d:
            status, code = "refused", d.code
            raise
        except asyncio.CancelledError:
            status, code = "cancelled", "tool.interrupted"
            raise
        except Exception as e:
            status, code = "error", type(e).__name__
            raise
        finally:
            obs.update(
                metadata={"status": status, "error_code": code, "duration_ms": _ms(t0)},
                output=o.content(outcome.content) if outcome is not None else None,
                level=None if status == "succeeded" else ("WARNING" if status in ("refused", "cancelled") else "ERROR"),
                status_message=code,
            )
            obs.end()
