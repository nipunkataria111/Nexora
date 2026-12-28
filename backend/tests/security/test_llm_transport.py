"""Every model request goes through EgressPolicy; the key lives only in the transport; failures become stable codes."""

import json

import httpx
import pytest
from agent_framework import Agent
from agent_framework.openai import OpenAIChatCompletionClient
from openai import AsyncOpenAI

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.llm.transport import EgressTransport, status_code_for

HOST = "llm.vendor.example"
KEY = "sk-REAL-KEY-123456"
OK = {
    "id": "c1",
    "object": "chat.completion",
    "created": 1,
    "model": "m1",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "HELLO"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
}


class Server:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.responder = lambda req: httpx.Response(200, json=OK)

    def handle(self, req):
        self.requests.append(req)
        return self.responder(req)


def make(server, *, hosts=(HOST,), resolver=None, max_bytes=100_000, header="Authorization", value=f"Bearer {KEY}", static=None):
    failures: list[str] = []

    async def public(h, p):
        return ["93.184.216.34"]

    egress = EgressPolicy(
        allowed_hosts=list(hosts),
        resolver=resolver or public,
        max_response_bytes=max_bytes,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(server.handle),
    )
    transport = EgressTransport(
        egress, auth_header=header, auth_value=value, static_headers=static or {}, on_failure=failures.append
    )
    http = httpx.AsyncClient(transport=transport)
    sdk = AsyncOpenAI(api_key="managed-by-transport", base_url=f"https://{HOST}/v1", http_client=http, max_retries=0)
    return OpenAIChatCompletionClient(model="m1", async_client=sdk), failures, transport


async def ask(client):
    return await Agent(client=client, instructions="x").run("hi")


async def test_round_trip_maps_text_and_usage_and_sends_only_the_configured_credentials():
    s = Server()
    client, failures, _ = make(s, static={"x-tenant": "t1"})
    r = await ask(client)
    assert r.text == "HELLO" and r.usage_details["input_token_count"] == 11 and r.usage_details["output_token_count"] == 4
    req = s.requests[0]
    assert req.headers["authorization"] == f"Bearer {KEY}" and req.headers["x-tenant"] == "t1" and req.headers["host"] == HOST
    assert str(req.url).startswith("https://93.184.216.34") and req.url.path == "/v1/chat/completions"  # pinned IP, original Host
    body = json.loads(req.content)
    assert body["model"] == "m1" and failures == []
    assert "managed-by-transport" not in json.dumps(dict(req.headers))  # SDK placeholder never sent


async def test_a_different_auth_header_replaces_the_sdk_default_entirely():
    s = Server()
    client, _, _ = make(s, header="api-key", value=KEY)
    await ask(client)
    h = s.requests[0].headers
    assert h["api-key"] == KEY and "authorization" not in h


@pytest.mark.parametrize(
    "hosts,resolver,code",
    [
        (("other.example",), None, "llm.egress_denied"),  # not on the allow-list
        ((HOST,), "private", "llm.egress_denied"),  # resolves to a private address
    ],
)
async def test_denied_destinations_never_reach_the_network(hosts, resolver, code):
    s = Server()

    async def private(h, p):
        return ["10.0.0.5"]

    client, failures, _ = make(s, hosts=hosts, resolver=private if resolver else None)
    with pytest.raises(Exception):  # noqa: B017,PT011 - the SDK wraps connection errors
        await ask(client)
    assert s.requests == [] and failures[0] == code


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "llm.auth_failed"),
        (403, "llm.auth_failed"),
        (429, "llm.rate_limited"),
        (500, "llm.upstream_error"),
        (503, "llm.upstream_error"),
        (400, "llm.bad_request"),
        (404, "llm.not_found"),
    ],
)
async def test_provider_errors_become_stable_codes_and_are_never_retried(status, code):
    s = Server()
    s.responder = lambda req: httpx.Response(status, json={"error": {"message": "SECRET-UPSTREAM-DETAIL"}})
    client, failures, _ = make(s)
    with pytest.raises(Exception):  # noqa: B017,PT011
        await ask(client)
    assert len(s.requests) == 1 and failures == [code]  # exactly one attempt: the SDK must not retry


async def test_oversized_responses_are_cut_off():
    s = Server()
    s.responder = lambda req: httpx.Response(200, content=b"x" * 5000)
    client, failures, _ = make(s, max_bytes=1000)
    with pytest.raises(Exception):  # noqa: B017,PT011
        await ask(client)
    assert failures == ["llm.response_too_large"]


async def test_redirects_are_not_followed_to_another_host():
    s = Server()
    s.responder = lambda req: httpx.Response(302, headers={"location": "https://169.254.169.254/latest"})
    client, failures, _ = make(s)
    with pytest.raises(Exception):  # noqa: B017,PT011
        await ask(client)
    assert len(s.requests) == 1 and all("169.254" not in str(r.url) for r in s.requests)


def test_the_key_never_appears_in_repr_or_status_mapping():
    s = Server()
    _, _, transport = make(s)
    assert KEY not in repr(transport) and "***" in repr(transport)
    assert status_code_for(200) is None and status_code_for(302) is None
