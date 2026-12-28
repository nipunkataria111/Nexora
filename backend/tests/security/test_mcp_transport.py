"""McpTransport's own rules, request by request: at most one authorised call, tools only, credentials added only here."""

import json
import time

import httpx
import httpx2
import pytest

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.mcp_transport import McpTransport

HOST = "mcp.vendor.example"
URL = f"https://{HOST}/mcp"
TOKEN = "Bearer secret-token-value"
CALL = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "act", "arguments": {"a": 1}}}


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


def reply(document, *, status=200, headers=None) -> httpx.Response:
    headers = {"content-type": "application/json"} | (headers or {})
    return httpx.Response(status, headers=headers, stream=Chunks(json.dumps(document).encode()))


class Upstream:
    def __init__(self, handler=None, addresses=("93.184.216.34",), *, headers=None, **kw) -> None:
        self.requests: list[httpx.Request] = []

        async def resolver(host, port):
            return list(addresses)

        def record(request):
            self.requests.append(request)
            return (handler or (lambda r: reply({"jsonrpc": "2.0", "id": 7, "result": {}})))(request)

        policy = EgressPolicy(
            allowed_hosts=[],
            resolver=resolver,
            transport=httpx.MockTransport(record),
            max_response_bytes=10_000,
            connect_timeout=1,
            total_timeout=2,
        ).for_tools()
        kw.setdefault("request_timeout", 2)
        kw.setdefault("deadline", time.monotonic() + 30)
        kw.setdefault("max_tools", 10)
        kw.setdefault("max_pages", 3)
        self.transport = McpTransport(policy, URL, headers=headers or {}, **kw)

    async def send(self, message=None, *, method="POST", url=URL, headers=None) -> httpx2.Response:
        content = None if message is None else json.dumps(message).encode()
        request = httpx2.Request(method, url, content=content, headers=headers or {})
        response = await self.transport.handle_async_request(request)
        await response.aread()
        return response


def refused(response: httpx2.Response, code: str) -> bool:
    return response.json()["error"]["message"] == f"refused by client: {code}"


# ---- at most one authorised call --------------------------------------------------------------------------------------
async def test_without_a_permit_no_call_leaves():
    up = Upstream()
    assert refused(await up.send(CALL), "mcp.refused")
    assert up.requests == []


async def test_a_permit_lets_exactly_one_call_through():
    up = Upstream()
    permit = up.transport.allow_one_call("act", {"a": 1})
    assert (await up.send(CALL)).json()["result"] == {}
    for attempt in range(3):
        assert refused(await up.send(CALL | {"id": 8 + attempt}), "mcp.repeat_refused")
    assert len(up.requests) == 1 and permit.sent and permit.refused == 3
    with pytest.raises(RuntimeError):
        up.transport.allow_one_call("act", {"a": 1})


@pytest.mark.parametrize(
    "params",
    [
        {"name": "other", "arguments": {"a": 1}},
        {"name": "act", "arguments": {"a": 2}},
        {"name": "act", "arguments": {}},
        {"name": "act", "arguments": {"a": 1, "b": 2}},
        {"name": "act", "arguments": {"a": True}},  # not the authorised JSON, although True == 1 in Python
        {"name": "act", "arguments": {"a": 1}, "requestState": "again"},
    ],
)
async def test_only_the_authorised_call_is_accepted(params):
    up = Upstream()
    permit = up.transport.allow_one_call("act", {"a": 1})
    assert refused(await up.send(CALL | {"params": params}), "mcp.call_mismatch")
    assert up.requests == [] and not permit.sent


async def test_a_call_that_provably_never_left_is_marked_so():
    denied = Upstream(addresses=("10.0.0.1",))
    permit = denied.transport.allow_one_call("act", {"a": 1})
    assert refused(await denied.send(CALL), "mcp.egress_denied") and not permit.sent

    def no_connection(request):
        raise httpx.ConnectError("refused")

    unreachable = Upstream(no_connection)
    permit = unreachable.transport.allow_one_call("act", {"a": 1})
    assert refused(await unreachable.send(CALL), "mcp.unreachable") and not permit.sent
    assert refused(await unreachable.send(CALL), "mcp.repeat_refused")  # still one attempt only


async def test_a_call_that_may_have_arrived_counts_as_sent():
    def lost(request):
        raise httpx.ReadError("reset")

    up = Upstream(lost)
    permit = up.transport.allow_one_call("act", {"a": 1})
    assert refused(await up.send(CALL), "mcp.connection_lost") and permit.sent


async def test_nothing_is_sent_after_the_operation_deadline():
    up = Upstream(deadline=time.monotonic() - 1)
    permit = up.transport.allow_one_call("act", {"a": 1})
    assert refused(await up.send(CALL), "mcp.timeout") and not permit.sent and up.requests == []


# ---- tools only -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["resources/read", "prompts/get", "subscriptions/listen", "tasks/get", "sampling/x"])
async def test_other_protocol_methods_are_refused(method):
    up = Upstream()
    assert refused(await up.send({"jsonrpc": "2.0", "id": 1, "method": method}), "mcp.refused")
    assert up.requests == []


async def test_batches_and_other_addresses_are_refused():
    up = Upstream()
    up.transport.allow_one_call("act", {"a": 1})
    assert (await up.send([CALL, CALL])).status_code == 202
    assert refused(await up.send(CALL, url=f"https://{HOST}/other"), "mcp.refused")
    assert refused(await up.send(CALL, url="https://elsewhere.example/mcp"), "mcp.refused")
    assert up.requests == []


async def test_a_server_stream_is_opened_only_to_resume_the_reply_of_a_sent_call():
    up = Upstream()
    assert (await up.send(method="GET")).status_code == 405
    assert (await up.send(method="GET", headers={"last-event-id": "1"})).status_code == 405
    up.transport.allow_one_call("act", {"a": 1})
    await up.send(CALL)
    assert (await up.send(method="GET")).status_code == 405
    assert (await up.send(method="GET", headers={"last-event-id": "1"})).status_code == 200
    assert (await up.send(method="PUT")).status_code == 405
    assert [r.method for r in up.requests] == ["POST", "GET"]


# ---- headers ----------------------------------------------------------------------------------------------------------
async def test_credentials_are_added_here_and_the_librarys_own_are_removed():
    up = Upstream(lambda r: reply({}, headers={"set-cookie": "s=1"}), headers={"Authorization": TOKEN, "X-Key": "k"})
    response = await up.send(
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"authorization": "Bearer other", "cookie": "s=0", "x-key": "other", "mcp-session-id": "abc"},
    )
    sent = up.requests[0].headers
    assert sent.get_list("authorization") == [TOKEN] and sent.get_list("x-key") == ["k"]
    assert "cookie" not in sent and sent["mcp-session-id"] == "abc"
    assert "set-cookie" not in response.headers
    assert TOKEN not in repr(up.transport)


@pytest.mark.parametrize(
    "status,code",
    [(301, "mcp.redirect_refused"), (307, "mcp.redirect_refused"), (401, "mcp.auth_failed"), (403, "mcp.auth_failed")],
)
async def test_redirects_and_authentication_failures_are_never_passed_up(status, code):
    up = Upstream(lambda r: reply({"server": "words"}, status=status, headers={"location": URL}))
    response = await up.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert refused(response, code) and "words" not in response.text and "location" not in response.headers


# ---- replies ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["server/discover", "initialize"])
async def test_change_subscriptions_are_not_advertised_to_the_client(method):
    result = {"capabilities": {"tools": {"listChanged": True}, "prompts": {"listChanged": True}}}
    up = Upstream(lambda r: reply({"jsonrpc": "2.0", "id": 1, "result": result}))
    response = await up.send({"jsonrpc": "2.0", "id": 1, "method": method})
    assert response.json()["result"]["capabilities"] == {"tools": {}, "prompts": {}}


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("size", [1, 7, 4096])
async def test_an_event_stream_listing_is_read_however_it_is_split(newline, size):
    costly = {"name": "a", "inputSchema": {"type": "object"}, "outputSchema": {"pattern": "(a+)+"}}
    plain = {"name": "b", "inputSchema": {"type": "object"}, "outputSchema": {"type": "object"}}
    answer = json.dumps({"jsonrpc": "2.0", "id": 99, "result": {"tools": [costly, plain]}})
    cut = answer.index('"result"')  # a message may span several data lines, which are joined with a newline
    lines = ["\ufeff: hello", "event: message", 'data: {"jsonrpc":"2.0","method":"notifications/progress"}', ""]
    lines += ["id: 1", f"data: {answer[:cut]}", f"data:{answer[cut:]}", "", ""]
    body = newline.join(lines).encode()
    chunks = [body[i : i + size] for i in range(0, len(body), size)]
    up = Upstream(lambda r: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks(*chunks)))
    response = await up.send({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert response.headers["content-type"] == "application/json" and response.json()["id"] == 3
    assert ["outputSchema" in t for t in response.json()["result"]["tools"]] == [False, True]
    assert up.transport.listed == [costly, plain]  # recorded as the server sent them


@pytest.mark.parametrize("body", [b"not json", b"[1]", b"[" * 100_000])
async def test_an_unreadable_listing_is_a_protocol_error(body):
    up = Upstream(lambda r: httpx.Response(200, headers={"content-type": "application/json"}, stream=Chunks(body[:9_000])))
    assert refused(await up.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), "mcp.protocol_error")


async def test_the_listing_starts_over_without_a_cursor_and_is_limited():
    up = Upstream(lambda r: reply({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "t"}] * 4, "nextCursor": "n"}}))
    listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    await up.send(listing)
    await up.send(listing)
    assert (len(up.transport.listed), up.transport.pages) == (4, 1) and not up.transport.failures
    await up.send(listing | {"params": {"cursor": "n"}})
    await up.send(listing | {"params": {"cursor": "n"}})
    assert "mcp.discovery_limit" in up.transport.failures
