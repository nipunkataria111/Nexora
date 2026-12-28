"""Workflow types the engine implements (pure): what the screens are offered and what the validator enforces.

Two families:
* ``graph``: steps and edges compiled by nexus.maf.workflow on MAF's ``WorkflowBuilder``. Sequential and Concurrent differ only
  in whether a step runs several agents at once; both can route conditionally and loop a bounded number of times.
* ``orchestration``: a single step whose type names a Microsoft Agent Framework orchestration builder; the run IS that
  builder's workflow (nexus.maf.orchestrations).

A type says which agent ROLES it needs (a definition field holding one agent id), which model capabilities the agents in each
role must have (in the model catalogue's own vocabulary), and which per-workflow LIMITS it takes, each capped by a system
ceiling. Nothing here names an agent, a model, a provider or a tool.
"""

from dataclasses import dataclass, field
from typing import Any

GRAPH, ORCHESTRATION = "graph", "orchestration"
PARTICIPANTS, COORDINATOR = "participants", "coordinator"
# Graph features: what the visual builder may use for a graph type.
ROUTING, LOOPS, PARALLEL_AGENTS = "routing", "loops", "parallel_agents"
# Orchestration features.
RESPONSIBILITIES, START_AGENT, HANDOFF_ROUTES = "responsibilities", "start_agent", "handoff_routes"
# The system ceilings these types use (columns of system_limits).
ORCHESTRATION_CEILING, LOOP_CEILING = "max_orchestration_rounds", "max_loop_iterations"


@dataclass(frozen=True)
class AgentRole:
    """An agent with a job of its own in the orchestration (not one of its participants)."""

    field: str  # definition field holding the agent id
    name: str
    description: str


@dataclass(frozen=True)
class Limit:
    field: str  # definition field holding the value
    name: str
    description: str
    ceiling: str  # the system limit it may not exceed
    required: bool = True


@dataclass(frozen=True)
class WorkflowType:
    code: str
    name: str
    description: str
    family: str
    builder: str  # the Microsoft Agent Framework API that compiles it
    features: tuple[str, ...] = ()
    min_participants: int = 0
    roles: tuple[AgentRole, ...] = ()
    limits: tuple[Limit, ...] = field(default=())
    # Orchestration: where the run's result comes from. "participants": the last participant reply (a coordinator's closing
    # remark is journaled, not returned); "coordinator": the coordinating agent's own final answer.
    result_from: str = PARTICIPANTS

    def as_dict(self, ceilings: dict[str, Any], available: bool) -> dict[str, Any]:
        """The type as the screens get it: `ceilings` are the current system limits by name (None = not configured)."""
        return {
            "code": self.code,
            "name": self.name,
            "description": self.description,
            "family": self.family,
            "builder": self.builder,
            "available": available,
            "features": list(self.features),
            "participants": None if self.family == GRAPH else {"min": self.min_participants},
            "roles": [{"field": r.field, "name": r.name, "description": r.description} for r in self.roles],
            # a loop branch's maxIterations: 1 up to the system ceiling (None = not configured: loops cannot be published)
            "loopIterations": {"min": 1, "max": ceilings.get(LOOP_CEILING), "ceiling": LOOP_CEILING}
            if LOOPS in self.features
            else None,
            "limits": [
                {
                    "field": lim.field,
                    "name": lim.name,
                    "description": lim.description,
                    "required": lim.required,
                    "min": 1,
                    "max": ceilings.get(lim.ceiling),
                    "ceiling": lim.ceiling,
                }
                for lim in self.limits
            ],
        }


_ROUNDS = "Rounds"
WORKFLOW_TYPES: tuple[WorkflowType, ...] = (
    WorkflowType(
        code="sequential",
        name="Sequential Workflows",
        description="Steps run one after another, each using what earlier steps produced. Steps can branch on a condition "
        "and go back to an earlier step a limited number of times.",
        family=GRAPH,
        builder="WorkflowBuilder",
        features=(ROUTING, LOOPS),
    ),
    WorkflowType(
        code="concurrent",
        name="Concurrent (Fan-out / Fan-in) Workflows",
        description="A step can run several agents at the same time; their answers are gathered before the next step.",
        family=GRAPH,
        builder="WorkflowBuilder",
        features=(PARALLEL_AGENTS, ROUTING, LOOPS),
    ),
    WorkflowType(
        code="group_chat",
        name="Group Chat",
        description="Participants share one conversation. An orchestrator agent decides who speaks next and when the "
        "conversation is finished.",
        family=ORCHESTRATION,
        builder="GroupChatBuilder",
        features=(RESPONSIBILITIES,),
        min_participants=2,
        roles=(
            AgentRole(
                "orchestratorAgentId",
                "Orchestrator",
                "Chooses the next speaker and ends the conversation.",
            ),
        ),
        limits=(Limit("maxRounds", _ROUNDS, "Most speaker turns before the run fails.", ORCHESTRATION_CEILING),),
    ),
    WorkflowType(
        code="handoff",
        name="Handoff",
        description="One agent works at a time and hands control to another when the task needs it. The run finishes when "
        "an agent gives its answer without handing off.",
        family=ORCHESTRATION,
        builder="HandoffBuilder",
        features=(RESPONSIBILITIES, START_AGENT, HANDOFF_ROUTES),
        min_participants=2,
        limits=(Limit("maxHandoffs", "Handoffs", "Most handoffs before the run fails.", ORCHESTRATION_CEILING),),
    ),
    WorkflowType(
        code="magentic",
        name="Magentic",
        description="A manager agent plans the task, assigns each part to a participant, tracks progress and writes the "
        "final answer.",
        family=ORCHESTRATION,
        builder="MagenticBuilder",
        features=(RESPONSIBILITIES,),
        min_participants=1,
        roles=(
            AgentRole(
                "managerAgentId",
                "Manager",
                "Plans, tracks progress and writes the final answer.",
            ),
        ),
        limits=(
            Limit("maxRounds", _ROUNDS, "Most coordination rounds before the run fails.", ORCHESTRATION_CEILING),
            Limit("maxStalls", "Stalls", "Rounds without progress before the manager re-plans.", ORCHESTRATION_CEILING),
            Limit(
                "maxResets",
                "Re-plans",
                "Most re-plans before the run fails (leave empty for no limit).",
                ORCHESTRATION_CEILING,
                required=False,
            ),
        ),
        result_from=COORDINATOR,  # MAF has the manager write the final answer from the whole conversation
    ),
)

TYPES_BY_CODE = {t.code: t for t in WORKFLOW_TYPES}
ORCHESTRATION_TYPES = {t.code: t for t in WORKFLOW_TYPES if t.family == ORCHESTRATION}
GRAPH_TYPE_CODES = tuple(t.code for t in WORKFLOW_TYPES if t.family == GRAPH)


def type_of(definition: dict[str, Any]) -> str:
    """The workflow type a definition belongs to (derived: the definition is the single source)."""
    steps = definition.get("steps") or []
    for s in steps:
        if isinstance(s, dict) and s.get("type") in ORCHESTRATION_TYPES:
            return s["type"]
    parallel = next(t for t in WORKFLOW_TYPES if PARALLEL_AGENTS in t.features)
    plain = next(t for t in WORKFLOW_TYPES if t.family == GRAPH and PARALLEL_AGENTS not in t.features)
    return parallel.code if any(isinstance(s, dict) and s.get("parallelAgentIds") for s in steps) else plain.code


def role_agent_ids(step: dict[str, Any]) -> list[str]:
    """Agent ids an orchestration step names: its participants, then its role agents, in first-use order."""
    t = ORCHESTRATION_TYPES.get(step.get("type", ""))
    if t is None:
        return []
    ids: list[str] = []
    for p in step.get("participants") or []:
        a = p.get("agentId") if isinstance(p, dict) else None
        if a and str(a) not in ids:
            ids.append(str(a))
    for r in t.roles:
        a = step.get(r.field)
        if a and str(a) not in ids:
            ids.append(str(a))
    return ids
