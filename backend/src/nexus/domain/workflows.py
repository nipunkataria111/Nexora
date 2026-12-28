"""Workflow definition rules (pure). ONE validator, used by save, publish, /validate and (later) the compiler.

Supported step types: tool, agent, human_input, router, agentic_router, terminal, and the orchestration step types of
nexus.domain.workflow_types (group_chat, handoff, magentic). Reserved types (loop, approval, sub_workflow, parallel) and fields
the engine does not implement (objective, toolArguments, expectedOutput, stepBudget, retry, handoffPolicy) are rejected
(ADR-005) rather than stored-and-ignored.

Loops: a graph may only go back to an earlier step through a router branch that carries `maxIterations` (how many times the
branch may be taken, capped by the system's max_loop_iterations). Removing those branches must leave an acyclic graph.

Orchestration workflows are exactly one orchestration step followed by the terminal step.
"""

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from nexus.core.errors import DomainError
from nexus.domain.hitl import MAX_OPTION_CHARS, MAX_OPTIONS, MAX_QUESTION_CHARS, MIN_OPTIONS
from nexus.domain.workflow_types import (
    HANDOFF_ROUTES,
    LOOP_CEILING,
    ORCHESTRATION_TYPES,
    RESPONSIBILITIES,
    START_AGENT,
    WorkflowType,
    role_agent_ids,
)

GRAPH_STEP_TYPES = frozenset({"tool", "agent", "human_input", "router", "agentic_router", "terminal"})
SUPPORTED_STEP_TYPES = GRAPH_STEP_TYPES | frozenset(ORCHESTRATION_TYPES)
RESERVED_STEP_TYPES = frozenset({"loop", "approval", "sub_workflow", "parallel"})
ROUTER_TYPES = frozenset({"router", "agentic_router"})
MAX_RESPONSIBILITY_CHARS, MAX_ROUTE_DESCRIPTION_CHARS = 2000, 500
UNSUPPORTED_STEP_FIELDS = frozenset({"objective", "toolArguments", "expectedOutput", "stepBudget", "retry"})
UNSUPPORTED_WORKFLOW_FIELDS = frozenset({"handoffPolicy"})
INPUT_TYPES = frozenset({"string", "number", "integer", "boolean", "object", "array"})
BUDGET_KEYS = {"maxTokens": int, "maxCost": (int, float, str), "maxTurns": int, "maxToolCalls": int}
MAX_STEPS, MAX_EDGES, MAX_INPUTS, MAX_PARALLEL, MAX_PARTICIPANTS = 100, 300, 50, 8, 16
_KEY = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_STATE_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


class WorkflowInvalidError(DomainError):
    code = "workflow.invalid"
    status_hint = 422

    def __init__(self, issues: list[Issue]) -> None:
        super().__init__("; ".join(f"{i.path}: {i.code}" for i in issues[:10]))
        self.issues = issues


@dataclass(frozen=True)
class AgentRef:
    active: bool
    resolves: bool = True  # False: the agent's model configuration does not resolve (e.g. no model)
    config_error: str | None = None  # why the configuration does not resolve (resolution issue codes), for messages


@dataclass(frozen=True)
class ToolRef:
    enabled: bool
    executable: bool


def canonical_json(definition: dict[str, Any]) -> str:
    return json.dumps(definition, sort_keys=True, separators=(",", ":"), default=str)


def definition_sha256(definition: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(definition).encode()).hexdigest()


def _budget_issues(budget: Any, ceilings: dict[str, Any]) -> list[Issue]:
    if budget is None:
        return []
    if not isinstance(budget, dict):
        return [Issue("workflow.budget_invalid", "budget", "budget must be an object")]
    out: list[Issue] = []
    for k, v in budget.items():
        if k not in BUDGET_KEYS:
            out.append(Issue("workflow.budget_invalid", f"budget.{k}", f"unknown budget key (allowed: {sorted(BUDGET_KEYS)})"))
            continue
        try:
            n = Decimal(str(v))
        except ArithmeticError:
            out.append(Issue("workflow.budget_invalid", f"budget.{k}", "must be a number"))
            continue
        if isinstance(v, bool) or n <= 0:
            out.append(Issue("workflow.budget_invalid", f"budget.{k}", "must be a positive number"))
        elif ceilings.get(k) is not None and n > Decimal(str(ceilings[k])):
            out.append(Issue("workflow.budget_exceeds_ceiling", f"budget.{k}", f"exceeds the system limit ({ceilings[k]})"))
    return out


def _input_issues(defs: Any) -> list[Issue]:
    if not isinstance(defs, dict):
        return [Issue("workflow.inputs_invalid", "inputDefinitions", "must be an object")]
    out: list[Issue] = []
    if len(defs) > MAX_INPUTS:
        out.append(Issue("workflow.inputs_invalid", "inputDefinitions", f"at most {MAX_INPUTS} inputs"))
    for name, d in defs.items():
        p = f"inputDefinitions.{name}"
        if not _STATE_KEY.match(str(name)):
            out.append(Issue("workflow.inputs_invalid", p, "invalid input name"))
        if not isinstance(d, dict) or d.get("type") not in INPUT_TYPES or set(d) - {"type", "required", "description"}:
            out.append(
                Issue("workflow.inputs_invalid", p, f"must be {{type: one of {sorted(INPUT_TYPES)}, required?, description?}}")
            )
    return out


def validate_definition(
    d: dict[str, Any], *, agents: dict[str, AgentRef], tools: dict[str, ToolRef], ceilings: dict[str, Any] | None = None
) -> list[Issue]:
    """d: camelCase definition. agents/tools: project-scoped lookups keyed by id string (absent = not in this project)."""
    issues: list[Issue] = []
    add = lambda code, path, msg: issues.append(Issue(code, path, msg))  # noqa: E731
    steps, edges = d.get("steps") or [], d.get("edges") or []
    if not isinstance(steps, list) or not isinstance(edges, list):
        return [Issue("workflow.shape", "", "steps and edges must be arrays")]
    for f in UNSUPPORTED_WORKFLOW_FIELDS & set(d):
        add("workflow.field_unsupported", f, "this field is not implemented by the engine")
    issues += _budget_issues(d.get("budget"), ceilings or {})
    issues += _input_issues(d.get("inputDefinitions") or {})
    if not steps:
        add("workflow.no_steps", "steps", "at least one step is required")
    if len(steps) > MAX_STEPS:
        add("workflow.too_large", "steps", f"at most {MAX_STEPS} steps")
    if len(edges) > MAX_EDGES:
        add("workflow.too_large", "edges", f"at most {MAX_EDGES} edges")
        return issues

    by_key: dict[str, dict[str, Any]] = {}
    for i, s in enumerate(steps):
        p = f"steps[{i}]"
        if not isinstance(s, dict):
            add("workflow.shape", p, "step must be an object")
            continue
        key = s.get("key")
        if not isinstance(key, str) or not _KEY.match(key):
            add("workflow.step_key_invalid", f"{p}.key", "key must match ^[a-z][a-z0-9_-]{0,63}$")
            continue
        if key in by_key:
            add("workflow.step_key_duplicate", f"{p}.key", f"duplicate step key '{key}'")
            continue
        by_key[key] = s
        for f in UNSUPPORTED_STEP_FIELDS & set(s):
            add("workflow.field_unsupported", f"{p}.{f}", "this field is not implemented by the engine")
        t = s.get("type")
        if t in RESERVED_STEP_TYPES:
            add("workflow.step_type_unsupported", f"{p}.type", f"step type '{t}' is reserved and not implemented yet")
            continue
        if t not in SUPPORTED_STEP_TYPES:
            add("workflow.step_type_invalid", f"{p}.type", f"type must be one of {sorted(SUPPORTED_STEP_TYPES)}")
            continue
        aid, tid, par = s.get("agentId"), s.get("toolId"), s.get("parallelAgentIds") or []
        if t == "tool":
            if not tid:
                add("workflow.step_tool_required", f"{p}.toolId", "tool steps need toolId")
            elif str(tid) not in tools:
                add("workflow.tool_not_found", f"{p}.toolId", "tool does not exist in this project")
            elif not (tools[str(tid)].enabled and tools[str(tid)].executable):
                add("workflow.tool_unavailable", f"{p}.toolId", "tool is disabled or has no executor")
            if aid:
                add("workflow.step_agent_not_allowed", f"{p}.agentId", "tool steps cannot reference an agent")
        elif t in ORCHESTRATION_TYPES:
            if aid or tid or par:
                add("workflow.step_ref_not_allowed", p, f"{t} steps name their agents in participants and roles")
            issues += _orchestration_issues(s, p, ORCHESTRATION_TYPES[t], agents, ceilings or {})
            par = []
        elif t in ("agent", "agentic_router"):
            if not aid:
                add("workflow.step_agent_required", f"{p}.agentId", f"{t} steps need agentId")
            elif str(aid) not in agents:
                add("workflow.agent_not_found", f"{p}.agentId", "agent does not exist in this project")
            elif not agents[str(aid)].active:
                add("workflow.agent_inactive", f"{p}.agentId", "agent is inactive")
            if tid:
                add("workflow.step_tool_not_allowed", f"{p}.toolId", f"{t} steps cannot reference a tool directly")
        else:
            if aid or tid:
                add("workflow.step_ref_not_allowed", p, f"{t} steps cannot reference an agent or tool")
        if par:
            if t != "agent":
                add("workflow.parallel_not_allowed", f"{p}.parallelAgentIds", "only agent steps may fan out")
            elif not isinstance(par, list) or not 2 <= len(par) <= MAX_PARALLEL or len(set(map(str, par))) != len(par):
                add("workflow.parallel_invalid", f"{p}.parallelAgentIds", f"need 2-{MAX_PARALLEL} distinct agents")
            else:
                for j, pid in enumerate(par):
                    if str(pid) not in agents or not agents[str(pid)].active:
                        add("workflow.agent_not_found", f"{p}.parallelAgentIds[{j}]", "agent missing or inactive in this project")
        if t == "human_input":
            _check_human_input(s, p, add)
        if t not in ORCHESTRATION_TYPES:
            for f in sorted(ORCHESTRATION_FIELDS & set(s)):
                add("workflow.field_unsupported", f"{p}.{f}", f"only orchestration steps take {f}")
        for f in ("reads", "writes"):
            v = s.get(f) or []
            if not isinstance(v, list) or not all(isinstance(x, str) and _STATE_KEY.match(x) for x in v) or len(set(v)) != len(v):
                add("workflow.state_key_invalid", f"{p}.{f}", "must be a list of distinct valid state keys")

    entry = d.get("entryStepKey")
    if entry not in by_key:
        add("workflow.entry_invalid", "entryStepKey", "entryStepKey must be the key of a step")

    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_labels: set[tuple[str, str]] = set()
    for i, e in enumerate(edges):
        p = f"edges[{i}]"
        if not isinstance(e, dict) or e.get("from") not in by_key or e.get("to") not in by_key:
            add("workflow.edge_invalid", p, "edge must connect two existing step keys")
            continue
        if e["from"] == e["to"]:
            add("workflow.edge_self_loop", p, "an edge cannot connect a step to itself")
            continue
        when = e.get("when")
        if when is not None and (not isinstance(when, str) or not 1 <= len(when) <= 64):
            add("workflow.edge_invalid", f"{p}.when", "when must be 1-64 characters")
        if e.get("maxIterations") is not None:
            mi = e["maxIterations"]
            if by_key[e["from"]].get("type") not in ROUTER_TYPES:
                add("workflow.loop_edge_invalid", f"{p}.maxIterations", "only a router branch can loop back")
            elif isinstance(mi, bool) or not isinstance(mi, int) or mi < 1:
                add("workflow.loop_limit_invalid", f"{p}.maxIterations", "must be a whole number of at least 1")
            else:
                issues += _ceiling_issues(mi, f"{p}.maxIterations", LOOP_CEILING, ceilings or {})
        if (e["from"], when or "") in seen_labels:
            add("workflow.edge_duplicate", p, "duplicate edge label from the same step")
        seen_labels.add((e["from"], when or ""))
        out[e["from"]].append(e)
    for key, s in by_key.items():
        outs, t = out.get(key, []), s.get("type")
        p = f"steps[{key}]"
        if t == "terminal" and outs:
            add("workflow.terminal_has_edges", p, "terminal steps cannot have outgoing edges")
        elif t in ("router", "agentic_router"):
            if t == "router" and len(s.get("reads") or []) != 1:
                add("workflow.router_reads", p, "a router reads exactly one state key (its value must equal an edge label)")
            if len(outs) < 2:
                add("workflow.router_edges", p, "routers need at least two outgoing edges")
            if any(not e.get("when") and not e.get("default") for e in outs):
                add("workflow.router_edge_unlabelled", p, "every router edge needs `when` or `default: true`")
            if sum(1 for e in outs if e.get("default")) > 1:
                add("workflow.router_default_duplicate", p, "at most one default edge")
        elif t in ("tool", "agent", "human_input") or t in ORCHESTRATION_TYPES:
            if len(outs) != 1:
                add("workflow.step_edges", p, "this step needs exactly one outgoing edge")
            elif outs[0].get("when"):
                add("workflow.edge_label_not_allowed", p, "only routers may label edges")
    if not any(s.get("type") == "terminal" for s in by_key.values()):
        add("workflow.no_terminal", "steps", "at least one terminal step is required")
    orchestration = [k for k, s in by_key.items() if s.get("type") in ORCHESTRATION_TYPES]
    if orchestration and (len(by_key) != 2 or entry != orchestration[0]):
        add(
            "workflow.orchestration_shape",
            "steps",
            "an orchestration workflow is its orchestration step (the entry step) followed by the terminal step",
        )

    # graph checks only make sense on a well-formed structure
    if issues or entry not in by_key:
        return issues
    forward = {k: [e for e in es if e.get("maxIterations") is None] for k, es in out.items()}
    anc = _ancestors(by_key, forward)
    if anc is None:
        add(
            "workflow.cycle",
            "edges",
            "the graph contains a cycle: only a router branch with a maximum number of iterations may go back to an earlier step",
        )
        return issues
    for k, es in out.items():
        for e in es:
            if e.get("maxIterations") is not None and e["to"] not in anc[k]:
                add(
                    "workflow.loop_edge_not_back",
                    f"steps[{k}]",
                    f"the loop branch to '{e['to']}' must go back to an earlier step",
                )
    anc = _reaching(by_key, out)  # with loop branches: a value written later in a loop is there on the next pass
    reachable = _reachable(entry, out)
    for key in by_key:
        if key not in reachable:
            add("workflow.unreachable_step", f"steps[{key}]", "step is not reachable from the entry step")
    inputs = set((d.get("inputDefinitions") or {}).keys())
    for key, s in by_key.items():
        produced = inputs | {w for a in anc[key] for w in (by_key[a].get("writes") or [])}
        for r in s.get("reads") or []:
            if r not in produced:
                add(
                    "workflow.read_unproduced",
                    f"steps[{key}].reads",
                    f"'{r}' is neither a workflow input nor written by an earlier step",
                )
    return issues


def _check_human_input(s: dict[str, Any], p: str, add) -> None:
    """A human_input step pauses the run and asks a person a FIXED question (no templating: nothing from agents or inputs is
    interpolated into what the human reads), optionally restricted to a list of choices. The answer lands in `writes`."""
    q = s.get("question")
    if not isinstance(q, str) or not q.strip() or len(q) > MAX_QUESTION_CHARS:
        add("workflow.question_invalid", f"{p}.question", f"question is required (1-{MAX_QUESTION_CHARS} characters)")
    opts = s.get("options")
    if opts is not None and (
        not isinstance(opts, list)
        or not MIN_OPTIONS <= len(opts) <= MAX_OPTIONS
        or not all(isinstance(o, str) and 1 <= len(o) <= MAX_OPTION_CHARS for o in opts)
        or len(set(opts)) != len(opts)
    ):
        add("workflow.options_invalid", f"{p}.options", f"options must be {MIN_OPTIONS}-{MAX_OPTIONS} distinct strings")
    if s.get("reads"):
        add("workflow.reads_not_allowed", f"{p}.reads", "human_input steps ask a fixed question and cannot read state")
    w = s.get("writes")
    if not isinstance(w, list) or not w:
        add("workflow.writes_required", f"{p}.writes", "human_input steps must write the answer to at least one state key")


def agent_ids_of(definition: dict[str, Any]) -> list[str]:
    """Every distinct agent id a definition references, in first-use order (orchestration participants and roles included)."""
    ids: list[str] = []
    for s in definition["steps"]:
        for a in [s.get("agentId"), *(s.get("parallelAgentIds") or []), *role_agent_ids(s)]:
            if a and a not in ids:
                ids.append(a)
    return ids


ORCHESTRATION_FIELDS = frozenset(
    {"participants", "startAgentId", "handoffs"}
    | {r.field for t in ORCHESTRATION_TYPES.values() for r in t.roles}
    | {lim.field for t in ORCHESTRATION_TYPES.values() for lim in t.limits}
)


def _ceiling_issues(value: int, path: str, ceiling: str, ceilings: dict[str, Any]) -> list[Issue]:
    """A per-workflow limit is capped by its system ceiling; an unset ceiling fails closed (decision N-3)."""
    top = ceilings.get(ceiling)
    if top is None:
        return [Issue("workflow.limit_ceiling_unset", path, f"the system limit {ceiling} is not configured")]
    if value > int(top):
        return [Issue("workflow.limit_exceeds_ceiling", path, f"exceeds the system limit ({top})")]
    return []


def _agent_issues(aid: Any, path: str, agents: dict[str, AgentRef]) -> list[Issue]:
    ref = agents.get(str(aid)) if isinstance(aid, str) and aid else None
    if ref is None:
        return [Issue("workflow.agent_not_found", path, "agent does not exist in this project")]
    if not ref.active:
        return [Issue("workflow.agent_inactive", path, "agent is inactive")]
    if not ref.resolves:
        why = f" ({ref.config_error})" if ref.config_error else ""
        return [Issue("workflow.agent_config_invalid", path, f"the agent's model configuration does not resolve{why}")]
    return []


def _orchestration_issues(
    s: dict[str, Any], p: str, t: WorkflowType, agents: dict[str, AgentRef], ceilings: dict[str, Any]
) -> list[Issue]:
    issues: list[Issue] = []
    add = lambda code, path, msg: issues.append(Issue(code, path, msg))  # noqa: E731
    allowed = {"participants"} | {r.field for r in t.roles} | {lim.field for lim in t.limits}
    allowed |= {"startAgentId"} if START_AGENT in t.features else set()
    allowed |= {"handoffs"} if HANDOFF_ROUTES in t.features else set()
    for f in sorted((ORCHESTRATION_FIELDS & set(s)) - allowed):
        add("workflow.field_unsupported", f"{p}.{f}", f"{t.code} steps do not take {f}")

    parts = s.get("participants")
    ids: list[str] = []
    if not isinstance(parts, list) or not t.min_participants <= len(parts) <= MAX_PARTICIPANTS:
        add(
            "workflow.participants_invalid",
            f"{p}.participants",
            f"{t.min_participants} to {MAX_PARTICIPANTS} participants are required",
        )
        parts = parts if isinstance(parts, list) else []
    for i, x in enumerate(parts):
        q = f"{p}.participants[{i}]"
        if not isinstance(x, dict) or set(x) - {"agentId", "responsibility"}:
            add("workflow.participants_invalid", q, "a participant is {agentId, responsibility?}")
            continue
        r = x.get("responsibility")
        if r is not None and (RESPONSIBILITIES not in t.features or not isinstance(r, str) or len(r) > MAX_RESPONSIBILITY_CHARS):
            add("workflow.participants_invalid", f"{q}.responsibility", f"at most {MAX_RESPONSIBILITY_CHARS} characters")
        issues += _agent_issues(x.get("agentId"), f"{q}.agentId", agents)
        if str(x.get("agentId")) in ids:
            add("workflow.participants_invalid", f"{q}.agentId", "each agent can be a participant only once")
        ids.append(str(x.get("agentId")))
    for r in t.roles:
        aid = s.get(r.field)
        if not aid:
            add("workflow.role_required", f"{p}.{r.field}", f"{r.name} is required")
            continue
        issues += _agent_issues(aid, f"{p}.{r.field}", agents)
        if str(aid) in ids:  # MAF names every executor after its agent: one agent cannot hold two places
            add("workflow.role_conflict", f"{p}.{r.field}", f"the {r.name} cannot also be a participant")
    if START_AGENT in t.features and str(s.get("startAgentId")) not in ids:
        add("workflow.start_agent_invalid", f"{p}.startAgentId", "the start agent must be one of the participants")
    if HANDOFF_ROUTES in t.features:
        issues += _route_issues(s.get("handoffs"), p, ids)
    for lim in t.limits:
        v = s.get(lim.field)
        if v is None:
            if lim.required:
                add("workflow.limit_required", f"{p}.{lim.field}", f"{lim.name} is required")
            continue
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            add("workflow.limit_invalid", f"{p}.{lim.field}", "must be a whole number of at least 1")
            continue
        issues += _ceiling_issues(v, f"{p}.{lim.field}", lim.ceiling, ceilings)
    return issues


def _route_issues(routes: Any, p: str, participants: list[str]) -> list[Issue]:
    """Handoff routes: who may hand control to whom. None or empty: every participant may hand off to every other one."""
    if routes is None:
        return []
    if not isinstance(routes, list):
        return [Issue("workflow.handoff_routes_invalid", f"{p}.handoffs", "must be a list of {from, to[], description?}")]
    issues: list[Issue] = []
    seen: set[str] = set()
    for i, r in enumerate(routes):
        q = f"{p}.handoffs[{i}]"
        to = r.get("to") if isinstance(r, dict) else None
        desc = r.get("description") if isinstance(r, dict) else None
        if (
            not isinstance(r, dict)
            or set(r) - {"from", "to", "description"}
            or not isinstance(to, list)
            or not to
            or (desc is not None and (not isinstance(desc, str) or len(desc) > MAX_ROUTE_DESCRIPTION_CHARS))
        ):
            issues.append(Issue("workflow.handoff_routes_invalid", q, "a route is {from, to[] (not empty), description?}"))
            continue
        src = str(r.get("from"))
        if src not in participants or any(str(x) not in participants for x in to):
            issues.append(Issue("workflow.handoff_routes_invalid", q, "routes connect participants only"))
        elif src in map(str, to) or len(set(map(str, to))) != len(to):
            issues.append(Issue("workflow.handoff_routes_invalid", q, "an agent hands off to other, distinct agents"))
        if src in seen:
            issues.append(Issue("workflow.handoff_routes_invalid", q, "one route per agent"))
        seen.add(src)
    return issues


def _reachable(entry: str, out: dict[str, list[dict[str, Any]]]) -> set[str]:
    seen, stack = set(), [entry]
    while stack:
        k = stack.pop()
        if k in seen:
            continue
        seen.add(k)
        stack += [e["to"] for e in out.get(k, [])]
    return seen


def loop_steps(definition: dict[str, Any]) -> set[str]:
    """Keys of the steps that can run more than once (they lie on a loop through a router's loop branch)."""
    by_key = {s["key"]: s for s in definition["steps"]}
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in definition["edges"]:
        out[e["from"]].append(e)
    return {k for k, reach in _reaching(by_key, out).items() if k in reach}


def _reaching(by_key, out) -> dict[str, set[str]]:
    """Every step from which a path (loop branches included) leads to each step; a step in a loop reaches itself."""
    preds: dict[str, set[str]] = {k: set() for k in by_key}
    for k, es in out.items():
        for e in es:
            preds[e["to"]].add(k)
    found: dict[str, set[str]] = {}
    for k in by_key:
        seen, stack = set(), list(preds[k])
        while stack:
            x = stack.pop()
            if x not in seen:
                seen.add(x)
                stack += preds[x]
        found[k] = seen
    return found


def _ancestors(by_key, out) -> dict[str, set[str]] | None:
    """Ancestor sets via topological order; None if cyclic."""
    indeg = {k: 0 for k in by_key}
    for k in by_key:
        for e in out.get(k, []):
            indeg[e["to"]] += 1
    order, queue = [], [k for k, n in indeg.items() if n == 0]
    while queue:
        k = queue.pop()
        order.append(k)
        for e in out.get(k, []):
            indeg[e["to"]] -= 1
            if indeg[e["to"]] == 0:
                queue.append(e["to"])
    if len(order) != len(by_key):
        return None
    anc: dict[str, set[str]] = {k: set() for k in by_key}
    for k in order:
        for e in out.get(k, []):
            anc[e["to"]] |= anc[k] | {k}
    return anc
