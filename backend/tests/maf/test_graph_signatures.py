"""Backward compatibility: definitions without loop branches compile to EXACTLY the graph they compiled to before loops and
orchestrations existed. MAF refuses to restore a checkpoint whose graph signature changed, so a different hash here would
strand every paused run. The hashes were computed with the compiler as it was before this change (and match the stored
checkpoints of the runs that were paused at the time)."""

from typing import Any

import pytest
from agent_framework import Agent

from nexus.maf.workflow import compile_workflow
from tests.fakes.chat_client import FakeChatClient, Turn


class Rt:
    def agent(self, agent_id, step_key):
        return Agent(client=FakeChatClient([Turn(text="x")]), instructions="x", name=agent_id)

    def agent_name(self, agent_id):
        return agent_id

    def halted(self):
        return None

    async def step_event(self, *a, **k):
        pass

    async def run_tool(self, *a, **k):
        raise AssertionError("not run")


def _agent(key, agent, reads, writes):
    return {"key": key, "type": "agent", "reads": reads, "writes": writes, "agentId": agent}


# The shape of the two-agent workflows ("Feature to Stories - Duo" and its copies).
DUO: dict[str, Any] = {
    "entryStepKey": "analyst",
    "inputDefinitions": {},
    "steps": [
        _agent("analyst", "agent-1", [], ["step_analyst_result"]),
        _agent("writer", "agent-2", ["step_analyst_result"], ["step_writer_result"]),
        {"key": "end", "type": "terminal", "reads": ["step_writer_result"], "writes": []},
    ],
    "edges": [{"from": "analyst", "to": "writer"}, {"from": "writer", "to": "end"}],
}
# The shape of the five-agent workflows ("Product Strategist - Mini" and its copies).
MINI: dict[str, Any] = {
    "entryStepKey": "researcher",
    "inputDefinitions": {},
    "steps": [
        _agent("researcher", "agent-1", [], ["a"]),
        _agent("analyst", "agent-2", ["a"], ["b"]),
        _agent("writer", "agent-3", ["a", "b"], ["c"]),
        _agent("reviewer", "agent-4", ["a", "b", "c"], ["d"]),
        _agent("output", "agent-3", ["a", "b", "c", "d"], ["e"]),
        {"key": "end", "type": "terminal", "reads": ["e"], "writes": []},
    ],
    "edges": [
        {"from": "researcher", "to": "analyst"},
        {"from": "analyst", "to": "writer"},
        {"from": "writer", "to": "reviewer"},
        {"from": "reviewer", "to": "output"},
        {"from": "output", "to": "end"},
    ],
}
# Every step type that existed before: parallel agents (Concurrent), a tool step, a question, both routers.
EVERY_STEP_TYPE: dict[str, Any] = {
    "entryStepKey": "ask",
    "inputDefinitions": {"topic": {"type": "string"}},
    "steps": [
        {"key": "ask", "type": "human_input", "question": "Go?", "options": ["yes", "no"], "reads": [], "writes": ["go"]},
        {"key": "gate", "type": "router", "reads": ["go"], "writes": []},
        {
            "key": "fan",
            "type": "agent",
            "agentId": "a1",
            "parallelAgentIds": ["a1", "a2"],
            "reads": ["topic"],
            "writes": ["drafts"],
        },
        {"key": "fetch", "type": "tool", "toolId": "t1", "reads": ["drafts"], "writes": ["facts"]},
        {"key": "judge", "type": "agentic_router", "agentId": "a3", "reads": ["facts"], "writes": ["verdict"]},
        {"key": "end", "type": "terminal", "reads": ["drafts"], "writes": []},
        {"key": "stop", "type": "terminal", "reads": ["go"], "writes": []},
    ],
    "edges": [
        {"from": "ask", "to": "gate"},
        {"from": "gate", "to": "fan", "when": "yes"},
        {"from": "gate", "to": "stop", "default": True},
        {"from": "fan", "to": "fetch"},
        {"from": "fetch", "to": "judge"},
        {"from": "judge", "to": "end", "when": "ok"},
        {"from": "judge", "to": "stop", "default": True},
    ],
}


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        (DUO, "966ffde5dd8ac789c0c49d2119583ddd4a248a8e1324ac218ba54e244ab37d74"),
        (MINI, "5727308a8abf062920f6bd958641df38cb085f3ffbd9fb3e9c5048bc48e807eb"),
        (EVERY_STEP_TYPE, "d75a690c1dfa503090d4e76d80ee13c7fb6e444dfc6aa8e751ea856329332ec1"),
    ],
    ids=["duo", "mini", "every-step-type"],
)
def test_existing_definitions_compile_to_the_same_graph(definition, expected):
    wf = compile_workflow(definition, name="wf:v1", runtime=Rt())
    assert wf.graph_signature_hash == expected


def test_definitions_without_loops_keep_mafs_default_superstep_ceiling():
    wf = compile_workflow(MINI, name="wf:v1", runtime=Rt())
    assert wf.max_iterations == 100  # MAF's default: nothing about a loop-free workflow changed
