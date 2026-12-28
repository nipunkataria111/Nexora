"""Spike S-6 (and the middleware half of S-1): behaviour of MAF function/chat middleware on deny, budget, cancel."""

import pytest
from agent_framework import (
    Agent,
    ChatMiddleware,
    ChatResponse,
    FunctionMiddleware,
    Message,
    MiddlewareTermination,
    tool,
)

from tests.fakes.chat_client import FakeChatClient, Turn

SECRET = "secret internal detail /etc/passwd"


@pytest.fixture
def runs():
    return {"n": 0}


@pytest.fixture
def send_email(runs):
    @tool(name="send_email", description="send")
    def send_email(to: str) -> str:
        runs["n"] += 1
        return f"sent to {to}"

    return send_email


def two_tool_turns():
    return [
        Turn(tool_calls=[("send_email", {"to": "a@b.c"})]),
        Turn(tool_calls=[("send_email", {"to": "a@b.c"})]),
        Turn(text="end"),
    ]


def results(resp):
    return [c.result for m in resp.messages for c in m.contents if c.type == "function_result"]


class Deny(FunctionMiddleware):
    def __init__(self, how):
        self.how = how

    async def process(self, context, call_next):
        if self.how == "terminate":
            raise MiddlewareTermination("permission.denied", result="DENIED:tool:execute")
        if self.how == "raise":
            raise RuntimeError(SECRET)
        await call_next()


async def test_allowed_tool_runs(send_email, runs):
    c = FakeChatClient([Turn(tool_calls=[("send_email", {"to": "x"})]), Turn(text="done")])
    r = await Agent(client=c, instructions="x", tools=[send_email], middleware=[Deny("allow")]).run("go")
    assert runs["n"] == 1 and r.text == "done" and c.calls == 2


async def test_termination_denies_tool_stops_loop_and_hides_internals(send_email, runs):
    c = FakeChatClient(two_tool_turns())
    r = await Agent(client=c, instructions="x", tools=[send_email], middleware=[Deny("terminate")]).run("go")
    assert runs["n"] == 0  # tool never executed
    assert c.calls == 1  # loop stopped: no further provider request
    assert results(r) == ["DENIED:tool:execute"]


async def test_plain_exception_is_sanitised_but_loop_continues(send_email, runs):
    """Documents WHY authorization failures must use MiddlewareTermination, not exceptions."""
    c = FakeChatClient([Turn(tool_calls=[("send_email", {"to": "x"})]), Turn(text="done")])
    r = await Agent(client=c, instructions="x", tools=[send_email], middleware=[Deny("raise")]).run("go")
    assert runs["n"] == 0
    assert all(SECRET not in str(x) for x in results(r)) and SECRET not in r.text  # no internals leaked
    assert c.calls == 2  # the model kept running after the failure


class Budget(ChatMiddleware):
    def __init__(self, allowed):
        self.left, self.failure, self.usage = allowed, None, []

    async def process(self, context, call_next):
        if self.left <= 0:
            self.failure = "budget.exceeded"
            # result must be a real ChatResponse: result=None crashes the agent loop (AttributeError)
            raise MiddlewareTermination(self.failure, result=ChatResponse(messages=[Message("assistant", ["[stopped]"])]))
        self.left -= 1
        await call_next()
        u = context.result.usage_details
        self.usage.append(None if not u else u.get("total_token_count"))


async def test_budget_termination_prevents_extra_provider_calls(send_email, runs):
    c = FakeChatClient(two_tool_turns())
    b = Budget(1)
    await Agent(client=c, instructions="x", tools=[send_email], middleware=[b]).run("go")
    assert c.calls == 1 and b.failure == "budget.exceeded" and runs["n"] == 1 and b.usage == [15]


async def test_missing_provider_usage_is_visible_not_fabricated(send_email):
    c = FakeChatClient([Turn(text="hi", output_tokens=None)])
    b = Budget(5)
    await Agent(client=c, instructions="x", middleware=[b]).run("go")
    assert b.usage == [None]


async def test_cancel_before_llm_makes_no_provider_call():
    flag = {"cancel": True}

    class CancelChat(ChatMiddleware):
        async def process(self, context, call_next):
            if flag["cancel"]:
                raise MiddlewareTermination(
                    "run.cancelled", result=ChatResponse(messages=[Message("assistant", ["[cancelled]"])])
                )
            await call_next()

    c = FakeChatClient([Turn(text="never")])
    r = await Agent(client=c, instructions="x", middleware=[CancelChat()]).run("go")
    assert c.calls == 0 and r.text == "[cancelled]"


async def test_cancel_before_tool_makes_no_tool_call(send_email, runs):
    class CancelFn(FunctionMiddleware):
        async def process(self, context, call_next):
            raise MiddlewareTermination("run.cancelled", result="CANCELLED")

    c = FakeChatClient(two_tool_turns())
    await Agent(client=c, instructions="x", tools=[send_email], middleware=[CancelFn()]).run("go")
    assert runs["n"] == 0 and c.calls == 1
