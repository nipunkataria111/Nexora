"""The Ollama chat client drops exactly the options its connector declares not configurable (no network)."""

from agent_framework import Message
from agent_framework.ollama import OllamaChatOptions

from nexus.maf.provider_builders import _OllamaChatClient, declared_unsupported


def test_the_connector_declares_which_options_it_cannot_take():
    declared = declared_unsupported(OllamaChatOptions)
    # MAF's Handoff orchestration sets this one on every participant; the connector says it cannot take it
    assert "allow_multiple_tool_calls" in declared
    assert "temperature" not in declared and "max_tokens" not in declared


def test_declared_unsupported_options_never_reach_the_sdk_and_the_rest_do():
    client = _OllamaChatClient(model="any-local-model", host="http://127.0.0.1:1")
    prepared = client._prepare_options(  # noqa: SLF001 - the connector's own preparation, as a run calls it
        [Message("user", ["hi"])],
        {"model": "any-local-model", "temperature": 0.2, "max_tokens": 50, "allow_multiple_tool_calls": False},
    )
    flat = repr(prepared)
    assert "allow_multiple_tool_calls" not in flat
    assert "0.2" in flat and "50" in flat  # options the connector does take are passed on
