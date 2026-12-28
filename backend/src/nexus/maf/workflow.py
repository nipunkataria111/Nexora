"""WorkflowCompiler: published definition (immutable JSON) -> MAF Workflow graph.

Every step becomes one or more MAF executors that exchange a single tiny message type (`Go`); data moves through workflow
state (`reads`/`writes`), which MAF checkpoints. Agent output is UNTRUSTED data: it is stored under `writes` keys and later
given to other agents only as separate, delimited user messages, never merged into instructions. Each successful reply is also
kept as an immutable output version with a structured handoff (`nexus.maf.context`). What a later step is given of it is
decided per task; the delivery and its completeness are kept in state under `__context__.<step>` and the reply is checked
against what the step was given.

Semantics fixed here (decision register N-17/N-18, proposed):
* an agent step's final text is written to EVERY key in `writes`; parallel agents' texts are joined under agent-name headings;
* a `router` step reads exactly one state key whose value must equal an outgoing edge label (else the default edge, else the run
  fails with `step.unhandled`); an `agentic_router` asks its agent to answer with one label (exact, case-insensitive match);
* a `terminal` step outputs `{read_key: value}` for its `reads`;
* tool steps pass `{read_key: value}` as the tool arguments (ADR-005: no free-form toolArguments) through the same ToolGate
  as agent tool calls.
* loops: a router branch with `maxIterations` goes back to an earlier step. The router counts in workflow state how often it
  took the branch since the loop was entered; taking it once more than allowed fails the run with `loop_limit_exceeded`.
  Leaving through any other branch resets the count, so a loop entered again (an inner loop) counts afresh. A step on a loop
  counts its passes; from its second pass its tool calls get ids of their own (first-pass ids are unchanged). MAF's own
  superstep ceiling (`max_iterations`) is set from those limits as a safety net and maps to the same failure code.
Failures raise RunTerminatedError(code); the worker maps that to the run's failure_code.
"""

import inspect
import json
import math
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from agent_framework import (
    AgentExecutor,
    AgentExecutorRequest,
    AgentExecutorResponse,
    Case,
    Default,
    Executor,
    SupportsAgentRun,
    Workflow,
    WorkflowBuilder,
    WorkflowContext,
    WorkflowConvergenceException,
    handler,
    register_checkpoint_type,
    response_handler,
)

from nexus.core.errors import DomainError
from nexus.domain.hitl import check_step_answer
from nexus.domain.runs import LOOP_LIMIT_EXCEEDED
from nexus.domain.workflows import loop_steps
from nexus.maf.context.boundary import ContextBoundary
from nexus.maf.context.compaction import OutputCompactor
from nexus.maf.context.engine import ContextEngine, Dependency, OutputStore, Producer
from nexus.maf.context.verify import after_run, check_answer, context_state_key, log_step, publishable, summarise
from nexus.maf.tools import ANSWER_NOT_JOURNALED, ToolOutcome, ToolRefusedError

INSTRUCTION_KEY = "__instruction__"
DEFAULT_LABEL = "__default__"
PASS_PREFIX = "__pass__."  # noqa: S105 - + step key: how many times a step on a loop has started
LOOP_PREFIX = "__loop__."  # + "<router key>.<branch label>": times the loop branch was taken since the loop was entered
# Values a step's reported input does not repeat: a tool step's result (shown with its tool call) and what a person answered.
_NOT_JOURNALED = {"tool": "(tool result: not recorded here; see that step's tool call)", "human_input": ANSWER_NOT_JOURNALED}


class RunTerminatedError(DomainError):
    """A governance/engine failure that must fail the run with a stable code (never carries internal detail)."""

    code = "run.terminated"
    status_hint = 409

    def __init__(self, failure_code: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(failure_code)
        self.failure_code = failure_code
        self.detail = detail or {}  # safe, structured facts for the run journal (never internal error text)


@dataclass
class RunInput:
    instruction: str
    inputs: dict[str, Any] = field(default_factory=dict)


@dataclass
class Go:
    label: str | None = None


@dataclass
class HumanQuestion:
    """What a human_input step asks (carried by MAF's native request_info event and stored in the checkpoint)."""

    step_key: str
    question: str
    options: list[str] | None = None


for _t in (RunInput, Go, HumanQuestion):
    register_checkpoint_type(_t)
CHECKPOINT_TYPES = [f"{_t.__module__}:{_t.__qualname__}" for _t in (RunInput, Go, HumanQuestion)]


class StepRuntime(Protocol):
    """What the compiled graph needs from the outside world (injected; fakes in tests)."""

    def agent(self, agent_id: str, step_key: str) -> SupportsAgentRun: ...
    def agent_name(self, agent_id: str) -> str: ...
    async def run_tool(self, tool_id: str, step_key: str, arguments: dict[str, Any], *, pass_number: int = 1) -> ToolOutcome: ...
    async def step_event(self, kind: str, step_key: str, data: dict[str, str] | None = None) -> None:
        """kind: 'started' | 'completed'. Lets the worker record live progress without depending on MAF's event shapes.
        `data` is what an agent step was given ('input', when it starts) or answered ('output', when it completes)."""

    def halted(self) -> str | None:
        """A governance stop (budget, denial, cancel) recorded during this run. A stopped agent returns normally, so every
        step checks this and ends the run instead of feeding a '[stopped]' placeholder to the next step."""

    def begin_pass(self, step_key: str, number: int) -> None:
        """A step on a loop starts its `number`-th pass (only called for such steps): its agents' tool-call ids follow it."""


def _check_halt(rt: "StepRuntime") -> None:
    code = rt.halted()
    if code:
        raise RunTerminatedError(code)


def _next_pass(ctx: WorkflowContext[Any], rt: "StepRuntime", step_key: str) -> int:
    n = int(ctx.get_state(PASS_PREFIX + step_key) or 0) + 1
    ctx.set_state(PASS_PREFIX + step_key, n)
    rt.begin_pass(step_key, n)
    return n


def passes_from_state(state: Any) -> dict[str, int]:
    """Pass numbers of the loop steps held in a checkpoint's workflow state (a run resumed there continues those passes)."""
    found: dict[str, int] = {}
    stack = [state]
    while stack:  # the state is nested by MAF; look for our own keys wherever they are
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(k, str) and k.startswith(PASS_PREFIX) and isinstance(v, int):
                    found[k[len(PASS_PREFIX) :]] = v
                elif isinstance(v, dict):
                    stack.append(v)
    return found


def _count_loop(ctx: WorkflowContext[Any], step_key: str, loops: dict[str, int], label: str) -> dict[str, Any] | None:
    """Counts a loop branch about to be taken; None when the router has no loop branches or another branch is taken."""
    if not loops:
        return None
    if label not in loops:
        for lb in loops:  # leaving the loop: entering it again counts afresh
            ctx.set_state(f"{LOOP_PREFIX}{step_key}.{lb}", 0)
        return None
    key, limit = f"{LOOP_PREFIX}{step_key}.{label}", loops[label]
    taken = int(ctx.get_state(key) or 0)
    info = {"step": step_key, "branch": label, "iteration": taken + 1, "maxIterations": limit}
    if taken >= limit:
        raise RunTerminatedError(LOOP_LIMIT_EXCEEDED, {**info, "iteration": taken})
    ctx.set_state(key, taken + 1)
    return info


async def guard_loops(run: Awaitable[Any]) -> Any:
    """MAF's superstep ceiling is the loop safety net: reaching it fails the run like an exhausted loop branch."""
    try:
        return await run
    except WorkflowConvergenceException:
        raise RunTerminatedError(LOOP_LIMIT_EXCEEDED, {"ceiling": "supersteps"}) from None


def _text(value: Any) -> str:
    """The complete value. Nothing is ever cut here: a request too large for the agent's context is refused explicitly by the
    budget middleware, and a large agent output can be delivered as an excerpt with the rest retrievable."""
    return value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)


class _Start(Executor):
    def __init__(self) -> None:
        super().__init__(id="__start__")

    @handler
    async def start(self, msg: RunInput, ctx: WorkflowContext[Go]) -> None:
        ctx.set_state(INSTRUCTION_KEY, msg.instruction)
        for k, v in msg.inputs.items():
            ctx.set_state(k, v)
        await ctx.send_message(Go())


def _readable_input(instruction: str, upstream: Sequence[tuple[str, str]]) -> str:
    """What an agent step was given, as one text for people. The model gets the same values as separate delimited messages.
    What earlier steps handed over comes first, so a one-line preview of the text names it rather than the request."""
    if not upstream:
        return instruction
    return "\n\n".join([*(f"**{source}**\n\n{value}" for source, value in upstream), f"**Request**\n\n{instruction}"])


class _Prepare(Executor):
    def __init__(
        self,
        step_key: str,
        reads: Sequence[str],
        rt: StepRuntime,
        labels: Sequence[str] = (),
        sources: dict[str, str] | None = None,
        hidden: dict[str, str] | None = None,
        context: ContextEngine | None = None,
        agent_ids: Sequence[str] = (),
        compactor: OutputCompactor | None = None,
        on_loop: bool = False,
    ) -> None:
        super().__init__(id=f"{step_key}.prepare")
        self._key, self._reads, self._labels, self._rt = step_key, list(reads), list(labels), rt
        self._sources, self._hidden = sources or {}, hidden or {}
        self._context = context or ContextEngine()
        self._agent_ids, self._compactor, self._on_loop = list(agent_ids), compactor, on_loop
        self._boundary = ContextBoundary(self._context, compactor)

    @handler
    async def prepare(self, msg: Go, ctx: WorkflowContext[AgentExecutorRequest]) -> None:
        _check_halt(self._rt)
        iteration = _next_pass(ctx, self._rt, self._key) if self._on_loop else None
        instruction = str(ctx.get_state(INSTRUCTION_KEY) or "")
        found = await self._deliver(instruction, ctx)
        everything = [d for upstream in found for d in upstream]
        report = summarise(everything, self._key, self._agent_ids)
        data = {"input": self._shown(instruction, found)}
        if iteration is not None:
            data["iteration"] = str(iteration)
        if report is not None:
            ctx.set_state(context_state_key(self._key), report)
            data["context"] = json.dumps(publishable(report), ensure_ascii=False)
            log_step("context_step_prepared", self._key, report)
        await self._rt.step_event("started", self._key, data)
        for i, upstream in enumerate(found):
            parts = self._context.messages(instruction, upstream, self._labels)
            target = None if len(found) == 1 else f"{self._key}.agent.{i}"
            await ctx.send_message(AgentExecutorRequest(messages=parts, should_respond=True), target_id=target)

    async def _deliver(self, instruction: str, ctx: WorkflowContext[AgentExecutorRequest]) -> list[list[Dependency]]:
        """What each agent of the step is given of its `reads` (the context boundary, shared with orchestrations). A router's
        choice may hinge on any detail: lossless only."""
        return await self._boundary.for_state(
            self._key,
            self._agent_ids,
            instruction,
            self._reads,
            ctx.get_state,
            ctx.set_state,
            _text,
            may_select=not self._labels,
        )

    def _shown(self, instruction: str, found: Sequence[Sequence[Dependency]]) -> str:
        texts = [
            _readable_input(
                instruction, [(self._sources.get(d.key, d.key), self._hidden.get(d.key, d.content)) for d in upstream]
            )
            for upstream in found
        ]
        if len(set(texts)) == 1:
            return texts[0]
        return "\n\n".join(f"# Given to {self._rt.agent_name(a)}\n\n{t}" for a, t in zip(self._agent_ids, texts, strict=True))


class _Collect(Executor):
    def __init__(
        self,
        step_key: str,
        writes: Sequence[str],
        rt: StepRuntime,
        names: dict[str, str] | None = None,
        agents: dict[str, str] | None = None,  # agent executor id -> agent id
        context: ContextEngine | None = None,
        reads: Sequence[str] = (),
        verify: bool = False,
        compactor: OutputCompactor | None = None,
    ) -> None:
        super().__init__(id=f"{step_key}.collect")
        self._key, self._writes, self._names, self._rt = step_key, list(writes), names or {}, rt
        self._agents, self._context = agents or {}, context or ContextEngine()
        self._reads, self._verify, self._compactor = list(reads), verify, compactor

    async def _complete(self, responses: Sequence[AgentExecutorResponse], value: str, ctx: WorkflowContext[Go]) -> None:
        """Originals and handoffs are stored first, then the state value is written and the step reported completed."""
        refs = await self._context.record(
            self._key, [(self._agents[r.executor_id], r.agent_response.text) for r in responses if r.executor_id in self._agents]
        )
        for k in self._writes:
            ctx.set_state(k, value)
        self._context.link(ctx.set_state, self._writes, value, refs)
        data = {"output": value}
        report = ctx.get_state(context_state_key(self._key))
        if report is not None:
            report = after_run(report, [] if self._compactor is None else self._compactor.retrievals(self._key))
            summary = {"completeness": report["completeness"], "retrieval": report["model_retrieval"]}
            if self._verify:
                sources = [str(ctx.get_state(INSTRUCTION_KEY) or ""), *(_text(ctx.get_state(k)) for k in self._reads)]
                report = check_answer(report, value, sources)
                answer = report["answer_check"]
                summary.update(answer, contradictions=len(answer["contradictions"]))
            ctx.set_state(context_state_key(self._key), report)
            data["contextCheck"] = json.dumps(summary)
            log_step("context_step_completed", self._key, report)
        await self._rt.step_event("completed", self._key, data)
        await ctx.send_message(Go())

    @handler
    async def one(self, resp: AgentExecutorResponse, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        await self._complete([resp], resp.agent_response.text, ctx)

    @handler
    async def many(self, resps: list[AgentExecutorResponse], ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        ordered = sorted(resps, key=lambda r: r.executor_id)  # deterministic regardless of completion order
        joined = "\n\n".join(f"## {self._names.get(r.executor_id, r.executor_id)}\n{r.agent_response.text}" for r in ordered)
        await self._complete(ordered, joined, ctx)


class _AgenticRoute(Executor):
    def __init__(
        self,
        step_key: str,
        writes: Sequence[str],
        labels: Sequence[str],
        has_default: bool,
        rt: StepRuntime,
        agent_id: str,
        context: ContextEngine,
        loops: dict[str, int] | None = None,
    ) -> None:
        super().__init__(id=f"{step_key}.route")
        self._key, self._writes, self._labels, self._default, self._rt = step_key, list(writes), list(labels), has_default, rt
        self._agent, self._context, self._loops = agent_id, context, loops or {}

    @handler
    async def route(self, resp: AgentExecutorResponse, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        # The label is the agent's LAST message: its reply also holds whatever it wrote before pausing for a person.
        messages = resp.agent_response.messages
        answer = (messages[-1].text if messages else "").strip().strip("\"'`.").strip()
        match = next((lb for lb in self._labels if lb.lower() == answer.lower()), None)
        if match is None and not self._default:
            raise RunTerminatedError("step.unhandled")
        loop = _count_loop(ctx, self._key, self._loops, match or DEFAULT_LABEL)
        # The reply is kept as an output, but not linked to `writes`: those keys hold the route label, not the reply.
        await self._context.record(self._key, [(self._agent, resp.agent_response.text)])
        for k in self._writes:
            ctx.set_state(k, match or DEFAULT_LABEL)
        data = {"output": resp.agent_response.text}
        if loop is not None:
            data["loop"] = json.dumps(loop)
        await self._rt.step_event("completed", self._key, data)
        await ctx.send_message(Go(label=match or DEFAULT_LABEL))


class _Router(Executor):
    def __init__(
        self,
        step_key: str,
        read: str,
        labels: Sequence[str],
        has_default: bool,
        rt: StepRuntime,
        loops: dict[str, int] | None = None,
    ) -> None:
        super().__init__(id=step_key)
        self._key, self._read, self._labels, self._default, self._rt = step_key, read, list(labels), has_default, rt
        self._loops = loops or {}

    @handler
    async def route(self, msg: Go, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        await self._rt.step_event("started", self._key)
        value = _text(ctx.get_state(self._read)).strip()
        match = next((lb for lb in self._labels if lb == value), None)
        if match is None and not self._default:
            raise RunTerminatedError("step.unhandled")
        loop = _count_loop(ctx, self._key, self._loops, match or DEFAULT_LABEL)
        await self._rt.step_event("completed", self._key, None if loop is None else {"loop": json.dumps(loop)})
        await ctx.send_message(Go(label=match or DEFAULT_LABEL))


class _ToolStep(Executor):
    def __init__(
        self,
        step_key: str,
        tool_id: str,
        reads: Sequence[str],
        writes: Sequence[str],
        runtime: StepRuntime,
        on_loop: bool = False,
    ) -> None:
        super().__init__(id=step_key)
        self._key, self._tool, self._reads, self._writes, self._rt = step_key, tool_id, list(reads), list(writes), runtime
        self._on_loop = on_loop

    @handler
    async def run(self, msg: Go, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        iteration = _next_pass(ctx, self._rt, self._key) if self._on_loop else 1
        await self._rt.step_event("started", self._key, None if iteration == 1 else {"iteration": str(iteration)})
        args = {k: ctx.get_state(k) for k in self._reads}
        try:
            # a later pass of a step on a loop is a new call: its deterministic id carries the pass (pass 1 keeps the old id)
            out = await (
                self._rt.run_tool(self._tool, self._key, args)
                if iteration == 1
                else self._rt.run_tool(self._tool, self._key, args, pass_number=iteration)
            )
        except ToolRefusedError as d:
            raise RunTerminatedError(d.code) from None
        if not out.ok:
            raise RunTerminatedError(out.error_code or "tool.failed")
        for k in self._writes:
            ctx.set_state(k, out.content)
        await self._rt.step_event("completed", self._key)
        await ctx.send_message(Go())


class _HumanInput(Executor):
    """Native MAF request_info / response_handler: the workflow ends its pass with a pending request (persisted in the
    checkpoint); a person answers through the API and the run resumes at this step's response handler."""

    def __init__(self, step_key: str, question: str, options: list[str] | None, writes: Sequence[str], rt: StepRuntime) -> None:
        super().__init__(id=step_key)
        self._key, self._q, self._options, self._writes, self._rt = step_key, question, options, list(writes), rt

    @handler
    async def ask(self, msg: Go, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        await self._rt.step_event("started", self._key)
        await ctx.request_info(HumanQuestion(self._key, self._q, self._options), str)

    @response_handler
    async def answered(self, original_request: HumanQuestion, answer: str, ctx: WorkflowContext[Go]) -> None:
        _check_halt(self._rt)
        try:
            value = check_step_answer(self._options, answer)
        except ValueError:
            raise RunTerminatedError("input.invalid_answer") from None
        for k in self._writes:
            ctx.set_state(k, value)
        await self._rt.step_event("completed", self._key)
        await ctx.send_message(Go())


class _Terminal(Executor):
    def __init__(self, step_key: str, reads: Sequence[str], rt: StepRuntime) -> None:
        super().__init__(id=step_key)
        self._key, self._reads, self._rt = step_key, list(reads), rt

    @handler
    async def end(self, msg: Go, ctx: WorkflowContext[None, dict]) -> None:
        _check_halt(self._rt)
        await self._rt.step_event("started", self._key)
        await self._rt.step_event("completed", self._key)
        await ctx.yield_output({k: ctx.get_state(k) for k in self._reads})


def workflow_name(workflow_id: str, version: int) -> str:
    return f"{workflow_id}:v{version}"


def _sole_producers(definition: dict[str, Any]) -> dict[str, Producer]:
    """State keys that only one single-agent step can have written (not also a workflow input)."""
    writers: dict[str, list[dict[str, Any]]] = {}
    for s in definition["steps"]:
        for key in s.get("writes") or []:
            writers.setdefault(key, []).append(s)
    inputs = definition.get("inputDefinitions") or {}
    return {
        key: Producer(w[0]["key"], w[0]["agentId"])
        for key, w in writers.items()
        if key not in inputs and len(w) == 1 and w[0]["type"] == "agent" and not w[0].get("parallelAgentIds")
    }


def compile_workflow(
    definition: dict[str, Any],
    *,
    name: str,
    runtime: StepRuntime,
    checkpoint_storage: Any = None,
    outputs: OutputStore | None = None,  # None: agent outputs and handoffs are not kept
    compactor: OutputCompactor | None = None,  # None: upstream values are sent whole
) -> Workflow:
    """Pure function of (definition, runtime): same definition => same graph => same graph_signature_hash (spike S-3)."""
    context = ContextEngine(outputs, _sole_producers(definition))
    steps = {s["key"]: s for s in definition["steps"]}
    out_edges: dict[str, list[dict[str, Any]]] = {k: [] for k in steps}
    for e in definition["edges"]:
        out_edges[e["from"]].append(e)
    looping = loop_steps(definition)  # empty for every definition without a loop branch: compiled exactly as before

    sources: dict[str, str] = {}  # state key -> who wrote it, to label an agent step's input
    hidden: dict[str, str] = {}  # state key -> shown instead of its value
    for key, s in steps.items():
        agent_ids = s.get("parallelAgentIds") or ([s["agentId"]] if s.get("agentId") else [])
        producer = ", ".join(runtime.agent_name(a) for a in agent_ids) or key
        for written in s.get("writes") or []:
            sources[written] = f"Output of {producer}"
            if s["type"] in _NOT_JOURNALED:
                hidden[written] = _NOT_JOURNALED[s["type"]]

    entry_of: dict[str, Any] = {}  # first executor of a step
    exit_of: dict[str, Any] = {}  # executor that emits Go for a step
    fan: dict[str, list[Any]] = {}  # parallel agent executors
    for key, s in steps.items():
        t, reads, writes = s["type"], s.get("reads") or [], s.get("writes") or []
        if t == "agent":
            ids = s.get("parallelAgentIds") or [s["agentId"]]
            prep = _Prepare(
                key,
                reads,
                runtime,
                sources=sources,
                hidden=hidden,
                context=context,
                agent_ids=ids,
                compactor=compactor,
                on_loop=key in looping,
            )
            execs = [AgentExecutor(runtime.agent(a, key), id=f"{key}.agent.{i}") for i, a in enumerate(ids)]
            names = {f"{key}.agent.{i}": runtime.agent_name(a) for i, a in enumerate(ids)}
            agent_of = {f"{key}.agent.{i}": a for i, a in enumerate(ids)}
            verify = compactor is not None and compactor.settings_for(key, ids).completeness_validation
            collect = _Collect(key, writes, runtime, names, agent_of, context, reads, verify, compactor)
            entry_of[key], exit_of[key], fan[key] = prep, collect, execs
        elif t == "agentic_router":
            labels = [e["when"] for e in out_edges[key] if e.get("when")]
            has_default = any(e.get("default") for e in out_edges[key])
            prep = _Prepare(
                key, reads, runtime, labels, sources, hidden, context, [s["agentId"]], compactor, on_loop=key in looping
            )
            entry_of[key] = prep
            exit_of[key] = _AgenticRoute(
                key, writes, labels, has_default, runtime, s["agentId"], context, _loop_branches(out_edges[key])
            )
            fan[key] = [AgentExecutor(runtime.agent(s["agentId"], key), id=f"{key}.agent.0")]
        elif t == "tool":
            entry_of[key] = exit_of[key] = _ToolStep(key, s["toolId"], reads, writes, runtime, on_loop=key in looping)
        elif t == "human_input":
            entry_of[key] = exit_of[key] = _HumanInput(key, s["question"], s.get("options"), writes, runtime)
        elif t == "router":
            labels = [e["when"] for e in out_edges[key] if e.get("when")]
            entry_of[key] = exit_of[key] = _Router(
                key, reads[0], labels, any(e.get("default") for e in out_edges[key]), runtime, _loop_branches(out_edges[key])
            )
        else:  # terminal
            entry_of[key] = exit_of[key] = _Terminal(key, reads, runtime)

    start = _Start()
    terminals = [exit_of[k] for k, s in steps.items() if s["type"] == "terminal"]  # only terminal steps produce run output
    ceiling = _superstep_ceiling(definition, entry_of, exit_of, fan)
    b = WorkflowBuilder(
        name=name,
        start_executor=start,
        checkpoint_storage=checkpoint_storage,
        output_from=terminals,
        **({} if ceiling is None else {"max_iterations": ceiling}),
    )
    b.add_edge(start, entry_of[definition["entryStepKey"]])
    for key, s in steps.items():
        agents = fan.get(key)
        if agents and len(agents) == 1:
            b.add_edge(entry_of[key], agents[0])
            b.add_edge(agents[0], exit_of[key])
        elif agents:
            b.add_fan_out_edges(entry_of[key], agents)
            b.add_fan_in_edges(agents, exit_of[key])
        outs = out_edges[key]
        if s["type"] in ("router", "agentic_router"):
            cases = [Case(condition=_label_is(e["when"]), target=entry_of[e["to"]]) for e in outs if e.get("when")]
            default = next((e for e in outs if e.get("default")), None)
            fallback = entry_of[(default or outs[0])["to"]]  # without a default edge the executor raises before reaching it
            b.add_switch_case_edge_group(exit_of[key], [*cases, Default(target=fallback)])
        elif outs:
            b.add_edge(exit_of[key], entry_of[outs[0]["to"]])
    return b.build()


def _loop_branches(edges: Sequence[dict[str, Any]]) -> dict[str, int]:
    """A router's loop branches: label (DEFAULT_LABEL for the default branch) -> how many times it may be taken."""
    return {(e.get("when") or DEFAULT_LABEL): int(e["maxIterations"]) for e in edges if e.get("maxIterations") is not None}


def _superstep_ceiling(definition: dict[str, Any], entry_of, exit_of, fan) -> int | None:
    """None without loop branches (MAF's default stays). Otherwise enough supersteps for every pass the loop limits allow:
    one full pass of the graph, times every loop branch's limit (+1 for the pass that leaves it). The routers' own counters
    stop the run first; this is only the safety net."""
    limits = [int(e["maxIterations"]) for e in definition["edges"] if e.get("maxIterations") is not None]
    if not limits:
        return None
    per_pass = 1 + sum(len({id(entry_of[k]), id(exit_of[k])}) + (1 if fan.get(k) else 0) for k in entry_of)
    return max(_MAF_DEFAULT_SUPERSTEPS, per_pass * math.prod(1 + n for n in limits))


# never stricter than MAF's own default (read from the builder, not restated here)
_MAF_DEFAULT_SUPERSTEPS = inspect.signature(WorkflowBuilder.__init__).parameters["max_iterations"].default


def _label_is(label: str):
    def cond(msg: Any) -> bool:
        return isinstance(msg, Go) and msg.label == label

    return cond
