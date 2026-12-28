"""Group Chat, Handoff and Magentic workflows on Microsoft Agent Framework's orchestration builders.

An orchestration workflow is one orchestration step (nexus.domain.workflow_types) followed by the terminal step. The run IS the
builder's workflow: ``GroupChatBuilder``, ``HandoffBuilder`` or ``MagenticBuilder``, with our Postgres checkpoint storage. Every
participant and every role agent (orchestrator, manager) is built by the run's AgentFactory, so budgets, usage, tracing, skills,
retrieval and the tool gate apply to each of their model and tool calls exactly as in a graph workflow. MAF shares one
conversation between them (accepted: what enters the step is still delimited untrusted data). For Magentic that conversation
crosses the same context boundary as a graph step's reads (`nexus.maf.context.orchestration`): every participant reply is kept
as an original, and each participant is given the others' replies selected for its task, the rest retrievable.

Running it, the worker reads MAF's own event stream (``run(stream=True)``) and journals what people need to follow it: every
agent turn, each handoff, each plan or progress update. The final output is normalised into the graph workflows' contract
(`{terminal read key: text}`), so every screen that shows a result keeps working:
* Group Chat: the orchestrator's own closing message when it wrote one, otherwise the last participant's reply;
* Handoff: the final answer of the agent that answered without handing off;
* Magentic: the manager's final answer.

Ending early is never presented as a result: reaching a round, re-plan or handoff limit fails the run with
``orchestration_limit_exceeded``, and a coordinator whose model does not return the structured answer MAF needs fails it with
``orchestration_invalid_output``.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from agent_framework import AgentExecutorResponse, AgentResponseUpdate, Message, Workflow

from nexus.domain.runs import ORCHESTRATION_INVALID_OUTPUT, ORCHESTRATION_LIMIT_EXCEEDED, ORCHESTRATION_UNAVAILABLE
from nexus.domain.untrusted import wrap
from nexus.domain.workflow_types import COORDINATOR, ORCHESTRATION_TYPES, WORKFLOW_TYPES
from nexus.maf.context.boundary import ContextBoundary
from nexus.maf.context.orchestration import OrchestrationContext
from nexus.maf.tools import HandoffGate
from nexus.maf.workflow import INSTRUCTION_KEY, RunTerminatedError, StepRuntime  # noqa: F401 (INSTRUCTION_KEY: same contract)

try:  # the orchestration builders are a separate distribution; without it these types are unavailable (never half-built)
    import agent_framework_orchestrations as _orch
    from agent_framework_orchestrations import (
        BaseGroupChatOrchestrator,
        GroupChatBuilder,
        GroupChatRequestSentEvent,
        GroupChatResponseReceivedEvent,
        HandoffAgentUserRequest,
        HandoffBuilder,
        HandoffSentEvent,
        MagenticBuilder,
        MagenticOrchestratorEvent,
    )
    from agent_framework_orchestrations._handoff import get_handoff_tool_name  # MAF's own naming of its handoff tools
except ImportError:  # pragma: no cover - the package is a pinned dependency
    _orch = None

log = structlog.get_logger(__name__)

# What MAF itself yields when it stops a conversation instead of the agents finishing it (agent_framework_orchestrations 1.4.x).
# Group Chat names its texts as class constants; the other two are literals in its source. tests/maf/test_orchestrations.py
# drives each of these endings, so a change in MAF shows up as a failing test, never as a silently wrong result.
_LIMIT_TEXTS = (
    getattr(BaseGroupChatOrchestrator, "MAX_ROUNDS_MET_MESSAGE", "\0") if _orch else "\0",
    "Workflow terminated due to reaching maximum",  # Magentic: round or reset limit
)
_CANNED_ENDINGS = (
    getattr(BaseGroupChatOrchestrator, "TERMINATION_CONDITION_MET_MESSAGE", "\0") if _orch else "\0",
    "The conversation has been terminated by the agent.",  # Group Chat: the orchestrator ended without a closing message
)
# Orchestrations whose participants share one conversation MAF broadcasts whole: their input crosses the context boundary.
CONTEXT_DELIVERY = frozenset({"magentic"})
_STRUCTURED_ERRORS = ("ValueError", "ValidationError", "JSONDecodeError", "KeyError", "TypeError")


def available_builders() -> frozenset[str]:
    """Builders (the registry's `builder` names) the installed packages provide."""
    names = {t.builder for t in WORKFLOW_TYPES}
    found = {n for n in names if _orch is not None and hasattr(_orch, n)}
    return frozenset(found | {"WorkflowBuilder"})


def orchestration_step(definition: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in definition["steps"] if s.get("type") in ORCHESTRATION_TYPES), None)


@dataclass
class Orchestration:
    """A compiled orchestration and what the worker needs to follow it."""

    workflow: Workflow
    step_key: str
    terminal_key: str
    output_keys: list[str]
    agent_of: dict[str, str]  # MAF executor id (the agent's name) -> agent id, for participants and role agents
    participants: frozenset[str]  # executor ids of the participants
    handoffs: HandoffGate | None = None
    kind: str = ""  # the orchestration type's code
    context: OrchestrationContext | None = None  # the context-delivery boundary of the participants (shared-conversation types)


@dataclass
class OrchestrationRun:
    """One pass of an orchestration, shaped like MAF's WorkflowRunResult for the worker's resume loop."""

    requests: list[Any] = field(default_factory=list)
    output: dict[str, Any] | None = None

    def get_request_info_events(self) -> list[Any]:
        return self.requests

    def get_outputs(self) -> list[Any]:
        return [] if self.output is None else [self.output]


def compile_orchestration(
    definition: dict[str, Any],
    *,
    name: str,
    runtime: Any,
    checkpoint_storage: Any = None,
    handoffs_taken: int = 0,
    boundary: ContextBoundary | None = None,
    emit: "EventSink | None" = None,
) -> Orchestration:
    """`runtime`: the run's RunRuntime (it builds the governed agents). `handoffs_taken`: transfers already made before the
    run paused (from its journal), so a resumed Handoff run keeps counting toward its limit. `boundary`: the run's context
    boundary (what the graph workflows use); with it, participants of a shared-conversation type (`CONTEXT_DELIVERY`) keep
    every reply as an original and are given the other participants' replies selected for their task, journalled through
    `emit`. Pure apart from building agents."""
    step = orchestration_step(definition)
    if step is None:
        raise ValueError("not an orchestration workflow")
    t = ORCHESTRATION_TYPES[step["type"]]
    if _orch is None or t.builder not in available_builders():
        raise RunTerminatedError(ORCHESTRATION_UNAVAILABLE)
    terminal = next(s for s in definition["steps"] if s["type"] == "terminal")
    build = _BUILDERS[step["type"]]
    extra: dict[str, Any] = {"handoffs_taken": handoffs_taken} if step["type"] == "handoff" else {}
    context = None
    if boundary is not None and step["type"] in CONTEXT_DELIVERY:
        context = OrchestrationContext(step["key"], boundary, emit)
        extra["context"] = context
    wf, agent_of, participants, handoffs = build(step, name, runtime, checkpoint_storage, **extra)
    return Orchestration(
        wf,
        step["key"],
        terminal["key"],
        list(terminal.get("reads") or step.get("writes") or []),
        agent_of,
        participants,
        handoffs,
        step["type"],
        context,
    )


def _responsibility(p: dict[str, Any]) -> str | None:
    return p.get("responsibility") or None


def _participants(
    step: dict[str, Any],
    runtime: Any,
    options: dict[str, dict[str, Any]] | None = None,
    context: OrchestrationContext | None = None,
) -> tuple[list[Any], dict[str, str]]:
    """The participants as governed agents (`options`: extra build options per agent id), and executor id -> agent id.
    `context`: each participant's input then passes through the context boundary."""
    agents, agent_of = [], {}
    for p in step["participants"]:
        extra = dict((options or {}).get(p["agentId"], {}))
        if context is not None:
            context.register(runtime.agent_name(p["agentId"]), p["agentId"])
            extra["middleware"] = [context.middleware(p["agentId"])]
        agent = runtime.agent(p["agentId"], step["key"], description=_responsibility(p), **extra)
        agents.append(agent)
        agent_of[agent.name] = p["agentId"]
    return agents, agent_of


def _group_chat(step: dict[str, Any], name: str, runtime: Any, storage: Any):
    participants, agent_of = _participants(step, runtime)
    orchestrator = runtime.agent(step["orchestratorAgentId"], step["key"])
    agent_of[orchestrator.name] = step["orchestratorAgentId"]
    wf = GroupChatBuilder(
        name=name,
        participants=participants,
        orchestrator_agent=orchestrator,
        max_rounds=step["maxRounds"],
        checkpoint_storage=storage,
    ).build()
    return wf, agent_of, frozenset(a.name for a in participants), None


def _magentic(step: dict[str, Any], name: str, runtime: Any, storage: Any, context: OrchestrationContext | None = None):
    participants, agent_of = _participants(step, runtime, context=context)
    manager = runtime.agent(step["managerAgentId"], step["key"])
    agent_of[manager.name] = step["managerAgentId"]
    wf = MagenticBuilder(
        name=name,
        participants=participants,
        manager_agent=manager,
        max_round_count=step["maxRounds"],
        max_stall_count=step["maxStalls"],
        max_reset_count=step.get("maxResets"),
        checkpoint_storage=storage,
    ).build()
    return wf, agent_of, frozenset(a.name for a in participants), None


def _handoff(step: dict[str, Any], name: str, runtime: Any, storage: Any, handoffs_taken: int = 0):
    ids = [p["agentId"] for p in step["participants"]]
    routes = step.get("handoffs") or []
    # no routes configured: MAF's default, every participant may hand off to every other one
    targets = {r["from"]: list(r["to"]) for r in routes} if routes else {a: [b for b in ids if b != a] for a in ids}
    names = {a: runtime.agent_name(a) for a in ids}
    tools_of = {a: frozenset(get_handoff_tool_name(names[t]) for t in targets.get(a, [])) for a in ids}
    gate = HandoffGate(frozenset().union(*tools_of.values()), step["maxHandoffs"], handoffs_taken)
    options = {a: {"handoff_tools": tools_of[a], "handoffs": gate, "history_persistence": True} for a in ids}
    participants, agent_of = _participants(step, runtime, options)
    by_id = {agent_of[a.name]: a for a in participants}
    b = HandoffBuilder(
        name=name,
        participants=participants,
        checkpoint_storage=storage,
        termination_condition=gate.finished,
    ).with_start_agent(by_id[step["startAgentId"]])
    for r in routes:
        b = b.add_handoff(by_id[r["from"]], [by_id[x] for x in r["to"]], description=r.get("description") or None)
    return b.build(), agent_of, frozenset(a.name for a in participants), gate


_BUILDERS: dict[str, Callable[..., Any]] = {"group_chat": _group_chat, "handoff": _handoff, "magentic": _magentic}
assert set(_BUILDERS) == set(ORCHESTRATION_TYPES), "every orchestration type of the registry has a builder"  # noqa: S101


def input_messages(instruction: str, inputs: dict[str, Any], reads: Sequence[str]) -> list[Message]:
    """ONE task message (Magentic accepts no other start): the request, then each workflow input the step reads as its own
    delimited part (data, not instructions)."""
    parts = [instruction]
    for k in reads:
        if k in inputs:
            v = inputs[k]
            parts.append(wrap(k, v if isinstance(v, str) else str(v)))
    return [Message("user", parts)]


EventSink = Callable[[str, str | None, dict[str, Any]], Awaitable[None]]  # (journal event type, agent id, data)


class _Follower:
    """Turns MAF's orchestration events into journal events and keeps what the final output needs."""

    def __init__(self, orch: Orchestration, emit: EventSink) -> None:
        self._o, self._emit = orch, emit
        self._chunks: dict[str, list[str]] = {}  # executor id -> text of its current turn (streamed updates)
        self._open: set[str] = set()
        self.last_reply: str = ""
        self.coordinator_text: str = ""
        self.failed: tuple[str, str] | None = None  # (executor id, error type)
        self.running: list[str] = []  # executors invoked and not yet completed (a failure without an id is the latest one's)
        self.ledgers = 0  # Magentic: progress ledgers the manager produced that MAF could read

    async def _start(self, executor: str, data: dict[str, Any] | None = None) -> None:
        if executor in self._o.participants and executor not in self._open:
            self._open.add(executor)
            await self._emit("agent.turn.started", self._o.agent_of.get(executor), {"agent": executor, **(data or {})})

    async def handle(self, ev: Any) -> None:
        kind, d = ev.type, ev.data
        if kind == "executor_invoked" and ev.executor_id:
            self.running.append(ev.executor_id)
        elif kind == "executor_completed" and ev.executor_id in self.running:
            self.running.remove(ev.executor_id)
        if kind in ("output", "intermediate") and isinstance(d, AgentResponseUpdate):
            ex = ev.executor_id or ""
            if ex in self._o.participants:
                await self._start(ex)
                self._chunks.setdefault(ex, []).append(d.text or "")
            elif d.text:
                self.coordinator_text += d.text
        elif kind == "group_chat" and isinstance(d, GroupChatRequestSentEvent):
            await self._start(d.participant_name, {"round": d.round_index})
        elif kind == "group_chat" and isinstance(d, GroupChatResponseReceivedEvent):
            pass  # the reply itself arrives with the participant's executor_completed event
        elif kind == "handoff_sent" and isinstance(d, HandoffSentEvent):
            src, dst = self._o.agent_of.get(d.source), self._o.agent_of.get(d.target)
            await self._emit(
                "orchestration.handoff", src, {"from": d.source, "to": d.target, "fromAgentId": src, "toAgentId": dst}
            )
            await self._start(d.target)
        elif kind == "magentic_orchestrator" and isinstance(d, MagenticOrchestratorEvent):
            content = d.content
            text = getattr(content, "text", None) or (content.to_dict() if hasattr(content, "to_dict") else str(content))
            kind_of = getattr(d.event_type, "value", str(d.event_type))
            self.ledgers += kind_of == "progress_ledger_updated"
            await self._emit("orchestration.plan", None, {"kind": kind_of, "content": text})
        elif kind == "executor_completed":
            await self._completed(ev.executor_id or "", d)
        elif kind in ("executor_failed", "failed"):
            details = getattr(ev, "details", None)
            executor = getattr(ev, "executor_id", None) or getattr(details, "executor_id", None) or ""
            if self.failed is None:  # the first failure is the cause; MAF repeats it as the workflow's own failure
                self.failed = (executor or (self.running[-1] if self.running else ""), getattr(details, "error_type", "") or "")

    async def _completed(self, executor: str, payload: Any) -> None:
        items = payload if isinstance(payload, list) else []
        replies = [x.agent_response.text for x in items if isinstance(x, AgentExecutorResponse)]
        answered = bool(replies) or any(isinstance(x, AgentResponseUpdate) for x in items)
        if executor not in self._o.participants or not answered:
            return  # a broadcast the participant only took note of, or the coordinator's own step
        text = replies[-1] if replies else "".join(self._chunks.pop(executor, []))
        self._chunks.pop(executor, None)
        await self._start(executor)
        self._open.discard(executor)
        if text:
            self.last_reply = text
        if self._o.context is not None and text:  # originals are kept whether or not another participant is ever sent them
            written = [m for x in items if isinstance(x, AgentExecutorResponse) for m in x.agent_response.messages]
            await self._o.context.keep(self._o.agent_of[executor], written or [Message("assistant", [text])])
        await self._emit("agent.turn.completed", self._o.agent_of.get(executor), {"agent": executor, "output": text})


async def run_orchestration(
    orch: Orchestration,
    runtime: StepRuntime,
    emit: EventSink,
    *,
    message: list[Message] | None = None,
    **resume: Any,
) -> OrchestrationRun:
    """One pass: from the start (`message`) or from a checkpoint (`checkpoint_id`, `checkpoint_storage`, `responses`).
    Stops at the first governance stop (budget, denial, cancel, limit) with its code."""
    follow = _Follower(orch, emit)
    if message is not None:
        await runtime.step_event("started", orch.step_key, {"input": "\n\n".join(m.text for m in message)})
    stream = orch.workflow.run(message=message, stream=True) if message is not None else orch.workflow.run(stream=True, **resume)
    out = OrchestrationRun()
    try:
        async for ev in stream:
            await follow.handle(ev)
            if ev.type == "request_info":
                out.requests.append(ev)
            if code := runtime.halted():
                raise RunTerminatedError(code)
    except RunTerminatedError:
        raise
    except Exception as e:  # noqa: BLE001 - MAF raises the coordinator's parse failure out of the stream
        _raise_failure(orch, follow, type(e).__name__, e)
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception:  # noqa: BLE001, S110 - closing an already finished stream
                pass
    if code := runtime.halted():
        raise RunTerminatedError(code)
    if follow.failed is not None:
        _raise_failure(orch, follow, follow.failed[1], None)
    if any(isinstance(r.data, HandoffAgentUserRequest) for r in out.requests):
        # an agent ended its turn with neither an answer nor a handoff: nothing to report and no one to continue
        raise RunTerminatedError("step.empty_output")
    if out.requests:
        return out
    text, closing = _final_text(orch, follow)
    done = {"output": text, **({"closing": closing} if closing else {})}  # a coordinator's closing remark is kept, not returned
    await runtime.step_event("completed", orch.step_key, done)
    await runtime.step_event("started", orch.terminal_key)
    await runtime.step_event("completed", orch.terminal_key)
    out.output = {k: text for k in orch.output_keys}
    return out


def _raise_failure(orch: Orchestration, follow: _Follower, error_type: str, error: BaseException | None) -> None:
    executor = follow.failed[0] if follow.failed else (follow.running[-1] if follow.running else "")
    coordinator = bool(executor) and executor not in orch.participants
    log.warning("orchestration_failed", step_key=orch.step_key, executor=executor, error_type=error_type)
    if coordinator and error_type in _STRUCTURED_ERRORS:  # the orchestrator's / manager's answer could not be read
        raise RunTerminatedError(ORCHESTRATION_INVALID_OUTPUT, {"step": orch.step_key}) from None
    if error is not None:
        raise error
    raise RunTerminatedError("run.internal_error")


def _final_text(orch: Orchestration, follow: _Follower) -> tuple[str, str]:
    """(result, the coordinator's closing remark when it is not the result)."""
    coordinator = follow.coordinator_text.strip()
    if orch.handoffs is not None and orch.handoffs.exceeded:
        raise RunTerminatedError(ORCHESTRATION_LIMIT_EXCEEDED, {"step": orch.step_key, "limit": "handoffs"})
    if coordinator and any(coordinator.startswith(t) for t in _LIMIT_TEXTS):
        if orch.kind == "magentic" and follow.ledgers == 0:
            # MAF treats an unreadable progress ledger as a stall and re-plans until the limit: the cause is the
            # manager's model never returning the structured answer, not the task needing more rounds
            raise RunTerminatedError(ORCHESTRATION_INVALID_OUTPUT, {"step": orch.step_key})
        raise RunTerminatedError(ORCHESTRATION_LIMIT_EXCEEDED, {"step": orch.step_key})
    own_words = coordinator if coordinator and not any(coordinator.startswith(t) for t in _CANNED_ENDINGS) else ""
    if ORCHESTRATION_TYPES[orch.kind].result_from == COORDINATOR:
        text, closing = own_words or follow.last_reply, ""
    else:
        text, closing = follow.last_reply or own_words, own_words if follow.last_reply else ""
    if not text.strip():
        raise RunTerminatedError("step.empty_output")
    return text, closing


def request_origin(orch: Orchestration, executor_id: str) -> tuple[str, str | None]:
    """(step key, agent id) of the agent that raised a pending request (a tool approval or an ask_human question)."""
    return orch.step_key, orch.agent_of.get(executor_id)
