"""Spike S-8: inactive/deleted skills never enter the execution context; skills grant no tools; no scripts.

There is no review gate any more: every skill version is reviewed automatically when it is written."""

import uuid
from types import SimpleNamespace

import pytest
from agent_framework import Agent, MiddlewareTermination

from nexus.maf.middleware import RunFailureState
from nexus.maf.skills import SkillRecord, build_skills_provider
from nexus.maf.tools import TOOL_ID_KEY, AuthorizingFunctionMiddleware, ToolRefusedError
from tests.fakes.chat_client import FakeChatClient, Turn

ACTIVE_BODY = "ACTIVE-BODY: always cite sources"
INACTIVE_BODY = "INACTIVE-BODY"
DELETED_BODY = "DELETED-BODY"


def records():
    mk = lambda n, b, **kw: SkillRecord(uuid.uuid4(), n, f"desc {n}", b, **kw)  # noqa: E731
    return [
        mk("Good Skill", ACTIVE_BODY),
        mk("Off Skill", INACTIVE_BODY, status="inactive"),
        mk("Gone Skill", DELETED_BODY, deleted=True),
    ]


def render(messages) -> str:
    return "\n".join(str(getattr(c, "text", None) or getattr(c, "result", None) or "") for m in messages for c in m.contents)


def everything_seen(client) -> str:
    """All text the model could see: messages, system instructions and tool descriptions."""
    parts = [render(call) for call in client.seen_messages]
    parts += [
        str(o.get("instructions", "")) + str([getattr(t, "name", t) for t in o.get("tools", [])]) for o in client.seen_options
    ]
    return "\n".join(parts)


async def run_agent(script, **agent_kw):
    async def loader(ctx):
        return records()

    c = FakeChatClient(script)
    ag = Agent(client=c, instructions="base", context_providers=[build_skills_provider(loader)], **agent_kw)
    r = await ag.run("go")
    return c, r


async def test_only_active_skill_is_advertised():
    c, _ = await run_agent([Turn(text="ok")])
    seen = everything_seen(c)
    assert "good-skill" in seen
    for hidden in ("off-skill", "gone-skill", INACTIVE_BODY, DELETED_BODY):
        assert hidden not in seen


async def test_progressive_disclosure_body_only_after_load_and_no_approval_needed():
    c, r = await run_agent([Turn(tool_calls=[("load_skill", {"skill_name": "good-skill"})]), Turn(text="done")])
    assert ACTIVE_BODY not in str(c.seen_options[0]) and ACTIVE_BODY not in render(c.seen_messages[0])  # not preloaded
    assert ACTIVE_BODY in render(c.seen_messages[1])  # delivered only after load_skill
    assert r.text == "done" and not r.user_input_requests  # disable_load_skill_approval worked


async def test_loading_an_inactive_skill_by_name_fails_and_never_leaks():
    c, _ = await run_agent([Turn(tool_calls=[("load_skill", {"skill_name": "off-skill"})]), Turn(text="done")])
    assert INACTIVE_BODY not in everything_seen(c)


class RecordingGate:
    """Stands in for ToolGate: records what reaches it and refuses everything."""

    def __init__(self) -> None:
        self.calls: list[tuple[str | None, str]] = []

    async def run(self, raw_id, name, call_id, arguments):
        self.calls.append((raw_id, name))
        raise ToolRefusedError("tool.denied.unknown_tool")


async def test_load_skill_works_behind_the_tool_gate():
    gate = RecordingGate()
    mw = AuthorizingFunctionMiddleware(gate, RunFailureState())
    c, r = await run_agent([Turn(tool_calls=[("load_skill", {"skill_name": "good-skill"})]), Turn(text="done")], middleware=[mw])
    assert ACTIVE_BODY in render(c.seen_messages[1]) and r.text == "done"
    assert gate.calls == []


@pytest.mark.parametrize(
    ("name", "properties"),
    [("other_tool", {}), ("load_skill", {TOOL_ID_KEY: "db-tool-id"})],  # no id, other name | database tool, same name
)
async def test_only_the_skill_loader_skips_the_gate(name, properties):
    gate = RecordingGate()
    mw = AuthorizingFunctionMiddleware(gate, RunFailureState())
    context = SimpleNamespace(
        function=SimpleNamespace(name=name, additional_properties=properties), metadata={"call_id": "c1"}, arguments={}
    )

    async def call_next():
        raise AssertionError("must not execute outside the gate")

    with pytest.raises(MiddlewareTermination):
        await mw.process(context, call_next)
    assert gate.calls == [(properties.get(TOOL_ID_KEY), name)]


async def test_skill_grants_no_tools_and_script_tool_is_removed():
    c, _ = await run_agent([Turn(text="ok")])
    tools = [getattr(t, "name", t) for t in c.seen_options[0].get("tools", [])]
    assert tools == ["load_skill"]  # no run_skill_script, no read_skill_resource, no extras
    assert "run_skill_script" not in str(c.seen_options[0].get("instructions"))
