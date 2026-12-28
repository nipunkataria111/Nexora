"""Component-level prompt metrics: exact sizes, repeated context, missing/unsupported data, and failures that stay harmless.

Agent tests run REAL MAF agents (skills provider, tool loop, chat middleware) against the fake provider; no DB, no network."""

import json
import uuid
from typing import Any

import pytest
from agent_framework import Agent, Content, FunctionTool, Message

from nexus.domain.untrusted import wrap
from nexus.domain.usage import CallUsage
from nexus.maf import observability as obsmod
from nexus.maf.observability import AgentSlot, AgentTracingMiddleware, UsageChatMiddleware
from nexus.maf.prompt_metrics import COMPONENTS, ComponentTotals, estimated_tokens, measure_prompt
from nexus.maf.skills import SkillRecord, build_skills_provider
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.maf.test_usage_middleware import PRICING, echo_tool, observer, records  # noqa: F401 - fixture

INSTRUCTIONS = "You are a careful reviewer. SECRET-INSTRUCTION"


class LogRecorder:
    """Replaces the module logger: `capture_logs` misses a logger another test already cached."""

    def __init__(self) -> None:
        self.entries: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **kw: Any) -> None:
        self.entries.append((event, kw))

    warning = error = info


@pytest.fixture
def logs(monkeypatch) -> list[tuple[str, dict[str, Any]]]:
    recorder = LogRecorder()
    monkeypatch.setattr(obsmod, "log", recorder)
    return recorder.entries


def chars(m: dict[str, Any], name: str) -> int:
    return m["components"][name]["chars"]


def agent(o, client, *, tools=(), skills=()):
    slot = AgentSlot()
    ids = {"agent_id": uuid.uuid4(), "agent_name": "A", "model": "m1", "step_key": "go"}
    mw = [
        AgentTracingMiddleware(o, slot, provider="p", **ids),
        UsageChatMiddleware(o, slot, llm_configuration_id="cfg", pricing=PRICING, instructions=INSTRUCTIONS, **ids),
    ]

    async def load(_):
        return list(skills)

    providers = [build_skills_provider(load)] if skills else None
    return Agent(client=client, instructions=INSTRUCTIONS, tools=list(tools), context_providers=providers, middleware=mw)


def generations(o) -> list[dict[str, Any]]:
    return [g.meta()["prompt_components"] for g in o.root.children[0].children if g.kind == "generation"]


# -- accuracy -------------------------------------------------------------------------------------------------------------------
def test_every_component_is_sized_exactly_and_they_add_up_to_the_total():
    tool = echo_tool()
    plan, notes = wrap("plan", "p" * 50), wrap("review.notes", "n\n" * 10)
    messages = [
        Message("user", ["do the thing"]),
        Message("user", [plan]),
        Message("user", [notes]),
        Message(
            "assistant",
            [
                Content.from_text_reasoning(text="think"),
                Content.from_text("ok"),
                Content.from_function_call(call_id="1", name="echo", arguments='{"a":1}'),
                Content.from_function_call(call_id="2", name="load_skill", arguments='{"skill_name":"s"}'),
            ],
        ),
        Message(
            "tool",
            [Content.from_function_result("1", result="R" * 40), Content.from_function_result("2", result="S" * 30)],
        ),
    ]
    catalog = "\n<available_skills>\n</available_skills>"
    options = {"instructions": INSTRUCTIONS + catalog, "tools": [tool]}
    m = measure_prompt(messages, options, agent_instructions=INSTRUCTIONS)
    d = m.as_dict(CallUsage(), None)

    assert chars(d, "agent_instructions") == len(INSTRUCTIONS)
    assert chars(d, "skill_catalog") == len(catalog)
    assert chars(d, "skill_content") == 30
    assert chars(d, "tool_definitions") == len(json.dumps(tool.to_json_schema_spec(), ensure_ascii=False))
    assert chars(d, "request_input") == len("do the thing")
    assert d["workflow_inputs"]["plan"]["chars"] == len(plan)
    assert d["workflow_inputs"]["review.notes"]["chars"] == len(notes)
    assert chars(d, "workflow_inputs") == len(plan) + len(notes)
    assert chars(d, "tool_results") == 40 and d["tool_results_by_tool"]["echo"]["chars"] == 40
    history = len("think") + len("ok") + len('echo{"a":1}') + len('load_skill{"skill_name":"s"}')
    assert chars(d, "conversation_history") == history
    assert chars(d, "other_instructions") == 0
    assert d["total"]["chars"] == sum(chars(d, n) for n in COMPONENTS)
    assert d["total"]["estimated_tokens"] == estimated_tokens(d["total"]["chars"])
    assert d["unmeasured_items"] == 0 and d["server_side_history"] is False


@pytest.mark.parametrize("size,tokens", [(0, 0), (1, 1), (4, 1), (5, 2)])
def test_the_estimate_rounds_up(size, tokens):
    assert estimated_tokens(size) == tokens


def test_a_run_instruction_that_imitates_the_wrapper_is_not_a_workflow_input():
    m = measure_prompt([Message("user", [wrap("fake", "x")])], {}, agent_instructions=None)
    assert m.workflow_inputs == {} and m.chars["request_input"] > 0


async def test_real_agent_with_skills_and_tools_records_each_call(records):  # noqa: F811
    o = observer()
    skill = SkillRecord(uuid.uuid4(), "Law", "statutes", "SKILL-BODY " * 20)
    client = FakeChatClient(
        [
            Turn(tool_calls=[("load_skill", {"skill_name": "law"})], input_tokens=100, output_tokens=10),
            Turn(tool_calls=[("echo", {})], input_tokens=200, output_tokens=10),
            Turn(text="done", input_tokens=300, output_tokens=10),
        ]
    )

    def echo_fn(**_: Any) -> str:
        return "echoed"

    tool = FunctionTool(name="echo", description="e", func=echo_fn, input_model={"type": "object", "properties": {}})
    a = agent(o, client, tools=[tool], skills=[skill])
    await a.run([Message("user", ["start"]), Message("user", [wrap("draft", "D" * 100)])])

    first, second, third = generations(o)
    assert chars(first, "agent_instructions") == len(INSTRUCTIONS) and chars(first, "skill_catalog") > 0
    assert chars(first, "skill_content") == 0 and chars(second, "skill_content") >= len(skill.body)
    assert chars(second, "tool_results") == 0 and chars(third, "tool_results") == len("echoed")
    assert first["workflow_inputs"]["draft"]["chars"] == len(wrap("draft", "D" * 100))
    assert first["tool_definitions_count"] == 2  # echo + load_skill
    assert first["provider_usage"]["input_tokens"] == 100 and third["provider_usage"]["input_tokens"] == 300
    # the metrics change nothing about what the provider received
    assert client.calls == 3 and len(client.seen_messages[0]) == 2


# -- repeated context -----------------------------------------------------------------------------------------------------------
async def test_repeated_context_is_the_previous_request_resent(records):  # noqa: F811
    o = observer()
    client = FakeChatClient([Turn(tool_calls=[("echo", {})]), Turn(tool_calls=[("echo", {})]), Turn(text="done")])
    await agent(o, client, tools=[echo_tool()]).run("go")

    first, second, third = generations(o)
    assert first["repeated_from_previous_call"] is None
    assert second["repeated_from_previous_call"]["chars"] == first["total"]["chars"]
    assert third["repeated_from_previous_call"]["chars"] == second["total"]["chars"]
    assert third["repeated_from_previous_call"]["share_of_prompt"] == round(second["total"]["chars"] / third["total"]["chars"], 4)
    total = o.root.children[0].meta()["prompt_components_total"]
    assert total["measured_calls"] == 3 and total["compared_calls"] == 2
    assert total["repeated_from_previous_call"]["chars"] == first["total"]["chars"] + second["total"]["chars"]
    assert total["total"]["chars"] == sum(c["total"]["chars"] for c in (first, second, third))
    assert o.components.as_dict() == total


def test_repeated_items_are_counted_only_as_often_as_they_were_sent_before_and_changes_are_not_repeats():
    one = measure_prompt([Message("user", ["same"]), Message("user", ["old-1"])], {}, agent_instructions=None)
    two = measure_prompt([Message("user", ["same"]), Message("user", ["same"])], {}, agent_instructions=None)
    assert two.repeated_from(one)["chars"] == 4


# -- missing and unsupported ----------------------------------------------------------------------------------------------------
async def test_missing_usage_and_reasoning_stay_none_while_sizes_are_still_measured(records):  # noqa: F811
    o = observer()
    await agent(o, FakeChatClient([Turn(text="x", input_tokens=None, output_tokens=None)])).run("go")
    (m,) = generations(o)
    u = m["provider_usage"]
    assert u["input_tokens"] is None and u["reasoning_tokens"] is None and u["reasoning_tokens_status"] == "not_reported"
    assert m["total"]["chars"] > 0
    assert o.components.as_dict()["provider_reasoning_tokens"] is None


def test_reported_reasoning_tokens_are_kept_apart_from_estimates():
    m = measure_prompt([Message("user", ["q"])], {}, agent_instructions=None)
    usage = CallUsage(100, 50, reasoning_tokens=0)
    d = m.as_dict(usage, None)
    assert d["provider_usage"]["reasoning_tokens"] == 0 and d["provider_usage"]["reasoning_tokens_status"] == "reported"
    totals = ComponentTotals()
    totals.add(m, None, usage)
    assert totals.as_dict()["provider_reasoning_tokens"] == 0
    assert totals.as_dict()["repeated_from_previous_call"] is None


def test_unsupported_content_instructions_and_tools_are_reported_not_guessed():
    class Opaque:
        def to_json_schema_spec(self):
            raise RuntimeError("no schema")

    messages = [
        Message("user", [Content.from_uri("https://example.test/a.png", media_type="image/png")]),
        Message("assistant", [Content.from_text_reasoning(protected_data="blob")]),
    ]
    m = measure_prompt(
        messages, {"instructions": ["structured"], "tools": [Opaque()], "conversation_id": "c"}, agent_instructions="x"
    )
    d = m.as_dict(CallUsage(), None)
    assert d["unmeasured_items"] == 4 and d["server_side_history"] is True
    assert d["components"]["agent_instructions"] is None and d["components"]["skill_catalog"] is None
    totals = ComponentTotals()
    totals.add(m, None, CallUsage())
    assert totals.as_dict()["incomplete_components"] == ["agent_instructions", "preloaded_skill_content", "skill_catalog"]


def test_unrecognised_instruction_layout_marks_the_skill_catalog_unsupported():
    d = measure_prompt([], {"instructions": "abc"}, agent_instructions=None).as_dict(CallUsage(), None)
    assert chars(d, "agent_instructions") == 3 and d["components"]["skill_catalog"] is None


# -- failure and privacy --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("broken", ["measure_prompt", "ComponentTotals.add"])
async def test_a_metrics_failure_never_interrupts_the_model_call(monkeypatch, records, logs, broken):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("SECRET-IN-ERROR")

    monkeypatch.setattr(f"nexus.maf.observability.{broken}", boom)
    o = observer()
    client = FakeChatClient([Turn(text="fine")])
    assert (await agent(o, client).run("go")).text == "fine"
    assert client.calls == 1 and len(records) == 1 and records[0].usage.total_tokens == 15
    (m,) = generations(o)
    assert m == {"status": "measurement_failed"}
    assert logs and "SECRET-IN-ERROR" not in str(logs)


async def test_a_one_shot_message_iterator_is_never_consumed():
    messages = iter([Message("user", ["x"])])
    with pytest.raises(TypeError):
        measure_prompt(messages, {}, agent_instructions=None)
    assert len(list(messages)) == 1


async def test_neither_logs_nor_trace_metadata_contain_prompt_content(records, logs):  # noqa: F811
    o = observer()
    client = FakeChatClient([Turn(tool_calls=[("echo", {})]), Turn(text="SECRET-ANSWER")])
    await agent(o, client, tools=[echo_tool()]).run(
        [Message("user", ["SECRET-REQUEST"]), Message("user", [wrap("draft", "SECRET-UPSTREAM")])]
    )
    emitted = [e for e, _ in logs if e == "llm_prompt_components"]
    assert len(emitted) == 2
    exported = str(logs) + str([g.updates for g in o.root.children[0].children]) + str(o.root.children[0].updates)
    for secret in ("SECRET-INSTRUCTION", "SECRET-REQUEST", "SECRET-UPSTREAM", "SECRET-ANSWER", "echoed"):
        assert secret not in exported
