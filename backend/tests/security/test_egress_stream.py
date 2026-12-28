"""EgressPolicy.open_stream keeps every control of fetch(), never follows a redirect and bounds what it delivers."""

import asyncio

import httpx
import pytest

from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy

PUBLIC = "93.184.216.34"
HOST = "mcp.vendor.example"
URL = f"https://{HOST}/mcp"


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes, then_wait: float = 0) -> None:
        self.chunks, self.wait, self.closed = chunks, then_wait, False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk
        await asyncio.sleep(self.wait)

    async def aclose(self) -> None:
        self.closed = True


def policy(handler=None, *, addresses=(PUBLIC,), **kw) -> EgressPolicy:
    async def resolver(host, port):
        return list(addresses)

    kw.setdefault("max_response_bytes", 1_000)
    kw.setdefault("connect_timeout", 1.0)
    kw.setdefault("total_timeout", 2.0)
    return EgressPolicy(
        allowed_hosts=[],
        resolver=resolver,
        transport=httpx.MockTransport(handler or (lambda r: httpx.Response(200, stream=Chunks(b"ok")))),
        **kw,
    ).for_tools()


async def read(stream) -> bytes:
    try:
        return b"".join([c async for c in stream.iter_bytes()])
    finally:
        await stream.aclose()


async def test_the_connection_is_pinned_and_keeps_the_host_name():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname"), request.headers))
        return httpx.Response(200, stream=Chunks(b"a", b"b"))

    stream = await policy(handler).open_stream("POST", URL, headers={"accept-encoding": "gzip", "x": "1"}, content=b"{}")
    assert await read(stream) == b"ab"
    ip, host, sni, headers = seen[0]
    assert (ip, host, sni) == (PUBLIC, HOST, HOST)
    assert headers.get_list("accept-encoding") == ["identity"] and headers["x"] == "1"


@pytest.mark.parametrize(
    "url,addresses",
    [
        (URL, ("10.0.0.1",)),
        (URL, (PUBLIC, "127.0.0.1")),
        ("https://169.254.169.254/mcp", ("169.254.169.254",)),
        (f"http://{HOST}/mcp", (PUBLIC,)),
        (f"https://user:pw@{HOST}/mcp", (PUBLIC,)),
        ("file:///etc/passwd", (PUBLIC,)),
    ],
)
async def test_the_same_requests_are_denied_as_for_fetch(url, addresses):
    with pytest.raises(EgressDeniedError):
        await policy(addresses=addresses).open_stream("POST", url)


async def test_redirects_are_returned_not_followed_whatever_the_policy_allows():
    hops = []

    def handler(request):
        hops.append(1)
        return httpx.Response(307, headers={"location": URL}, stream=Chunks())

    stream = await policy(handler, max_redirects=3).open_stream("POST", URL)
    assert stream.status == 307 and len(hops) == 1
    await stream.aclose()


async def test_the_body_is_capped():
    body = Chunks(b"x" * 600, b"x" * 600)
    stream = await policy(lambda r: httpx.Response(200, stream=body)).open_stream("GET", URL)
    with pytest.raises(EgressLimitError) as e:
        await read(stream)
    assert e.value.reason == "response_too_large" and body.closed


async def test_an_encoded_body_is_refused_because_the_cap_could_not_count_it():
    response = lambda r: httpx.Response(200, headers={"content-encoding": "gzip"}, stream=Chunks(b"x"))  # noqa: E731
    with pytest.raises(EgressLimitError) as e:
        await policy(response).open_stream("GET", URL)
    assert e.value.reason == "encoded_response" and e.value.request_sent


async def test_a_body_that_never_ends_hits_the_deadline_which_can_only_be_narrowed():
    body = Chunks(b"x", then_wait=30)
    stream = await policy(lambda r: httpx.Response(200, stream=body)).open_stream("GET", URL, timeout=0.2)
    with pytest.raises(EgressLimitError) as e:
        async with asyncio.timeout(1):
            await read(stream)
    assert e.value.reason == "timeout" and body.closed

    async def silent(request):
        await asyncio.sleep(30)

    with pytest.raises(EgressLimitError):
        async with asyncio.timeout(1.5):
            await policy(silent, total_timeout=0.3).open_stream("GET", URL, timeout=60)


@pytest.mark.parametrize(
    "error,sent", [(httpx.ConnectError, False), (httpx.ConnectTimeout, False), (httpx.ReadError, True), (httpx.ReadTimeout, True)]
)
async def test_failures_say_whether_the_request_may_have_been_received(error, sent):
    def handler(request):
        raise error("boom")

    with pytest.raises(EgressLimitError) as e:
        await policy(handler).open_stream("POST", URL)
    assert e.value.request_sent is sent


async def test_the_next_validated_address_is_tried_only_when_nothing_was_sent():
    tried = []

    def handler(request):
        tried.append(request.url.host)
        if len(tried) == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, stream=Chunks(b"ok"))

    assert await read(await policy(handler, addresses=(PUBLIC, "8.8.8.8")).open_stream("POST", URL)) == b"ok"
    assert tried == [PUBLIC, "8.8.8.8"]
