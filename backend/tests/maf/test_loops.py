"""Bounded loops on the graph compiler: router branches with maxIterations, counted in workflow state. Fake model, no DB."""

import pytest
from agent_framework import Agent, InMemoryCheckpointStorage, WorkflowConvergenceException

from nexus.domain.runs import LOOP_LIMIT_EXCEEDED
from nexus.maf.tools import ToolOutcome, qualify_call_id
from nexus.maf.workflow import (
    PASS_PREFIX,
    RunInput,
    RunTerminatedError,
    compile_workflow,
    guard_loops,
    passes_from_state,
)
from tests.fakes.chat_client import FakeChatClient, Turn


class Rt:
    def __init__(self, scripts, tool=None):
        self.clients = {k: FakeChatClient(v) for k, v in scripts.items()}
        self.tool_calls: list[tuple] = []
        self.passes: dict[str, int] = {}
        self.events: list[tuple] = []
        self._tool = tool or (lambda args: ToolOutcome("TOOL-RESULT", True))

    def agent(self, agent_id, step_key):
        return Agent(client=self.clients[agent_id], instructions=f"you are {agent_id}", name=agent_id)

    def agent_name(self, agent_id):
        return agent_id

    def halted(self):
        return None

    def begin_pass(self, step_key, number):
        self.passes[step_key] = number

    async def step_event(self, kind, step_key, data=None):
        self.events.append((kind, step_key, data or {}))

    async def run_tool(self, tool_id, step_key, arguments, *, pass_number=1):
        self.tool_calls.append((tool_id, step_key, pass_number, arguments))
        return self._tool(arguments)


def review_loop(max_iterations=2, default_back=False):
    """writer -> reviewer (agentic router) -> back to writer on 'revise' (at most max_iterations times) or on to the end."""
    back = {"from": "review", "to": "write", "maxIterations": max_iterations}
    back |= {"default": True} if default_back else {"when": "revise"}
    return {
        "entryStepKey": "write",
        "inputDefinitions": {},
        "steps": [
            {"key": "write", "type": "agent", "agentId": "writer", "reads": ["feedback"], "writes": ["draft"]},
            {"key": "review", "type": "agentic_router", "agentId": "reviewer", "reads": ["draft"], "writes": ["feedback"]},
            {"key": "end", "type": "terminal", "reads": ["draft"]},
        ],
        "edges": [{"from": "write", "to": "review"}, back, {"from": "review", "to": "end", "when": "approve"}],
    }


async def test_a_loop_repeats_until_its_exit_condition_and_reports_each_pass():
    rt = Rt(
        {
            "writer": [Turn(text="D1"), Turn(text="D2"), Turn(text="D3")],
            "reviewer": [Turn(text="revise")] * 2 + [Turn(text="approve")],
        }
    )
    wf = compile_workflow(review_loop(max_iterations=2), name="loop:v1", runtime=rt)
    res = await guard_loops(wf.run(RunInput("write it", {})))
    assert res.get_outputs() == [{"draft": "D3"}]
    started = [(k, d.get("iteration")) for kind, k, d in rt.events if kind == "started" and k == "write"]
    assert started == [("write", "1"), ("write", "2"), ("write", "3")]  # every pass of a step on a loop is numbered
    loops = [d["loop"] for kind, k, d in rt.events if kind == "completed" and k == "review" and "loop" in d]
    assert len(loops) == 2 and '"iteration": 2' in loops[1] and '"maxIterations": 2' in loops[1]
    assert rt.passes == {"write": 3, "review": 3}
    # the first pass is told the loop's feedback does not exist yet
    assert "NOT AVAILABLE" in rt.clients["writer"].seen_messages[0][1].text


async def test_exhausting_a_loop_fails_the_run_with_loop_limit_exceeded():
    rt = Rt({"writer": [Turn(text="D")], "reviewer": [Turn(text="revise")]})  # never approves
    wf = compile_workflow(review_loop(max_iterations=2), name="loop:v1", runtime=rt)
    with pytest.raises(RunTerminatedError) as e:
        await guard_loops(wf.run(RunInput("write it", {})))
    assert e.value.failure_code == LOOP_LIMIT_EXCEEDED
    assert e.value.detail == {"step": "review", "branch": "revise", "iteration": 2, "maxIterations": 2}
    assert rt.clients["writer"].calls == 3  # the first pass plus the two allowed repeats, never a fourth
    assert not any(kind == "completed" and k == "end" for kind, k, _ in rt.events)  # never reported as finished


async def test_a_default_branch_can_be_the_loop_back():
    rt = Rt({"writer": [Turn(text="D")], "reviewer": [Turn(text="something else")]})
    wf = compile_workflow(review_loop(max_iterations=1, default_back=True), name="loop:v1", runtime=rt)
    with pytest.raises(RunTerminatedError) as e:
        await guard_loops(wf.run(RunInput("write it", {})))
    assert e.value.failure_code == LOOP_LIMIT_EXCEEDED and e.value.detail["branch"] == "__default__"


async def test_mafs_superstep_ceiling_maps_to_the_same_failure():
    async def converge():
        raise WorkflowConvergenceException("Runner did not converge after 12 iterations.")

    with pytest.raises(RunTerminatedError) as e:
        await guard_loops(converge())
    assert e.value.failure_code == LOOP_LIMIT_EXCEEDED


def test_a_loop_gets_a_superstep_ceiling_that_covers_every_allowed_pass_and_is_never_below_mafs_default():
    default = compile_workflow(review_loop(max_iterations=1), name="loop:v1", runtime=Rt({"writer": [], "reviewer": []}))
    large = compile_workflow(review_loop(max_iterations=40), name="loop:v1", runtime=Rt({"writer": [], "reviewer": []}))
    assert default.max_iterations == 100  # MAF's default is the floor
    assert large.max_iterations > 41 * 6  # sized from the loop limits, so the routers' own counters always stop it first


NESTED = {
    "entryStepKey": "draft",
    "inputDefinitions": {},
    "steps": [
        {"key": "draft", "type": "agent", "agentId": "writer", "reads": [], "writes": ["text"]},
        {"key": "check", "type": "agentic_router", "agentId": "checker", "reads": ["text"], "writes": ["c"]},
        {"key": "review", "type": "agentic_router", "agentId": "reviewer", "reads": ["text"], "writes": ["r"]},
        {"key": "end", "type": "terminal", "reads": ["text"]},
    ],
    "edges": [
        {"from": "draft", "to": "check"},
        {"from": "check", "to": "draft", "when": "fix", "maxIterations": 1},  # inner loop
        {"from": "check", "to": "review", "when": "ok"},
        {"from": "review", "to": "draft", "when": "redo", "maxIterations": 2},  # outer loop
        {"from": "review", "to": "end", "when": "done"},
    ],
}


async def test_an_inner_loop_counts_afresh_each_time_it_is_entered_again():
    # inner loop used once in each of the three outer passes: allowed, because leaving it resets its count
    checker = [Turn(text="fix"), Turn(text="ok")] * 3
    rt = Rt(
        {"writer": [Turn(text="T")], "checker": checker, "reviewer": [Turn(text="redo"), Turn(text="redo"), Turn(text="done")]}
    )
    wf = compile_workflow(NESTED, name="nested:v1", runtime=rt)
    res = await guard_loops(wf.run(RunInput("go", {})))
    assert res.get_outputs() == [{"text": "T"}]
    assert rt.clients["writer"].calls == 6


TOOL_LOOP = {
    "entryStepKey": "fetch",
    "inputDefinitions": {"q": {"type": "string"}},
    "steps": [
        {"key": "fetch", "type": "tool", "toolId": "t1", "reads": ["q"], "writes": ["data"]},
        {"key": "judge", "type": "agentic_router", "agentId": "judge", "reads": ["data"], "writes": ["v"]},
        {"key": "end", "type": "terminal", "reads": ["data"]},
    ],
    "edges": [
        {"from": "fetch", "to": "judge"},
        {"from": "judge", "to": "fetch", "when": "again", "maxIterations": 2},
        {"from": "judge", "to": "end", "when": "enough"},
    ],
}


async def test_a_tool_step_on_a_loop_gets_a_new_call_id_each_pass_and_keeps_the_first():
    rt = Rt({"judge": [Turn(text="again"), Turn(text="again"), Turn(text="enough")]})
    wf = compile_workflow(TOOL_LOOP, name="tl:v1", runtime=rt)
    await guard_loops(wf.run(RunInput("go", {"q": "x"})))
    assert [(s, n) for _, s, n, _ in rt.tool_calls] == [("fetch", 1), ("fetch", 2), ("fetch", 3)]


async def test_a_loop_paused_for_a_person_resumes_with_its_pass_numbers(tmp_path):
    """The pass counters live in workflow state, so a checkpoint carries them (the worker reads them back on resume)."""
    storage = InMemoryCheckpointStorage()
    d = {
        "entryStepKey": "write",
        "inputDefinitions": {},
        "steps": [
            {"key": "write", "type": "agent", "agentId": "writer", "reads": [], "writes": ["draft"]},
            {"key": "ask", "type": "human_input", "question": "Again?", "options": ["again", "stop"], "writes": ["answer"]},
            {"key": "route", "type": "router", "reads": ["answer"]},
            {"key": "end", "type": "terminal", "reads": ["draft"]},
        ],
        "edges": [
            {"from": "write", "to": "ask"},
            {"from": "ask", "to": "route"},
            {"from": "route", "to": "write", "when": "again", "maxIterations": 3},
            {"from": "route", "to": "end", "when": "stop"},
        ],
    }
    rt = Rt({"writer": [Turn(text="D")]})
    wf = compile_workflow(d, name="p:v1", runtime=rt, checkpoint_storage=storage)
    first = await wf.run(RunInput("go", {}))
    [req] = first.get_request_info_events()
    second = await compile_workflow(d, name="p:v1", runtime=rt, checkpoint_storage=storage).run(
        responses={req.request_id: "again"}, checkpoint_id=(await storage.get_latest(workflow_name="p:v1")).checkpoint_id
    )
    [req2] = second.get_request_info_events()
    latest = await storage.get_latest(workflow_name="p:v1")
    assert passes_from_state(latest.state) == {"write": 2}
    assert any(PASS_PREFIX in str(k) for k in str(latest.state).split("'"))


def test_agent_tool_call_ids_carry_the_pass_from_the_second_pass_only():
    assert qualify_call_id("agent-1", "write", "call_0") == "agent-1:write:call_0"  # unchanged for every first pass
    assert qualify_call_id("agent-1", "write", "call_0", 1) == "agent-1:write:call_0"
    assert qualify_call_id("agent-1", "write", "call_0", 2) == "agent-1:write#2:call_0"
    assert qualify_call_id(None, "write", "call_0", 2) == "call_0"  # workflow tool steps keep their own ids
