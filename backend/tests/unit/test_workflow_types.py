"""Workflow-type registry and the validator's orchestration and loop rules (pure)."""

import pytest

from nexus.domain.workflow_types import LOOP_CEILING, ORCHESTRATION_CEILING, WORKFLOW_TYPES, role_agent_ids, type_of
from nexus.domain.workflows import AgentRef, agent_ids_of, loop_steps, validate_definition

CEILINGS = {ORCHESTRATION_CEILING: 10, LOOP_CEILING: 5}


def agents():
    """Every agent the tests name, active and with a configuration that resolves."""
    return {a: AgentRef(True) for a in ("a1", "a2", "a3", "boss")}


def orch(kind, participants=("a1", "a2"), **settings):
    return {
        "entryStepKey": "team",
        "inputDefinitions": {"brief": {"type": "string"}},
        "steps": [
            {
                "key": "team",
                "type": kind,
                "participants": [{"agentId": a} for a in participants],
                "reads": ["brief"],
                "writes": ["answer"],
                **settings,
            },
            {"key": "end", "type": "terminal", "reads": ["answer"]},
        ],
        "edges": [{"from": "team", "to": "end"}],
    }


def codes(d, refs=None, ceilings=CEILINGS):
    return {i.code for i in validate_definition(d, agents=refs or agents(), tools={}, ceilings=ceilings)}


# -- registry -----------------------------------------------------------------------------------------------------------------


def test_the_registry_offers_five_types_and_describes_their_settings():
    by = {t.code: t.as_dict({ORCHESTRATION_CEILING: 7, LOOP_CEILING: 3}, True) for t in WORKFLOW_TYPES}
    assert set(by) == {"sequential", "concurrent", "group_chat", "handoff", "magentic"}
    assert by["sequential"]["loopIterations"]["max"] == 3 and by["sequential"]["participants"] is None
    assert by["group_chat"]["roles"][0]["field"] == "orchestratorAgentId"
    assert by["handoff"]["participants"] == {"min": 2}
    assert by["magentic"]["limits"][0]["max"] == 7 and by["magentic"]["builder"] == "MagenticBuilder"


def test_a_workflows_type_is_derived_from_its_definition():
    assert type_of(orch("handoff", startAgentId="a1", maxHandoffs=2)) == "handoff"
    assert type_of({"steps": [{"key": "a", "type": "agent", "agentId": "a1"}]}) == "sequential"
    assert type_of({"steps": [{"key": "a", "type": "agent", "parallelAgentIds": ["a1", "a2"]}]}) == "concurrent"


def test_every_agent_an_orchestration_names_is_part_of_the_run():
    d = orch("group_chat", orchestratorAgentId="boss", maxRounds=3)
    assert role_agent_ids(d["steps"][0]) == ["a1", "a2", "boss"]
    assert agent_ids_of(d) == ["a1", "a2", "boss"]  # the run snapshots and loads all of them


# -- orchestration rules ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind,settings",
    [
        ("group_chat", {"orchestratorAgentId": "boss", "maxRounds": 4}),
        ("handoff", {"startAgentId": "a1", "maxHandoffs": 3, "handoffs": [{"from": "a1", "to": ["a2"], "description": "x"}]}),
        ("magentic", {"managerAgentId": "boss", "maxRounds": 4, "maxStalls": 2}),
    ],
)
def test_valid_orchestrations_pass(kind, settings):
    assert codes(orch(kind, **settings)) == set()


def test_orchestration_settings_are_checked():
    assert "workflow.role_required" in codes(orch("group_chat", maxRounds=4))
    assert "workflow.limit_required" in codes(orch("group_chat", orchestratorAgentId="boss"))
    assert "workflow.limit_exceeds_ceiling" in codes(orch("group_chat", orchestratorAgentId="boss", maxRounds=11))
    assert "workflow.limit_ceiling_unset" in codes(orch("group_chat", orchestratorAgentId="boss", maxRounds=2), ceilings={})
    assert "workflow.role_conflict" in codes(orch("group_chat", orchestratorAgentId="a1", maxRounds=2))
    assert "workflow.participants_invalid" in codes(
        orch("group_chat", participants=("a1",), orchestratorAgentId="boss", maxRounds=2)
    )
    assert "workflow.participants_invalid" in codes(
        orch("group_chat", participants=("a1", "a1"), orchestratorAgentId="boss", maxRounds=2)
    )
    assert "workflow.agent_not_found" in codes(
        orch("group_chat", participants=("a1", "ghost"), orchestratorAgentId="boss", maxRounds=2)
    )
    assert "workflow.start_agent_invalid" in codes(orch("handoff", startAgentId="boss", maxHandoffs=2))
    assert "workflow.handoff_routes_invalid" in codes(
        orch("handoff", startAgentId="a1", maxHandoffs=2, handoffs=[{"from": "a1", "to": ["a1"]}])
    )
    assert "workflow.handoff_routes_invalid" in codes(
        orch("handoff", startAgentId="a1", maxHandoffs=2, handoffs=[{"from": "a1", "to": ["boss"]}])
    )
    # a setting of another type is refused rather than stored and ignored
    assert "workflow.field_unsupported" in codes(orch("group_chat", orchestratorAgentId="boss", maxRounds=2, maxHandoffs=3))
    assert "workflow.field_unsupported" in codes(
        {**orch("group_chat"), "steps": [{"key": "x", "type": "agent", "agentId": "a1", "maxRounds": 2}]}
    )


def test_an_orchestration_workflow_is_its_step_and_the_end():
    d = orch("group_chat", orchestratorAgentId="boss", maxRounds=2)
    d["steps"].insert(1, {"key": "extra", "type": "agent", "agentId": "a3", "reads": [], "writes": ["x"]})
    d["edges"] = [{"from": "team", "to": "extra"}, {"from": "extra", "to": "end"}]
    assert "workflow.orchestration_shape" in codes(d)


def test_an_unresolvable_agent_configuration_is_an_issue():
    refs = agents()
    refs["boss"] = AgentRef(True, False)
    assert "workflow.agent_config_invalid" in codes(orch("group_chat", orchestratorAgentId="boss", maxRounds=2), refs)


def test_graph_workflows_keep_their_earlier_rules():
    d = {
        "entryStepKey": "a",
        "inputDefinitions": {},
        "steps": [
            {"key": "a", "type": "agent", "agentId": "a1", "reads": [], "writes": ["x"]},
            {"key": "end", "type": "terminal", "reads": ["x"]},
        ],
        "edges": [{"from": "a", "to": "end"}],
    }
    assert codes(d) == set()


# -- loops --------------------------------------------------------------------------------------------------------------------


def loop(**edge):
    return {
        "entryStepKey": "write",
        "inputDefinitions": {},
        "steps": [
            {"key": "write", "type": "agent", "agentId": "a1", "reads": ["feedback"], "writes": ["draft"]},
            {"key": "review", "type": "agentic_router", "agentId": "a2", "reads": ["draft"], "writes": ["feedback"]},
            {"key": "end", "type": "terminal", "reads": ["draft"]},
        ],
        "edges": [
            {"from": "write", "to": "review"},
            {"from": "review", "to": "write", "when": "revise", **edge},
            {"from": "review", "to": "end", "when": "approve"},
        ],
    }


def test_a_loop_needs_a_router_branch_with_a_maximum_number_of_iterations():
    assert codes(loop(maxIterations=3)) == set()  # `feedback` is read before it is written: fine on a loop
    assert "workflow.cycle" in codes(loop())  # going back without a limit is an unbounded cycle
    assert "workflow.limit_exceeds_ceiling" in codes(loop(maxIterations=6))
    assert "workflow.limit_ceiling_unset" in codes(loop(maxIterations=2), ceilings={})
    assert "workflow.loop_limit_invalid" in codes(loop(maxIterations=0))
    assert loop_steps(loop(maxIterations=2)) == {"write", "review"}


def test_only_routers_loop_and_only_backwards():
    d = loop(maxIterations=2)
    d["edges"][0]["maxIterations"] = 2  # on an agent step
    assert "workflow.loop_edge_invalid" in codes(d)
    forward = loop(maxIterations=2)
    forward["edges"][2]["maxIterations"] = 2  # a limit on a branch that goes forward
    assert "workflow.loop_edge_not_back" in codes(forward)


def test_a_read_nobody_can_ever_write_is_still_refused():
    d = loop(maxIterations=2)
    d["steps"][0]["reads"] = ["never_written"]
    assert "workflow.read_unproduced" in codes(d)
