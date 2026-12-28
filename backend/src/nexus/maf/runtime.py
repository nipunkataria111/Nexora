"""RunRuntime: binds one run's agents and tool steps to the governed pieces (AgentFactory + ToolGate)."""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from uuid import UUID

from agent_framework import SupportsAgentRun
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.workflows import agent_ids_of  # noqa: F401  (re-exported)
from nexus.maf.agents import AgentFactory, AgentSpec, load_agent_spec, spec_from_snapshot
from nexus.maf.middleware import RunFailureState
from nexus.maf.tools import HandoffGate, ToolGate, ToolOutcome


async def load_specs(conn: AsyncConnection, project_id: UUID, definition: dict[str, Any]) -> dict[str, AgentSpec]:
    """Fail closed: any agent that is missing, inactive or has unresolvable configuration aborts before the run starts."""
    return {a: await load_agent_spec(conn, project_id, UUID(a)) for a in agent_ids_of(definition)}


async def load_specs_from_snapshot(
    conn: AsyncConnection, project_id: UUID, definition: dict[str, Any], snapshot: dict[str, Any]
) -> dict[str, AgentSpec]:
    return {a: await spec_from_snapshot(conn, project_id, UUID(a), snapshot["agents"][a]) for a in agent_ids_of(definition)}


class RunRuntime:
    def __init__(
        self,
        run_id: UUID,
        factory: AgentFactory,
        specs: dict[str, AgentSpec],
        step_gate: ToolGate,
        state: RunFailureState,
        on_step: Callable[[str, str, dict[str, str] | None], Awaitable[None]] | None = None,
        passes: dict[str, int] | None = None,  # step key -> current pass of a step on a loop (shared with the AgentFactory)
    ) -> None:
        self._run, self._factory, self._specs, self._gate, self._state = run_id, factory, specs, step_gate, state
        self._on_step = on_step
        self.passes = passes if passes is not None else {}

    async def step_event(self, kind: str, step_key: str, data: dict[str, str] | None = None) -> None:
        if self._on_step is not None:
            await self._on_step(kind, step_key, data)

    def halted(self) -> str | None:
        return self._state.code

    def begin_pass(self, step_key: str, number: int) -> None:
        self.passes[step_key] = number

    def pass_of(self, step_key: str) -> int:
        return self.passes.get(step_key, 1)

    def agent(
        self,
        agent_id: str,
        step_key: str,
        *,
        description: str | None = None,
        handoff_tools: frozenset[str] = frozenset(),
        handoffs: HandoffGate | None = None,
        history_persistence: bool = False,
        middleware: Sequence[Any] = (),
    ) -> SupportsAgentRun:
        return self._factory.build(
            self._specs[agent_id],
            step_key=step_key,
            description=description,
            handoff_tools=handoff_tools,
            handoffs=handoffs,
            history_persistence=history_persistence,
            middleware=middleware,
        )

    def agent_name(self, agent_id: str) -> str:
        return self._specs[agent_id].name

    async def run_tool(self, tool_id: str, step_key: str, arguments: dict[str, Any], *, pass_number: int = 1) -> ToolOutcome:
        # deterministic call id: a resumed run recognises (and never silently repeats) the same step's earlier call. A later
        # pass of a step on a loop is a different call, with an id of its own (the first pass keeps the id it always had).
        call_id = f"{self._run}:{step_key}" if pass_number <= 1 else f"{self._run}:{step_key}#{pass_number}"
        return await self._gate.run(tool_id, f"step:{step_key}", call_id, arguments, strict_replay=True)
