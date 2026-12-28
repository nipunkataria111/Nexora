"""Skill preload: what a REAL MAF agent sends the provider for preloaded, on-demand and ineligible skills. No DB, no network."""

import uuid

import pytest
from agent_framework import Agent, InlineSkill, SkillFrontmatter

from nexus.domain.usage import CallUsage
from nexus.maf.middleware import RunFailureState
from nexus.maf.prompt_metrics import COMPONENTS, ComponentTotals, count_load_skill_calls, measure_prompt
from nexus.maf.skills import PRELOAD_CLOSE, PRELOAD_OPEN, SkillRecord, build_skills_provider
from nexus.maf.tools import AuthorizingFunctionMiddleware
from tests.fakes.chat_client import FakeChatClient, Turn

BASE = "BASE-INSTRUCTIONS"


def skill(name: str, body: str, **kw) -> SkillRecord:
    return SkillRecord(uuid.uuid4(), name, f"desc {name}", body, **kw)


async def run(records, *turns, **agent_kw):
    async def load(_):
        return list(records)

    client = FakeChatClient(list(turns) or [Turn(text="ok")])
    agent = Agent(client=client, instructions=BASE, context_providers=[build_skills_provider(load)], **agent_kw)
    response = await agent.run("go")
    return client, response


def instructions(client, call: int = 0) -> str:
    return client.seen_options[call]["instructions"]


def tool_names(client, call: int = 0) -> list[str]:
    return [t.name for t in client.seen_options[call].get("tools") or []]


def results(client) -> str:
    return "\n".join(str(c.result) for m in client.seen_messages[-1] for c in m.contents if c.type == "function_result")


def sent(client) -> str:
    """Everything the model could read: instructions, messages and tool definitions of every call."""
    parts = []
    for options, messages in zip(client.seen_options, client.seen_messages, strict=True):
        parts.append(str(options.get("instructions", "")))
        parts += [str(t.to_json_schema_spec()) for t in options.get("tools") or []]
        parts += [str(c.text or c.result or "") for m in messages for c in m.contents]
    return "\n".join(parts)


async def full_content(name: str, body: str) -> str:
    frontmatter = SkillFrontmatter(name=name, description=f"desc {name}")
    return await InlineSkill(frontmatter=frontmatter, instructions=body).get_content()


async def test_a_single_preloaded_skill_is_complete_in_the_first_call_with_no_loader():
    body = "# Steps\n1. Cite {sources} & <quote> them.\n2. MUST answer in JSON."
    client, _ = await run([skill("law", body, preload=True)])
    text = instructions(client)
    assert text.startswith(BASE) and PRELOAD_OPEN in text and "# Preloaded skills" in text
    assert await full_content("law", body) in text  # exactly what `load_skill` would have returned
    assert text.count(body) == 1 and sent(client).count(body) == 1  # no copy in a catalogue or tool description
    assert tool_names(client) == [] and "<available_skills>" not in text
    assert client.calls == 1


async def test_multiple_preloaded_skills_keep_their_attachment_order():
    client, _ = await run([skill("b second", "BODY-B", preload=True), skill("a first", "BODY-A", preload=True)])
    text = instructions(client)
    assert 0 < text.index("BODY-B") < text.index("BODY-A") < text.index(PRELOAD_CLOSE)
    assert text.count(PRELOAD_OPEN) == 1 and tool_names(client) == []


async def test_mixed_skills_preload_one_and_load_the_other_on_demand():
    records = [skill("hot", "HOT-BODY", preload=True), skill("cold", "COLD-BODY")]
    client, _ = await run(records, Turn(tool_calls=[("load_skill", {"skill_name": "cold"})]), Turn(text="done"))
    first = instructions(client)
    catalogue = first[first.index("<available_skills>") : first.index("</available_skills>")]
    assert "HOT-BODY" in first and "COLD-BODY" not in first
    assert "<name>cold</name>" in catalogue and "hot" not in catalogue
    assert tool_names(client) == ["load_skill"]
    assert "COLD-BODY" in results(client)
    assert instructions(client, 1) == first and instructions(client, 1).count("HOT-BODY") == 1


async def test_load_skill_cannot_deliver_a_preloaded_skill_a_second_time():
    records = [skill("hot", "HOT-BODY", preload=True), skill("cold", "COLD-BODY")]
    client, _ = await run(records, Turn(tool_calls=[("load_skill", {"skill_name": "hot"})]), Turn(text="done"))
    assert "not found" in results(client) and "HOT-BODY" not in results(client)


@pytest.mark.parametrize("flag", [{"preload": False}, {}], ids=["disabled", "unset"])
async def test_preload_disabled_or_unset_is_the_previous_behaviour(flag):
    client, _ = await run(
        [skill("law", "LAW-BODY", **flag)], Turn(tool_calls=[("load_skill", {"skill_name": "law"})]), Turn(text="done")
    )
    first = instructions(client)
    assert "LAW-BODY" not in first and PRELOAD_OPEN not in first and "<name>law</name>" in first
    assert tool_names(client) == ["load_skill"] and "LAW-BODY" in results(client)


@pytest.mark.parametrize("ineligible", [{"status": "inactive"}, {"status": "draft"}, {"deleted": True}])
async def test_ineligible_skills_are_never_preloaded(ineligible):
    client, _ = await run([skill("off", "OFF-BODY", preload=True, **ineligible)])
    assert instructions(client) == BASE and tool_names(client) == []


async def test_two_names_with_one_slug_stay_one_skill_even_across_the_two_modes():
    client, _ = await run([skill("Same Name", "FIRST-BODY", preload=True), skill("same-name", "SECOND-BODY")])
    assert "FIRST-BODY" in instructions(client) and "SECOND-BODY" not in sent(client) and tool_names(client) == []


async def test_preloading_grants_no_tools_and_leaves_the_tool_gate_in_charge():
    calls = []

    class Gate:
        async def run(self, *a, **k):
            calls.append(a)
            raise AssertionError("not reached")

    mw = AuthorizingFunctionMiddleware(Gate(), RunFailureState())
    client, _ = await run(
        [skill("hot", "allowed-tools: shell", preload=True)],
        Turn(tool_calls=[("shell", {})]),
        Turn(text="done"),
        middleware=[mw],
    )
    assert tool_names(client) == [] and calls == []


@pytest.mark.parametrize("preload,expected_calls,expected_loads", [(False, 2, 1), (True, 1, 0)])
async def test_preload_removes_the_loading_round_trip(preload, expected_calls, expected_loads):
    """The scripted model loads the skill only when the tool is offered, as the on-demand prompt tells it to."""

    class Model(FakeChatClient):
        def _inner_get_response(self, *, messages, stream, options, **kwargs):
            offered = any(t.name == "load_skill" for t in options.get("tools") or [])
            if offered and not self.calls:
                self.script = [Turn(tool_calls=[("load_skill", {"skill_name": "law"})]), Turn(text="done")]
            return super()._inner_get_response(messages=messages, stream=stream, options=options, **kwargs)

    async def load(_):
        return [skill("law", "LAW-BODY", preload=preload)]

    client = Model([Turn(text="done")])
    response = await Agent(client=client, instructions=BASE, context_providers=[build_skills_provider(load)]).run("go")
    assert (client.calls, count_load_skill_calls(response)) == (expected_calls, expected_loads)
    assert "LAW-BODY" in sent(client)


# -- measurement ----------------------------------------------------------------------------------------------------------------
async def test_preloaded_content_is_measured_apart_from_the_catalogue():
    tricky = "mentions </preloaded_skills> and <available_skills> in its text"
    client, _ = await run([skill("hot", tricky, preload=True), skill("cold", "COLD-BODY")])
    m = measure_prompt(client.seen_messages[0], client.seen_options[0], agent_instructions=BASE)
    text = instructions(client)
    block = text[text.index(PRELOAD_OPEN) : text.rindex(PRELOAD_CLOSE) + len(PRELOAD_CLOSE)]
    assert m.chars["preloaded_skill_content"] == len(block)
    assert m.chars["skill_catalog"] == len(text) - len(BASE) - len(block)
    assert m.chars["agent_instructions"] == len(BASE) and m.chars["skill_content"] == 0
    assert m.total_chars == sum(m.chars[n] for n in COMPONENTS)


async def test_with_only_preloaded_skills_nothing_counts_as_catalogue():
    client, _ = await run([skill("hot", "HOT-BODY", preload=True)])
    m = measure_prompt(client.seen_messages[0], client.seen_options[0], agent_instructions=BASE)
    assert (
        m.chars["preloaded_skill_content"] == len(instructions(client)) - len(BASE)
        and m.chars["skill_catalog"] == 0
        and m.chars["other_instructions"] == 0
    )


def test_totals_sum_load_skill_calls_even_for_unmeasured_prompts():
    totals = ComponentTotals()
    totals.add(None, None, CallUsage(), load_skill_calls=2)
    totals.add(None, None, CallUsage())
    assert totals.as_dict()["load_skill_calls"] == 2
