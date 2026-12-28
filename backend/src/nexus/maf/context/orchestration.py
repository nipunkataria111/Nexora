"""Context delivery inside an orchestration that shares one conversation (Magentic).

MAF broadcasts every participant's reply, whole, to every other participant, and each of them accumulates it in its session.
Left alone that is the full history in every context, and no original is kept apart from what was sent. Here each participant
passes through the same boundary a graph step does (`ContextBoundary`), at the one point every participant's input crosses:

    agent middleware  ──►  replies of OTHER participants in this turn's new input
                              1. kept as originals (agent_output_versions, handoffs), once per distinct reply
                              2. selected for THIS turn's task (the manager's instruction) with the run's context settings:
                                 binding constraints and decisions, task-relevant evidence, what the task still requires
                              3. what was left out stays retrievable (`retrieve_agent_output`, grants accumulate over turns)
                              4. the decision is logged and journalled (`orchestration.context`)

Only text replies of other participants are touched. The task, the manager's plan and instruction, a participant's own words,
tool calls and tool results pass as MAF built them, and a reply from which nothing is omitted is left exactly as it was sent.
Nothing is stored in MAF's own state beyond what MAF stores: a resumed run decides again from the stored originals (the
decision itself is cached with them), and the retrieval grant lives in the agent's checkpointed session.

Everything here is optional: any failure leaves the messages as MAF built them.
"""

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import structlog
from agent_framework import AgentContext, AgentMiddleware, Message

from nexus.maf.context.boundary import ContextBoundary, Reply
from nexus.maf.context.engine import ContextEngine
from nexus.maf.context.verify import log_step, publishable, summarise

log = structlog.get_logger()
Emit = Callable[[str, str | None, dict[str, Any]], Awaitable[None]]  # (journal event type, agent id, data)
EVENT = "orchestration.context"
_NOT_A_KEY = re.compile(r"[^A-Za-z0-9_.-]")


def is_reply(m: Message) -> bool:
    """A participant's own words: an assistant message that holds text and nothing else (no tool call or result)."""
    return m.role == "assistant" and bool(m.contents) and all(c.type == "text" for c in m.contents) and bool(m.text.strip())


def reply_key(author: str, text: str) -> str:
    """The name a reply is given for its reader: its author and a short digest, so the same reply is always the same name (a
    resumed run names, and grants, exactly what it did before)."""
    name = _NOT_A_KEY.sub("_", author)[:40] or "agent"
    name = name if name[0].isalpha() else f"a{name}"
    return f"{name}.{hashlib.sha256(text.encode()).hexdigest()[:8]}"


class OrchestrationContext:
    """One orchestration step's use of the context boundary: who is who, the originals kept so far, and where decisions go."""

    def __init__(self, step_key: str, boundary: ContextBoundary, emit: Emit | None = None) -> None:
        self.step_key, self._boundary, self._emit = step_key, boundary, emit
        self._agents: dict[str, str] = {}  # participant name -> agent id
        self._kept: dict[tuple[str, str], tuple[dict[str, Any], ...]] = {}  # (agent id, digest) -> references
        self._lock = asyncio.Lock()

    def register(self, name: str, agent_id: str) -> None:
        self._agents[name] = agent_id

    def middleware(self, agent_id: str) -> "ContextDeliveryMiddleware":
        return ContextDeliveryMiddleware(self, agent_id)

    async def keep(self, agent_id: str, messages: Sequence[Message]) -> None:
        """A participant's finished turn: its text replies are kept as originals, whether or not anyone is ever sent them."""
        for m in messages:
            if is_reply(m):
                await self._original(agent_id, m.text)

    async def _original(self, agent_id: str, text: str) -> tuple[dict[str, Any], ...]:
        key = (agent_id, hashlib.sha256(text.encode()).hexdigest())
        async with self._lock:  # one version per distinct reply, however many participants and events ask for it
            if key not in self._kept:
                self._kept[key] = tuple(await self._boundary.engine.record(self.step_key, [(agent_id, text)]))
            return self._kept[key]

    async def deliver(self, agent_id: str, messages: list[Message]) -> list[Message]:
        """The messages `agent_id` is about to receive, with the replies of others selected for the task of this turn."""
        mine = {n for n, a in self._agents.items() if a == agent_id}
        picked: dict[int, Reply] = {}
        seen: set[str] = set()
        for i, m in enumerate(messages):
            author = m.author_name or ""
            other = self._agents.get(author)
            if other is None or other == agent_id or author in mine or not is_reply(m):
                continue
            key = reply_key(author, m.text)
            if key not in seen:  # the same reply twice in one turn: the first is delivered, the repeat is left as it was
                seen.add(key)
                picked[i] = Reply(key, m.text, other, self.step_key, await self._original(other, m.text) or None)
        if not picked:
            return messages
        request = "\n\n".join(m.text for m in messages if m.role == "user" and m.text.strip())
        found = await self._boundary.for_replies(self.step_key, [agent_id], request, list(picked.values()))
        report = summarise(found, self.step_key, [agent_id])
        if report is not None:
            log_step("context_step_prepared", self.step_key, report)
            await self._journal(agent_id, report)
        delivered = {i: d for i, d in zip(picked, found, strict=True) if d.sent is not None and not d.unavailable}
        # a reply nothing was left out of (and that was not reduced) is the message MAF built, untouched
        return [ContextEngine.message(delivered[i], accumulate=True) if i in delivered else m for i, m in enumerate(messages)]

    async def _journal(self, agent_id: str, report: Mapping[str, Any]) -> None:
        if self._emit is None:
            return
        shown = publishable(report)
        deps = shown["dependencies"]
        data = {
            "step": self.step_key,
            "completeness": shown["completeness"],
            "replies": len(deps),
            "selected": sum(d["strategy"] in ("handoff_excerpt", "handoff_lazy") for d in deps),
            "original_tokens": sum(d["original_tokens"] for d in deps),
            "delivered_tokens": sum(d["final_tokens"] for d in deps),
            "dependencies": deps,
        }
        try:
            await self._emit(EVENT, agent_id, data)
        except Exception as e:  # noqa: BLE001 - journalling is observation: it never fails the run
            log.warning("orchestration_context_not_journalled", step_key=self.step_key, error_type=type(e).__name__)


class ContextDeliveryMiddleware(AgentMiddleware):
    """Agent pipeline: runs before the model sees this turn's new input."""

    def __init__(self, context: OrchestrationContext, agent_id: str) -> None:
        self._context, self._agent = context, agent_id

    async def process(self, context: AgentContext, call_next) -> None:
        try:
            context.messages = await self._context.deliver(self._agent, list(context.messages))
        except Exception as e:  # noqa: BLE001 - selection is optional: the conversation as MAF built it is always correct
            log.warning("orchestration_context_failed", step_key=self._context.step_key, error_type=type(e).__name__)
        await call_next()
