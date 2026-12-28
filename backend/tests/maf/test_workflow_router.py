"""The Auto mode router runs as a real MAF Agent; only the provider behind it is scripted."""

import json
import uuid
from dataclasses import replace
from decimal import Decimal

import httpx
import pytest

from nexus.application.workflow_routing_service import RouterModelError
from nexus.domain.config_resolution import ResolvedConfig
from nexus.domain.llm_providers import REGISTRY
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.clients import build_chat_client
from nexus.maf.workflow_router import MafWorkflowRouter
from tests.fakes.chat_client import FakeChatClient, Turn

CONFIG = ResolvedConfig(
    llm_configuration_id=str(uuid.uuid4()),
    model_id="m1",
    temperature=Decimal("0.4"),
    max_output_tokens=300,
    max_run_tokens=1000,
    max_run_cost=Decimal("1"),
    max_turns=3,
    max_tool_calls=3,
    context_tokens=8000,
    provider="ollama",
)


class Clients:
    def __init__(self, client=None, error_code: str | None = None) -> None:
        self.client, self.error_code, self.specs = client, error_code, []

    async def prepare(self, specs, state):
        self.specs = list(specs)
        if self.error_code:
            state.fail(self.error_code)
            raise ConnectionError("provider detail that must not leak")
        return lambda spec: self.client


async def test_it_asks_the_model_once_with_the_borrowed_limits_and_returns_text_and_usage():
    chat = FakeChatClient([Turn(text='{"workflow": 1}')])
    reply = await MafWorkflowRouter(Clients(chat)).complete(
        CONFIG, project_id=uuid.uuid4(), instructions="route this", prompt="the question"
    )
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ('{"workflow": 1}', 10, 5)
    assert chat.calls == 1
    assert [m.text for m in chat.seen_messages[0]][-1] == "the question"
    options = chat.seen_options[0]
    assert (options["model"], options["temperature"], options["max_tokens"], options["num_ctx"]) == ("m1", 0.4, 300, 8000)
    assert not options.get("tools")


async def test_a_provider_failure_leaves_only_the_scrubbed_code():
    with pytest.raises(RouterModelError) as caught:
        await MafWorkflowRouter(Clients(error_code="llm.auth_failed")).complete(
            CONFIG, project_id=uuid.uuid4(), instructions="i", prompt="p"
        )
    assert caught.value.code == "llm.auth_failed" and str(caught.value) == "llm.auth_failed"
    assert caught.value.__cause__ is None


# -- every provider -------------------------------------------------------------------------------------------------------

HOST = "llm.vendor.example"
ANSWER = '{"workflow": 1, "reason": "fits"}'


def _chat_completions(model):
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _messages(model):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": ANSWER}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def _ollama_chat(model):
    return {
        "model": model,
        "created_at": "2026-11-30T00:00:00Z",
        "message": {"role": "assistant", "content": ANSWER},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 10,
        "eval_count": 5,
    }


# provider key -> (base URL, the path its official client calls, its reply). A provider added to the registry needs a row here.
WIRE = {
    "anthropic": (f"https://{HOST}", "/v1/messages", _messages),
    "openai_compatible": (f"https://{HOST}/v1", "/v1/chat/completions", _chat_completions),
    "azure_openai": (f"https://{HOST}/openai/v1", "/openai/v1/chat/completions", _chat_completions),
    "ollama": (f"https://{HOST}", "/api/chat", _ollama_chat),
}


@pytest.mark.parametrize("provider", sorted(REGISTRY))
async def test_every_registered_provider_answers_through_its_official_client(provider):
    base_url, path, reply_of = WIRE[provider]
    model = f"any-model-of-{provider}"
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json=reply_of(model))

    async def public(host, port):
        return ["93.184.216.34"]

    egress = EgressPolicy(
        allowed_hosts=[HOST],
        resolver=public,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(handle),  # carries the Anthropic SDK's httpx2 requests too
    )

    class Real:  # ProviderClients without its database read: the same one place that builds a run's client
        async def prepare(self, specs, state):
            client = build_chat_client(
                provider=provider,
                base_url=base_url,
                model=model,
                api_key="k",
                header=None,
                prefix=None,
                extra_headers=None,
                egress=egress,
                timeout=3,
                on_failure=state.fail,
            )
            return lambda spec: client

    reply = await MafWorkflowRouter(Real()).complete(
        replace(CONFIG, provider=provider, model_id=model), project_id=uuid.uuid4(), instructions="route", prompt="question"
    )
    assert (reply.text, reply.input_tokens, reply.output_tokens) == (ANSWER, 10, 5)
    assert [r.url.path for r in seen] == [path]
    body = json.loads(seen[0].content)
    assert body["model"] == model
    # a provider-only option goes to the provider that declares it, and to no other
    assert ("num_ctx" in json.dumps(body)) == (REGISTRY[provider].runtime_context_option == "num_ctx")
