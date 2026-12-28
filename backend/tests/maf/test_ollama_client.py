"""Ollama through the official MAF `OllamaChatClient`, built by `build_chat_client` exactly as the worker builds it, with a fake
Ollama server at the network edge (behind the real EgressPolicy + EgressTransport)."""

import json

import httpx
import pytest
from agent_framework import Agent
from agent_framework.ollama import OllamaChatClient

from nexus.domain.llm_providers import runtime_options
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.clients import build_chat_client
from nexus.maf.workflow import RunTerminatedError

ORIGIN = "http://ollama.internal:11434"
KEY = "proxy-token-1234567890"


def chat_reply(text_="OLLAMA-SAYS-HI", tool_calls=None):
    msg = {"role": "assistant", "content": "" if tool_calls else text_}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {
        "model": "qwen2.5:3b",
        "created_at": "2026-11-30T00:00:00Z",
        "message": msg,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 11,
        "eval_count": 4,
    }


class FakeOllama:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.stream_lines: list[dict] | None = None

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        body = json.loads(req.content or b"{}")
        if body.get("stream"):
            lines = self.stream_lines or [
                {**chat_reply("OLLAMA-"), "done": False},
                {**chat_reply("STREAMED"), "done": True},
            ]
            payload = b"\n".join(json.dumps(x).encode() for x in lines) + b"\n"
            return httpx.Response(200, content=payload, headers={"content-type": "application/x-ndjson"})
        return httpx.Response(200, json=chat_reply())

    @property
    def last_body(self) -> dict:
        return json.loads(self.requests[-1].content)


def egress_for(server: FakeOllama) -> EgressPolicy:
    async def resolver(host, port):
        return {"ollama.internal": ["10.0.4.12"]}.get(host, ["93.184.216.34"])

    return EgressPolicy(
        allowed_hosts=[],
        resolver=resolver,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(server.handle),
        private_origins=ORIGIN,
    )


def client(server, *, key=None, failures=None):
    return build_chat_client(
        provider="ollama",
        base_url=ORIGIN,
        model="qwen2.5:3b",
        api_key=key,
        header=None,
        prefix=None,
        extra_headers=None,
        egress=egress_for(server),
        timeout=3,
        on_failure=(failures if failures is not None else []).append,
    )


def agent(c, **options):
    return Agent(client=c, instructions="be brief", default_options={"max_tokens": 512, "temperature": 0.2, **options})


async def test_builds_the_official_maf_client_and_every_request_goes_through_egress():
    s = FakeOllama()
    c = client(s)
    assert isinstance(c, OllamaChatClient)
    r = await agent(c).run("hi")
    assert r.text == "OLLAMA-SAYS-HI"
    assert r.usage_details["input_token_count"] == 11 and r.usage_details["output_token_count"] == 4
    req = s.requests[0]
    assert req.url.path == "/api/chat" and str(req.url).startswith("http://10.0.4.12:11434")  # pinned private IP
    assert req.headers["host"] == "ollama.internal:11434" and "authorization" not in req.headers  # keyless


async def test_agent_limits_reach_the_wire_as_num_ctx_and_num_predict():
    s = FakeOllama()
    await agent(client(s), top_p=0.8, seed=7, **runtime_options("ollama", context_tokens=8192)).run("hi")
    opts = s.last_body["options"]
    assert opts["num_ctx"] == 8192 and opts["num_predict"] == 512 and opts["temperature"] == 0.2
    assert opts["top_p"] == 0.8 and opts["seed"] == 7
    assert "tool_choice" not in s.last_body  # Ollama has no tool_choice; Nexus never sets one


async def test_process_environment_cannot_redirect_or_authenticate(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://evil.example:11434")
    monkeypatch.setenv("OLLAMA_API_KEY", "ENV-LEAKED-KEY")
    monkeypatch.setenv("OLLAMA_MODEL", "env-model")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.evil:3128")
    s = FakeOllama()
    await agent(client(s)).run("hi")
    req = s.requests[0]
    assert req.headers["host"] == "ollama.internal:11434" and "authorization" not in req.headers
    assert "ENV-LEAKED-KEY" not in json.dumps(dict(req.headers)) and s.last_body["model"] == "qwen2.5:3b"


async def test_optional_key_is_sent_as_bearer_and_replaces_any_environment_key(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "ENV-LEAKED-KEY")
    s = FakeOllama()
    await agent(client(s, key=KEY)).run("hi")
    assert s.requests[0].headers["authorization"] == f"Bearer {KEY}"


async def test_streaming_works_through_the_transport():
    s = FakeOllama()
    chunks = [u.text async for u in agent(client(s)).run("hi", stream=True) if u.text]
    assert "".join(chunks) == "OLLAMA-STREAMED" and s.last_body["stream"] is True


async def test_in_band_stream_errors_are_scrubbed_and_mapped():
    s = FakeOllama()
    s.stream_lines = [{**chat_reply("partial"), "done": False}, {"error": "UPSTREAM-SECRET model crashed at /models/x"}]
    failures: list[str] = []
    with pytest.raises(Exception) as e:  # noqa: B017 - whatever MAF raises, the upstream words must not be in it
        async for _ in agent(client(s, failures=failures)).run("hi", stream=True):
            pass
    assert "UPSTREAM-SECRET" not in str(e.value) and failures == ["llm.upstream_error"]


async def test_unknown_model_maps_to_a_stable_code_without_upstream_text():
    s = FakeOllama()
    s.handle = lambda req: s.requests.append(req) or httpx.Response(404, json={"error": "model 'x' not found, SECRET-PATH"})
    failures: list[str] = []
    with pytest.raises(Exception) as e:  # noqa: B017
        await agent(client(s, failures=failures)).run("hi")
    assert failures == ["llm.not_found"] and "SECRET-PATH" not in str(e.value)


async def test_unlisted_ollama_hosts_are_refused_before_any_request():
    s = FakeOllama()
    c = build_chat_client(
        provider="ollama",
        base_url="http://10.9.9.9:11434",
        model="m",
        api_key=None,
        header=None,
        prefix=None,
        extra_headers=None,
        egress=egress_for(s),
        timeout=3,
        on_failure=(failures := []).append,
    )
    with pytest.raises(Exception):  # noqa: B017
        await agent(c).run("hi")
    assert s.requests == [] and failures == ["llm.egress_denied"]


def test_keyed_providers_never_build_without_a_key():
    for provider in ("anthropic", "openai_compatible", "azure_openai"):
        with pytest.raises(RunTerminatedError) as e:
            build_chat_client(
                provider=provider,
                base_url="https://api.vendor.example",
                model="m",
                api_key=None,
                header=None,
                prefix=None,
                extra_headers=None,
                egress=egress_for(FakeOllama()),
                timeout=3,
                on_failure=lambda c: None,
            )
        assert e.value.failure_code == "llm.secret_unavailable"
