"""S-9: Anthropic STREAMING through the egress-pinned httpx2 transport. The worker itself does not stream (the budget middleware needs the
provider's final usage), so this establishes what works if streaming is ever enabled, and pins what does NOT yet (in-band errors)."""

import json

import httpx
import httpx2
import pytest
from agent_framework import Agent
from agent_framework_anthropic import AnthropicClient
from anthropic import AsyncAnthropic

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.llm.transport import EgressTransport2

HOST = "llm.vendor.example"
KEY = "sk-REAL-ANTHROPIC-STREAM-1"


def sse(*events):
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


def start(i=11):
    return (
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "m1",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": i, "output_tokens": 1},
            },
        },
    )


TEXT = sse(
    start(),
    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "HEL"}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "LO"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    (
        "message_delta",
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 4}},
    ),
    ("message_stop", {"type": "message_stop"}),
)
TOOL = sse(
    start(20),
    (
        "content_block_start",
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": "toolu_9", "name": "lookup", "input": {}},
        },
    ),
    (
        "content_block_delta",
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"q": '}},
    ),
    (
        "content_block_delta",
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '"cats"}'}},
    ),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    (
        "message_delta",
        {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 7}},
    ),
    ("message_stop", {"type": "message_stop"}),
)
ERROR = sse(
    start(5),
    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "partial"}}),
    ("error", {"type": "error", "error": {"type": "overloaded_error", "message": "UPSTREAM-SECRET-DETAIL"}}),
)


def build(body, *, status=200, max_bytes=100_000):
    seen: list[httpx.Request] = []
    failures: list[str] = []

    def handle(req):
        seen.append(req)
        return httpx.Response(status, content=body, headers={"content-type": "text/event-stream"})

    async def public(h, p):
        return ["93.184.216.34"]

    egress = EgressPolicy(
        allowed_hosts=[HOST],
        resolver=public,
        max_response_bytes=max_bytes,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(handle),
    )
    t = EgressTransport2(
        egress,
        auth_header="x-api-key",
        auth_value=KEY,
        static_headers={"anthropic-version": "2023-06-01"},
        on_failure=failures.append,
    )
    sdk = AsyncAnthropic(
        api_key="managed-by-transport",
        base_url=f"https://{HOST}",
        http_client=httpx2.AsyncClient(transport=t, timeout=3),
        max_retries=0,
        timeout=3,
    )
    agent = Agent(client=AnthropicClient(model="m1", anthropic_client=sdk), instructions="x", default_options={"max_tokens": 100})
    return agent, seen, failures


async def test_text_streams_in_order_with_usage_and_the_configured_credentials():
    agent, seen, failures = build(TEXT)
    stream = agent.run("hello", stream=True)
    text_chunks = [u.text async for u in stream if u.text]
    final = await stream.get_final_response()
    assert text_chunks == ["HEL", "LO"] and final.text == "HELLO"  # incremental, in order, assembled
    assert dict(final.usage_details) == {
        "input_token_count": 11,
        "output_token_count": 4,
    }  # input from message_start + output from message_delta
    req = seen[0]
    assert json.loads(req.content)["stream"] is True and req.url.path == "/v1/messages"
    assert (
        req.headers["x-api-key"] == KEY
        and "authorization" not in req.headers
        and "managed-by-transport" not in str(dict(req.headers))
    )
    assert failures == []


async def test_a_streamed_tool_call_arrives_as_name_then_argument_fragments_and_reassembles():
    agent, _, _ = build(TOOL)
    stream = agent.run("hello", stream=True)
    parts = [c for u in [x async for x in stream] for c in u.contents if c.type == "function_call"]
    assert parts[0].name == "lookup" and "".join(str(p.arguments) for p in parts[1:]) == '{"q": "cats"}'
    final = await stream.get_final_response()
    assert [c.name for m in final.messages for c in m.contents if c.type == "function_call"][0] == "lookup"
    assert dict(final.usage_details) == {"input_token_count": 20, "output_token_count": 7}


async def test_the_egress_size_limit_applies_to_streams_too():
    agent, _, failures = build(TEXT, max_bytes=100)
    with pytest.raises(Exception):  # noqa: B017, PT011 - the SDK wraps the transport error; the code is what matters
        stream = agent.run("hello", stream=True)
        _ = [u async for u in stream]
    assert failures == ["llm.response_too_large"]  # a stream cannot bypass the byte cap


async def test_a_non_2xx_stream_start_maps_to_a_stable_code():
    agent, _, failures = build(
        b'{"type":"error","error":{"type":"rate_limit_error","message":"UPSTREAM-SECRET-DETAIL"}}', status=429
    )
    with pytest.raises(Exception):  # noqa: B017, PT011
        _ = [u async for u in agent.run("hello", stream=True)]
    assert failures == ["llm.rate_limited"]


SECRET = "UPSTREAM-SECRET-DETAIL"


def chain(exc: BaseException) -> str:
    """Everything an exception (and its causes/contexts) would ever print."""
    out, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        out.append(f"{type(exc).__name__}: {exc} | {exc!r}")
        exc = exc.__cause__ or exc.__context__
    return "\n".join(out)


@pytest.mark.parametrize(
    "etype,code",
    [
        ("overloaded_error", "llm.upstream_error"),
        ("api_error", "llm.upstream_error"),
        ("rate_limit_error", "llm.rate_limited"),
        ("authentication_error", "llm.auth_failed"),
        ("permission_error", "llm.auth_failed"),
        ("invalid_request_error", "llm.bad_request"),
        ("not_found_error", "llm.not_found"),
        ("timeout_error", "llm.timeout"),
        ("a_type_we_have_never_seen", "llm.upstream_error"),
    ],
)
async def test_REGRESSION_an_in_band_stream_error_gets_a_stable_code_and_no_upstream_text(etype, code):
    """Was a leak: HTTP 200 + an `error` event raised with the upstream message and recorded NO code. Now mapped and scrubbed."""
    body = sse(
        start(5),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "partial"}}),
        ("error", {"type": "error", "error": {"type": etype, "message": f"{SECRET} {KEY}"}}),
    )
    agent, seen, failures = build(body)
    with pytest.raises(Exception) as e:  # noqa: PT011
        _ = [u async for u in agent.run("hello", stream=True)]
    text_ = chain(e.value)
    assert SECRET not in text_ and KEY not in text_  # not in str, repr, cause or context
    assert failures == [code]  # exactly one stable code, the right one
    assert len(seen) == 1  # and the failed stream was NOT retried


async def test_REGRESSION_non_2xx_bodies_are_scrubbed_too_and_never_retried():
    for status, code in (
        (400, "llm.bad_request"),
        (401, "llm.auth_failed"),
        (403, "llm.auth_failed"),
        (429, "llm.rate_limited"),
        (500, "llm.upstream_error"),
        (529, "llm.upstream_error"),
    ):
        body = json.dumps({"type": "error", "error": {"type": "api_error", "message": f"{SECRET} {KEY}"}}).encode()
        agent, seen, failures = build(body, status=status)
        with pytest.raises(Exception) as e:  # noqa: PT011
            _ = [u async for u in agent.run("hello", stream=True)]
        assert SECRET not in chain(e.value) and KEY not in chain(e.value), status
        assert failures == [code] and len(seen) == 1, status  # one attempt: no SDK/MAF retry on any status


async def test_a_rate_limit_with_retry_after_is_not_retried_by_the_client():
    seen: list[httpx.Request] = []

    def handle(req):
        seen.append(req)
        return httpx.Response(
            429, json={"type": "error", "error": {"type": "rate_limit_error", "message": SECRET}}, headers={"retry-after": "1"}
        )

    async def public(h, p):
        return ["93.184.216.34"]

    failures: list[str] = []
    egress = EgressPolicy(
        allowed_hosts=[HOST],
        resolver=public,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(handle),
    )
    t = EgressTransport2(
        egress,
        auth_header="x-api-key",
        auth_value=KEY,
        static_headers={"anthropic-version": "2023-06-01"},
        on_failure=failures.append,
    )
    sdk = AsyncAnthropic(
        api_key="managed-by-transport",
        base_url=f"https://{HOST}",
        http_client=httpx2.AsyncClient(transport=t, timeout=3),
        max_retries=0,
        timeout=3,
    )
    agent = Agent(client=AnthropicClient(model="m1", anthropic_client=sdk), instructions="x", default_options={"max_tokens": 100})
    with pytest.raises(Exception):  # noqa: B017, PT011
        await agent.run("hello")
    assert len(seen) == 1 and failures == ["llm.rate_limited"]  # the SDK's own retry-on-429 is OFF


async def test_REGRESSION_cancelling_a_stream_raises_cancelled_makes_one_request_and_records_no_failure():
    import asyncio

    started, torn_down, requests = asyncio.Event(), [], []

    async def hang(req):
        requests.append(req)
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            torn_down.append(True)
            raise

    async def public(h, p):
        return ["93.184.216.34"]

    failures: list[str] = []
    egress = EgressPolicy(
        allowed_hosts=[HOST],
        resolver=public,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=30,
        transport=httpx.MockTransport(hang),
    )
    t = EgressTransport2(
        egress,
        auth_header="x-api-key",
        auth_value=KEY,
        static_headers={"anthropic-version": "2023-06-01"},
        on_failure=failures.append,
    )
    sdk = AsyncAnthropic(
        api_key="managed-by-transport",
        base_url=f"https://{HOST}",
        http_client=httpx2.AsyncClient(transport=t, timeout=30),
        max_retries=0,
        timeout=30,
    )
    agent = Agent(client=AnthropicClient(model="m1", anthropic_client=sdk), instructions="x", default_options={"max_tokens": 100})

    async def consume():
        return [u async for u in agent.run("hello", stream=True)]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):  # cancellation is NOT converted into an error
        await task
    await asyncio.sleep(0.1)  # give any (wrong) retry the chance to happen
    assert torn_down == [True] and len(requests) == 1  # torn down, never retried
    assert failures == []  # a cancel is not a provider failure


async def test_a_stream_that_never_answers_times_out_with_one_attempt_and_a_stable_code():
    import asyncio

    requests: list[httpx.Request] = []

    async def hang(req):
        requests.append(req)
        await asyncio.sleep(3600)

    async def public(h, p):
        return ["93.184.216.34"]

    failures: list[str] = []
    egress = EgressPolicy(
        allowed_hosts=[HOST],
        resolver=public,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=0.4,
        transport=httpx.MockTransport(hang),
    )
    t = EgressTransport2(
        egress,
        auth_header="x-api-key",
        auth_value=KEY,
        static_headers={"anthropic-version": "2023-06-01"},
        on_failure=failures.append,
    )
    sdk = AsyncAnthropic(
        api_key="managed-by-transport",
        base_url=f"https://{HOST}",
        http_client=httpx2.AsyncClient(transport=t, timeout=5),
        max_retries=0,
        timeout=5,
    )
    agent = Agent(client=AnthropicClient(model="m1", anthropic_client=sdk), instructions="x", default_options={"max_tokens": 100})
    with pytest.raises(Exception):  # noqa: B017, PT011
        _ = [u async for u in agent.run("hello", stream=True)]
    assert failures == ["llm.timeout"] and len(requests) == 1


async def test_text_that_resembles_an_error_inside_a_normal_stream_is_not_treated_as_one():
    body = sse(
        start(),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": 'event: error\ndata: {"type":"error"}'},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 4}},
        ),
        ("message_stop", {"type": "message_stop"}),
    )
    agent, _, failures = build(body)
    stream = agent.run("hello", stream=True)
    _ = [u async for u in stream]
    assert (await stream.get_final_response()).text == 'event: error\ndata: {"type":"error"}' and failures == []
