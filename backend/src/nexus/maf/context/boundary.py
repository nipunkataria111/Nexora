"""The context-delivery boundary: where what agents produced becomes what the next agent is given.

Graph workflows and orchestrations (Magentic) reach it by different roads, because they hold their data differently:
* a graph step reads workflow-state keys (`for_state`);
* an orchestration shares one conversation, whose messages are other participants' replies (`for_replies`).
Both end in `select`, the one call into the `OutputCompactor`: the same delivery modes, task inference, relevance guard,
requirements, retrieval grants, fallbacks and completeness report apply to both. Nothing here decides what is relevant.

Originals are kept before anything is selected (`ContextEngine.record`), so what a consumer was sent never limits what can be
recovered. With no compactor every value is delivered as written.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.engine import ContextEngine, Dependency


@dataclass(frozen=True)
class Reply:
    """One earlier agent reply an orchestration participant is about to be given."""

    key: str  # how it is named to the consumer (a plain identifier, unique per reply)
    text: str
    agent_id: str  # who wrote it
    step_key: str  # the orchestration step it was written in
    refs: tuple[dict[str, Any], ...] | None = None  # its kept original, when the caller already stored it


class ContextBoundary:
    def __init__(self, engine: ContextEngine, compactor: OutputCompactor | None = None) -> None:
        self.engine, self.compactor = engine, compactor

    async def select(
        self, step_key: str, agent_ids: Sequence[str], request: str, found: Sequence[Dependency], *, may_select: bool = True
    ) -> list[Dependency]:
        """The same dependencies, in order, as the consumer(s) `agent_ids` of `step_key` should receive them for `request`."""
        if self.compactor is None:
            return list(found)
        return await self.compactor.compact(step_key, agent_ids, request, found, may_select=may_select)

    async def for_state(
        self,
        step_key: str,
        agent_ids: Sequence[str],
        instruction: str,
        reads: Sequence[str],
        get_state: Callable[[str], Any],
        set_state: Callable[[str, Any], None],
        as_text: Callable[[Any], str],
        *,
        may_select: bool = True,
    ) -> list[list[Dependency]]:
        """A graph step: what each of its agents is given of its `reads`; one list for all of them, or one per parallel agent
        when each one's own task decides what it gets."""
        resolve = (reads, get_state, set_state, as_text)

        async def deliver(found: list[Dependency], agents: Sequence[str]) -> list[Dependency]:
            return await self.select(step_key, agents, instruction, found, may_select=may_select)

        if self.compactor is None:
            return [await self.engine.resolve(*resolve)]
        if len(agent_ids) < 2 or not reads:
            return [await self.engine.resolve(*resolve, lambda found: deliver(found, agent_ids))]
        found = await self.engine.resolve(*resolve)
        return [await deliver(found, [a]) for a in agent_ids]

    async def for_replies(
        self, step_key: str, agent_ids: Sequence[str], request: str, replies: Sequence[Reply]
    ) -> list[Dependency]:
        """An orchestration participant: what it is given of the replies other participants wrote. Each reply is kept as an
        original (once, however many participants receive it) and then selected for `request` like any graph dependency."""
        found = [await self.engine.dependency(r.key, r.text, r.step_key, r.agent_id, r.refs) for r in replies]
        return await self.select(step_key, agent_ids, request, found)
