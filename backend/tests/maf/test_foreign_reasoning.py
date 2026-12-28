"""An agent never replays another agent's reasoning, whatever provider or model either one runs on. No DB, no network."""

import pytest
from agent_framework import Agent, Content, Message

from nexus.maf.context.history import ForeignReasoningMiddleware, with_whole_tool_exchanges, without_foreign_reasoning
from tests.fakes.chat_client import FakeChatClient, Turn

ME, OTHER = "Manager", "Researcher"


def reasoning(text: str = "thinking it over") -> Content:
    return Content.from_text_reasoning(text=text)  # what a connector produces for a thinking model: no id, no signature


def types(message: Message) -> list[str]:
    return [c.type for c in message.contents]


def test_another_agents_reasoning_is_left_out_and_its_text_stays():
    history = [
        Message("user", [Content.from_text("task")]),
        Message("assistant", [reasoning(), Content.from_text("the reply")], author_name=OTHER),
    ]
    out = without_foreign_reasoning(history, ME)
    assert out is not None and [types(m) for m in out] == [["text"], ["text"]]
    assert out[1].text == "the reply" and out[1].author_name == OTHER and out[1].role == "assistant"


def test_the_original_messages_are_not_modified():
    original = Message("assistant", [reasoning(), Content.from_text("the reply")], author_name=OTHER)
    without_foreign_reasoning([original], ME)
    assert types(original) == ["text_reasoning", "text"]


def test_own_reasoning_and_messages_without_an_author_are_kept():
    history = [
        Message("assistant", [reasoning(), Content.from_text("mine")], author_name=ME),
        Message("assistant", [reasoning(), Content.from_text("nobody's")]),
    ]
    assert without_foreign_reasoning(history, ME) is None  # nothing to change: the caller keeps its list


def test_a_message_that_was_only_reasoning_is_left_out():
    history = [Message("assistant", [reasoning()], author_name=OTHER), Message("user", [Content.from_text("next")])]
    out = without_foreign_reasoning(history, ME)
    assert out is not None and [m.role for m in out] == ["user"]


def test_tool_calls_and_results_of_another_agent_are_untouched():
    call = Content.from_function_call("c1", "web_search", arguments={"query": "q"})
    result = Content.from_function_result("c1", result="found")
    history = [
        Message("assistant", [reasoning(), call], author_name=OTHER),
        Message("tool", [result], author_name=OTHER),
    ]
    out = without_foreign_reasoning(history, ME)
    assert out is not None and [types(m) for m in out] == [["function_call"], ["function_result"]]


@pytest.mark.parametrize("own", ["Manager", "someone else", ""])
def test_the_rule_names_no_provider_or_model(own):
    history = [Message("assistant", [reasoning("x"), Content.from_text("y")], author_name="Researcher")]
    out = without_foreign_reasoning(history, own)
    assert out is not None and types(out[0]) == ["text"]


async def test_the_model_is_sent_the_history_without_the_other_agents_reasoning():
    client = FakeChatClient([Turn(text="ok")])
    agent = Agent(client=client, name=ME, instructions="x", middleware=[ForeignReasoningMiddleware(ME)])
    history = [
        Message("user", [Content.from_text("task")]),
        Message("assistant", [reasoning(), Content.from_text("the reply")], author_name=OTHER),
        Message("user", [Content.from_text("ledger prompt")]),
    ]
    await agent.run(history)
    sent = [c.type for m in client.seen_messages[-1] for c in m.contents]
    assert "text_reasoning" not in sent and sent.count("text") == 3


def test_the_anthropic_request_built_from_such_a_history_has_no_unsigned_thinking_block():
    """The failure this rule prevents: another provider's reasoning became a `thinking` block with no signature."""
    from agent_framework_anthropic import AnthropicClient

    history = [
        Message("user", [Content.from_text("task")]),
        Message("assistant", [reasoning(), Content.from_text("the reply")], author_name=OTHER),
        Message("user", [Content.from_text("ledger prompt")]),
    ]
    client = AnthropicClient(api_key="not-a-real-key", model="any-model")
    before = client._prepare_messages_for_anthropic(history)
    assert any(b["type"] == "thinking" and "signature" not in b for m in before for b in m["content"])
    after = client._prepare_messages_for_anthropic(without_foreign_reasoning(history, ME))
    assert not any(b["type"] in ("thinking", "redacted_thinking") for m in after for b in m["content"])


# -- another agent's tool calls: a result needs its call -------------------------------------------------------------------


def call(call_id: str = "c1") -> Content:
    return Content.from_function_call(call_id, "web_search", arguments={"query": "q"})


def result(call_id: str = "c1", text: str = "found it") -> Content:
    return Content.from_function_result(call_id, result=text)


def test_another_agents_result_without_its_call_becomes_plain_text():
    """A turn that paused and finished later leaves the result in the shared history without its call."""
    original = Message("tool", [result()], author_name=OTHER)
    out = with_whole_tool_exchanges([Message("user", [Content.from_text("task")]), original], ME)
    assert out is not None and types(out[1]) == ["text"] and "found it" in out[1].text
    assert out[1].role == "assistant" and out[1].author_name == OTHER
    assert types(original) == ["function_result"]  # the original is untouched


def test_a_whole_tool_exchange_is_left_alone():
    history = [Message("assistant", [call()], author_name=OTHER), Message("tool", [result()], author_name=OTHER)]
    assert with_whole_tool_exchanges(history, ME) is None


def test_another_agents_call_that_never_got_a_result_is_left_out():
    history = [Message("assistant", [Content.from_text("looking"), call()], author_name=OTHER)]
    out = with_whole_tool_exchanges(history, ME)
    assert out is not None and types(out[0]) == ["text"]


def test_a_non_text_result_is_kept_as_text():
    out = with_whole_tool_exchanges(
        [Message("tool", [Content.from_function_result("c1", result={"hits": 3})], author_name=OTHER)], ME
    )
    assert out is not None and '"hits": 3' in out[0].text


def test_this_agents_own_and_unauthored_tool_messages_are_never_changed():
    history = [Message("tool", [result("a")], author_name=ME), Message("assistant", [call("b")]), Message("tool", [result("c")])]
    assert with_whole_tool_exchanges(history, ME) is None


def test_the_anthropic_request_has_no_tool_result_without_its_tool_use():
    """The failure this prevents: a tool_result with no tool_use is refused (400)."""
    from agent_framework_anthropic import AnthropicClient

    history = [
        Message("user", [Content.from_text("task")]),
        Message("tool", [result()], author_name=OTHER),
        Message("assistant", [Content.from_text("final reply")], author_name=OTHER),
        Message("user", [Content.from_text("ledger prompt")]),
    ]
    client = AnthropicClient(api_key="not-a-real-key", model="any-model")
    blocks = lambda msgs: [b["type"] for m in client._prepare_messages_for_anthropic(msgs) for b in m["content"]]  # noqa: E731
    assert "tool_result" in blocks(history) and "tool_use" not in blocks(history)
    fixed = with_whole_tool_exchanges(history, ME)
    assert "tool_result" not in blocks(fixed) and "found it" in str([m.text for m in fixed])


async def test_the_model_is_sent_a_history_with_whole_tool_exchanges_and_no_foreign_reasoning():
    client = FakeChatClient([Turn(text="ok")])
    agent = Agent(client=client, name=ME, instructions="x", middleware=[ForeignReasoningMiddleware(ME)])
    history = [
        Message("user", [Content.from_text("task")]),
        Message("assistant", [reasoning(), Content.from_text("noted")], author_name=OTHER),
        Message("tool", [result()], author_name=OTHER),
        Message("user", [Content.from_text("ledger prompt")]),
    ]
    await agent.run(history)
    sent = [c.type for m in client.seen_messages[-1] for c in m.contents]
    assert "text_reasoning" not in sent and "function_result" not in sent
