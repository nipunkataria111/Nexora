"""AgentFactory: builds a MAF Agent from a secret-free AgentSpec. Governance is attached here, in one place:
BudgetChatMiddleware (every model call is reserved/settled) and AuthorizingFunctionMiddleware (every tool call passes the gate).
The spec never contains API keys; the chat client comes from an injected factory (which resolves secrets itself)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from agent_framework import Agent
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import config_service
from nexus.domain.budgets import Limits
from nexus.domain.config_resolution import ResolvedConfig
from nexus.domain.hitl import ASK_HUMAN_NAME
from nexus.domain.llm_providers import runtime_options
from nexus.domain.tools import RUNTIME_KINDS
from nexus.domain.usage import Pricing as UsagePricing
from nexus.maf.context.history import ForeignReasoningMiddleware, ToolResultDedupeMiddleware
from nexus.maf.context.provider import RetrievalContextProvider
from nexus.maf.context.retrieval import RetrievalService
from nexus.maf.middleware import BudgetChatMiddleware, RunFailureState
from nexus.maf.observability import AgentSlot, AgentTracingMiddleware, RunObserver, UsageChatMiddleware
from nexus.maf.reply import AgentReplyMiddleware
from nexus.maf.skills import SkillRecord, apply_preload_snapshot, build_skills_provider, load_agent_skill_records
from nexus.maf.tools import (
    AuthorizingFunctionMiddleware,
    HandoffGate,
    RunToolContext,
    ToolGate,
    compile_ask_human,
    compile_tool,
)

ChatClientFactory = Callable[["AgentSpec"], Any]  # resolves provider + secret itself; the spec holds none


@dataclass(frozen=True)
class AgentSpec:
    agent_id: UUID
    project_id: UUID
    name: str
    instructions: str
    resolved: ResolvedConfig
    generation_options: dict[str, Any] = field(default_factory=dict)
    tools: tuple[dict[str, Any], ...] = ()
    skills: tuple[SkillRecord, ...] = ()


_AGENT_TOOLS = """
    select t.id, t.name, t.description, t.kind, t.parameters_schema, t.requires_approval
    from agent_tools at join tools t on t.id = at.tool_id and t.project_id = at.project_id
    where at.agent_id = :a and at.project_id = :p and t.deleted_at is null"""
# a tool of a disabled integration is not offered, like a disabled tool
_OFFERED = text(
    _AGENT_TOOLS  # noqa: S608 (constant fragments)
    + """ and t.enabled and not exists (
        select 1 from mcp_catalog_tools ct join mcp_servers s on s.id = ct.server_id
        where ct.id = t.mcp_catalog_tool_id and not s.enabled) order by t.name"""
)
_WAITING_MCP = text(_AGENT_TOOLS + " and t.kind = 'mcp' and t.name = any(:names) order by t.name")


async def _tools_and_skills(conn: AsyncConnection, project_id: UUID, agent_id: UUID):
    rows = (await conn.execute(_OFFERED, {"a": agent_id, "p": project_id})).mappings().all()
    tools = tuple(dict(r) for r in rows if r["kind"] in RUNTIME_KINDS and r["name"].lower() != ASK_HUMAN_NAME)
    return tools, tuple(await load_agent_skill_records(conn, agent_id))


async def keep_waiting_tools(conn: AsyncConnection, project_id: UUID, specs: dict[str, AgentSpec], names: set[str]) -> None:
    """A run resumes with decisions on calls of these tools. An MCP tool that stopped being usable meanwhile (disconnected,
    suspended) is still built for the agents it is assigned to, so that the approved call reaches the gate and is refused there
    with its reason instead of being passed over."""
    for key, spec in specs.items():
        missing = names - {t["name"] for t in spec.tools}
        if not missing:
            continue
        rows = (await conn.execute(_WAITING_MCP, {"a": spec.agent_id, "p": project_id, "names": sorted(missing)})).mappings()
        if added := tuple(dict(r) for r in rows):
            specs[key] = replace(spec, tools=spec.tools + added)


async def spec_from_snapshot(conn: AsyncConnection, project_id: UUID, agent_id: UUID, snap: dict[str, Any]) -> AgentSpec:
    """A run's agent: configuration, name and instructions come from the run's IMMUTABLE snapshot. Tools and skills are read live
    so that disabling a tool or deactivating a skill takes effect on the next call (the gate re-checks anyway). Which skills are
    preloaded, and at which version, is fixed by the snapshot; a snapshot taken before preloading existed preloads nothing."""
    tools, skills = await _tools_and_skills(conn, project_id, agent_id)
    skills = tuple(await apply_preload_snapshot(conn, skills, snap.get("preloadedSkills") or ()))
    return AgentSpec(
        agent_id,
        project_id,
        snap["name"],
        snap["instructions"],
        ResolvedConfig.from_snapshot(snap["config"]),
        dict(snap.get("generationOptions") or {}),
        tools,
        skills,
    )


async def load_agent_spec(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> AgentSpec:
    """Raises NotFoundError (other project / deleted), ConfigResolutionError (fail closed), never returns secrets."""
    resolved = await config_service.resolve_agent_config(conn, project_id, agent_id)
    a = (
        await conn.execute(
            text(
                "select name, instructions, generation_options, status from agents "
                "where id = :a and project_id = :p and deleted_at is null"
            ),
            {"a": agent_id, "p": project_id},
        )
    ).first()
    if a is None or a[3] != "active":
        from nexus.core.errors import NotFoundError

        raise NotFoundError("agent not found or inactive")
    tools, skills = await _tools_and_skills(conn, project_id, agent_id)
    return AgentSpec(agent_id, project_id, a[0], a[1], resolved, dict(a[2] or {}), tools, skills)


@dataclass(frozen=True)
class RunScope:
    """Everything an agent needs to know about the run it executes in."""

    run_id: UUID
    project_id: UUID
    principal_id: UUID
    run_limits: Limits


def limits_of(r: ResolvedConfig) -> Limits:
    return Limits(
        max_tokens=r.max_run_tokens, max_cost=Decimal(r.max_run_cost), max_turns=r.max_turns, max_tool_calls=r.max_tool_calls
    )


class AgentFactory:
    def __init__(
        self,
        engine: AsyncEngine,
        scope: RunScope,
        *,
        client_factory: ChatClientFactory,
        gate_factory: Callable[[RunToolContext], ToolGate],
        state: RunFailureState,
        observer: RunObserver | None = None,
        dedupe_tool_results: int | None = None,  # minimum size; None = requests are sent as MAF builds them
        retrieval: RetrievalService | None = None,  # None: no agent can retrieve upstream originals
        journal: Callable[..., Any] | None = None,  # the run journal's tool hook, for retrievals
        pass_of: Callable[[str], int] | None = None,  # a step's current pass (steps on a loop): tool-call ids follow it
    ) -> None:
        self._retrieval, self._journal, self._pass_of = retrieval, journal, pass_of
        self._dedupe = dedupe_tool_results
        self._e, self._scope, self._clients, self._gates, self._state = engine, scope, client_factory, gate_factory, state
        self._observer = observer

    def build(
        self,
        spec: AgentSpec,
        *,
        step_key: str | None = None,
        description: str | None = None,
        handoff_tools: frozenset[str] = frozenset(),
        handoffs: HandoffGate | None = None,
        history_persistence: bool = False,
        middleware: Sequence[Any] = (),
    ) -> Agent:
        """description: what the agent does in an orchestration (MAF shows it to whoever picks the next speaker).
        handoff_tools: names of the control-transfer functions a Handoff orchestration adds to this agent (they move no data
        and reach no system, so they pass the tool gate; every other call goes through it). handoffs: the orchestration's
        shared transfer count and limit. history_persistence: required by MAF's Handoff orchestration for its participants.
        middleware: extra agent-pipeline middleware (an orchestration's context delivery), run before the model sees the input."""
        r, s, o = spec.resolved, self._scope, self._observer
        agent_limits = limits_of(r)
        gate = self._gates(
            RunToolContext(
                s.run_id,
                s.project_id,
                spec.agent_id,
                s.principal_id,
                s.run_limits,
                agent_limits,
                step_key,
                self._step_pass(step_key),
            )
        )
        slot = AgentSlot()
        if o is not None:
            gate = o.traced_gate(gate, slot, agent_name=spec.name)
        stack: list[Any] = [
            BudgetChatMiddleware(
                self._e,
                str(s.run_id),
                str(spec.agent_id),
                run_limits=s.run_limits,
                agent_limits=agent_limits,
                max_output_tokens=r.max_output_tokens,
                state=self._state,
                context_tokens=r.context_tokens,
            ),
            AuthorizingFunctionMiddleware(gate, self._state, handoff_tools=handoff_tools, handoffs=handoffs),
            AgentReplyMiddleware(self._state),  # agent pipeline: the whole reply across pauses, never an empty one
        ]
        if o is not None:  # usage recording sits INSIDE the budget middleware: a refused call never reaches the provider
            tracing = AgentTracingMiddleware(
                o,
                slot,
                agent_id=spec.agent_id,
                agent_name=spec.name,
                model=r.model_id,
                provider=o.provider_of(r.llm_configuration_id),
                step_key=step_key,
            )
            usage = UsageChatMiddleware(
                o,
                slot,
                agent_id=spec.agent_id,
                agent_name=spec.name,
                llm_configuration_id=r.llm_configuration_id,
                model=r.model_id,
                pricing=UsagePricing(None, None),  # no model prices are kept: cost is unavailable, never zero
                step_key=step_key,
                instructions=spec.instructions,
            )
            stack.insert(0, tracing)  # agent pipeline (MAF sorts middleware by kind)
            stack.insert(2, usage)  # chat pipeline: AFTER BudgetChatMiddleware = inner
        if self._dedupe is not None:  # first in the chat pipeline: budget and usage see what is actually sent
            stack.insert(0, ToolResultDedupeMiddleware(self._dedupe))
        # Also first: what the budget and usage middleware see is what is sent, and no agent replays another agent's reasoning
        stack.insert(0, ForeignReasoningMiddleware(spec.name))
        # The resolved values always win over stored generation options: `max_tokens` (Ollama: num_predict) is the agent's
        # output limit the budget middleware reserves for, and the provider's runtime context option (Ollama: num_ctx) is the
        # agent's context budget the middleware checks against, so client and middleware use the same numbers.
        options: dict[str, Any] = {
            **spec.generation_options,
            "model": r.model_id,
            "temperature": float(r.temperature),
            "max_tokens": r.max_output_tokens,
            **runtime_options(r.provider, context_tokens=r.context_tokens),
        }
        providers = [build_skills_provider(_loader(spec.skills), agent_instructions=spec.instructions)] if spec.skills else []
        if self._retrieval is not None and step_key is not None:  # offers its tool only when the step was given an excerpt
            providers.append(self._retrieval_provider(spec, step_key, slot, agent_limits))
        return Agent(
            client=self._clients(spec),
            instructions=spec.instructions,
            name=spec.name,
            id=f"{spec.agent_id}",
            tools=[compile_ask_human(), *(compile_tool(t) for t in spec.tools)],
            default_options=options,
            context_providers=providers or None,
            middleware=[*stack, *middleware],
            description=description,
            require_per_service_call_history_persistence=history_persistence,
        )

    def _step_pass(self, step_key: str | None) -> Callable[[], int] | None:
        pass_of = self._pass_of
        if pass_of is None or step_key is None:
            return None
        return lambda: pass_of(step_key)

    def _retrieval_provider(
        self, spec: AgentSpec, step_key: str, slot: AgentSlot, agent_limits: Limits
    ) -> RetrievalContextProvider:
        s, o, journal = self._scope, self._observer, self._journal
        ctx = RunToolContext(s.run_id, s.project_id, spec.agent_id, s.principal_id, s.run_limits, agent_limits, step_key)

        async def report(kind: str, _call_id: str, data: dict[str, Any]) -> None:
            if journal is not None:
                await journal(kind, ctx, data)

        return RetrievalContextProvider(
            self._retrieval,
            agent_id=str(spec.agent_id),
            step_key=step_key,
            halted=lambda: self._state.code,
            report=report,
            trace=None if o is None else lambda: slot.obs or o.root,
        )


def _loader(records: tuple[SkillRecord, ...]):
    async def load(_context):
        return list(records)

    return load
