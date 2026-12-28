"""The httpx2 adapter (Anthropic SDK) enforces exactly the same egress policy as the httpx one (shared `_Forward`)."""

import httpx
import httpx2
import pytest

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.llm.transport import EgressTransport2

HOST = "llm.vendor.example"
KEY = "sk-REAL-KEY-ANTHROPIC-9"


def build(handler, *, hosts=(HOST,), max_bytes=100_000, static=None):
    failures: list[str] = []

    async def public(h, p):
        return ["93.184.216.34"]

    egress = EgressPolicy(
        allowed_hosts=list(hosts),
        resolver=public,
        max_response_bytes=max_bytes,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(handler),
    )
    t = EgressTransport2(
        egress,
        auth_header="x-api-key",
        auth_value=KEY,
        static_headers=static or {"anthropic-version": "2023-06-01"},
        on_failure=failures.append,
    )
    return httpx2.AsyncClient(transport=t), failures, t


async def test_sdk_credentials_are_stripped_and_only_the_configured_one_is_sent():
    seen: list[httpx.Request] = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"ok": True}, headers={"set-cookie": "s=1", "x-keep": "1"})

    c, failures, _ = build(h)
    r = await c.post(
        f"https://{HOST}/v1/messages",
        json={"a": 1},
        headers={
            "Authorization": "Bearer SDK-SECRET",
            "x-api-key": "SDK-SECRET",
            "api-key": "SDK-SECRET",
            "Cookie": "c=1",
            "Proxy-Authorization": "p",
        },
    )
    assert r.status_code == 200 and failures == []
    got = seen[0].headers
    assert got["x-api-key"] == KEY and got["anthropic-version"] == "2023-06-01"
    assert not {"authorization", "api-key", "cookie", "proxy-authorization"} & set(got.keys())
    assert "SDK-SECRET" not in str(dict(got)) and got["host"] == HOST
    assert "set-cookie" not in r.headers and r.headers["x-keep"] == "1"  # upstream cookies never reach the SDK


async def test_unlisted_hosts_and_plain_http_are_refused_before_any_request_is_made():
    calls = []
    c, failures, _ = build(lambda req: calls.append(req) or httpx.Response(200, json={}))
    for url in ("https://evil.example/v1/messages", f"http://{HOST}/v1/messages", "https://169.254.169.254/latest"):
        with pytest.raises(httpx2.ConnectError):
            await c.post(url, json={})
    assert calls == [] and failures == ["llm.egress_denied"] * 3


async def test_oversize_responses_are_cut_off_with_a_stable_code():
    c, failures, _ = build(lambda req: httpx.Response(200, content=b"x" * 5000), max_bytes=100)
    with pytest.raises(httpx2.ConnectError):
        await c.post(f"https://{HOST}/v1/messages", json={})
    assert failures == ["llm.response_too_large"]


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "llm.auth_failed"),
        (403, "llm.auth_failed"),
        (404, "llm.not_found"),
        (429, "llm.rate_limited"),
        (400, "llm.bad_request"),
        (500, "llm.upstream_error"),
        (529, "llm.upstream_error"),
    ],
)
async def test_failure_statuses_become_stable_codes_and_the_body_is_not_inspected(status, code):
    c, failures, _ = build(lambda req: httpx.Response(status, json={"error": "UPSTREAM-DETAIL"}))
    r = await c.post(f"https://{HOST}/v1/messages", json={})
    assert r.status_code == status and failures == [code]


async def test_the_key_never_appears_in_repr_or_exceptions():
    c, _, t = build(lambda req: httpx.Response(200, json={}))
    assert KEY not in repr(t) and KEY not in repr(c._transport) and "***" in repr(t)
    with pytest.raises(httpx2.ConnectError) as e:
        await c.post("https://evil.example/", json={})
    assert KEY not in str(e.value) and KEY not in repr(e.value)
