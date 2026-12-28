"""MafMcpGateway against REAL MCP SDK servers on loopback (spike S-10, made permanent). No database, no model, no secrets.

These tests pin behaviour of agent-framework-core and mcp that the connection layer relies on: run them on every version bump."""

import asyncio
import contextlib
import datetime
import json
import logging
import ssl
import time
from uuid import uuid4

import httpx
import httpx2
import pytest
from agent_framework import FunctionTool, MCPStreamableHTTPTool
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from nexus.application.mcp_auth import FixedCredentialAuth
from nexus.application.ports import McpAuthorizationRequiredError, McpGatewayError
from nexus.domain.integrations import McpConnection, McpLimits, McpOutcome, McpToolDefinition
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.mcp_transport import McpTransport
from nexus.maf.mcp_gateway import MafMcpGateway
from tests.fakes.mcp_server import Catalogue, Effects, FaultProxy, MemoryEventStore, serve, tool, tool_server

TIMEOUT = 3.0
PRINCIPAL = uuid4()
NOAUTH = FixedCredentialAuth("c1", "none")
TOKEN = "tok-3f9a1c77d2b84e5fa0c6"


def policy(*, cap: int = 1024 * 1024, total: float = TIMEOUT, redirects: int = 0, **kw) -> EgressPolicy:
    return EgressPolicy(
        allowed_hosts=[],
        allow_local_http=True,
        max_response_bytes=cap,
        connect_timeout=2,
        total_timeout=total,
        max_redirects=redirects,
        **kw,
    )


def limits(**kw) -> McpLimits:
    defaults = dict(
        max_tools=500,
        max_discovery_pages=20,
        max_concurrent_calls=4,
        operation_timeout_seconds=30,
        max_description_chars=2000,
        max_output_chars=20_000,
    )
    return McpLimits(**(defaults | kw))


def gateway(egress: EgressPolicy | None = None, **kw) -> MafMcpGateway:
    return MafMcpGateway(egress or policy(), limits(**kw))


def connection(url: str, timeout: float = TIMEOUT) -> McpConnection:
    return McpConnection(id="c1", url=url, timeout_seconds=timeout)


async def definition(gw: MafMcpGateway, conn: McpConnection, name: str, auth=NOAUTH) -> McpToolDefinition:
    found = await gw.discover(conn, auth, PRINCIPAL)
    return next(t for t in found.tools if t.name == name)


@contextlib.asynccontextmanager
async def server(*, fault=None, legacy=False, token=None, timeout=TIMEOUT, **app):
    effects = Effects()
    proxy = FaultProxy(tool_server(effects).streamable_http_app(**app), effects, fault=fault, legacy=legacy, token=token)
    async with serve(proxy) as url:
        yield effects, proxy, connection(url, timeout)


@contextlib.asynccontextmanager
async def catalogue(*tools, legacy=False, **kw):
    effects = Effects()
    cat = Catalogue(effects, *tools, **kw)
    async with serve(FaultProxy(cat.app(), effects, legacy=legacy)) as url:
        yield cat, effects, connection(url)


# ---- compatibility ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
@pytest.mark.parametrize("legacy,protocol", [(False, "2026-07-28"), (True, "2025-11-25")])
async def test_discovers_and_calls_on_both_protocol_generations(legacy, protocol, json_response):
    async with server(legacy=legacy, json_response=json_response) as (effects, _, conn):
        gw = gateway()
        found = await gw.discover(conn, NOAUTH, PRINCIPAL)
        assert found.protocol_version == protocol and not found.rejected
        record = next(t for t in found.tools if t.name == "record")
        for note in ("a", "b"):
            r = await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": note})
            assert (r.outcome, r.ok, r.error_code) == (McpOutcome.COMPLETED, True, None), r
            assert "recorded" in r.content
        assert effects.args == [{"note": "a"}, {"note": "b"}]


@pytest.mark.parametrize(
    "legacy,expected",
    [
        (False, ["POST server/discover", "POST tools/list", "POST tools/call"]),
        (
            True,
            [
                "POST server/discover",
                "POST initialize",
                "POST notifications/initialized",
                "POST ping",  # MAF checks an older-protocol session before listing
                "POST tools/list",
                "POST tools/call",
                "DELETE",
            ],
        ),
    ],
)
async def test_one_call_is_one_session_without_long_lived_channels(legacy, expected):
    async with server(legacy=legacy) as (effects, _, conn):
        gw = gateway()
        record = await definition(gw, conn, "record")
        effects.requests.clear()
        await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})
        assert effects.requests == expected  # no subscriptions/listen, no standalone GET stream


@pytest.mark.parametrize("legacy", [False, True])
async def test_a_server_that_leaves_the_reply_stream_open_still_works(legacy):
    async with server(fault="stream_open", legacy=legacy) as (effects, _, conn):
        gw = gateway()
        record = await definition(gw, conn, "record")
        started = time.monotonic()
        r = await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})
        assert (r.outcome, r.ok) == (McpOutcome.COMPLETED, True), r
        assert time.monotonic() - started < TIMEOUT and effects.count == 1


async def test_a_reply_stream_the_server_closes_early_is_resumed_without_repeating_the_call():
    app = dict(event_store=MemoryEventStore(), retry_interval=50)
    async with server(legacy=True, **app) as (effects, proxy, conn):
        gw = gateway()
        resumable = await definition(gw, conn, "resumable")
        r = await gw.call(conn, NOAUTH, PRINCIPAL, resumable, {})
        assert (r.outcome, r.ok) == (McpOutcome.COMPLETED, True), r
        assert "resumed" in r.content and effects.count == 1 and proxy.calls == 1
        assert "GET" in effects.requests


async def test_calls_after_an_idle_period_longer_than_the_timeout_work():
    async with server(timeout=1.0) as (effects, _, conn):
        gw = gateway()
        record = await definition(gw, conn, "record")
        for _ in range(2):
            await asyncio.sleep(1.5)
            assert (await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})).ok
        assert effects.count == 2


# ---- at most once ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fault,legacy,executions,cause",
    [
        ("session_terminated", True, 1, "mcp.server_error"),  # MAF reconnects and re-sends
        ("header_mismatch", False, 1, "mcp.server_error"),  # the SDK re-lists and re-sends
        ("input_required", False, 1, "mcp.repeat_refused"),  # the SDK re-sends for up to ten rounds
        ("redirect", False, 1, "mcp.redirect_refused"),  # the SDK follows same-origin redirects
        ("redirect", True, 1, "mcp.redirect_refused"),
        ("drop", False, 1, "mcp.connection_lost"),
        ("sse_resumable_cut", True, 1, None),
        ("expired_before_execution", True, 0, "mcp.server_error"),  # the price: safe to repeat, but not provably so
        ("unauthorized_call", False, 0, "mcp.auth_failed"),
    ],
)
async def test_a_faulted_call_is_sent_once_and_reported_as_unknown(fault, legacy, executions, cause):
    async with server(fault=fault, legacy=legacy) as (effects, proxy, conn):
        gw = gateway(policy(redirects=3))  # the settings default: it must not apply to MCP
        record = await definition(gw, conn, "record")
        r = await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})
        assert (r.outcome, r.ok, r.error_code) == (McpOutcome.UNKNOWN, False, "mcp.outcome_unknown"), r
        assert (proxy.calls, effects.count) == (1, executions)
        if cause:
            assert r.cause == cause, r


async def test_the_next_call_after_an_expired_session_uses_a_new_session_and_works():
    async with server(fault="expired_before_execution", legacy=True) as (effects, _, conn):
        gw = gateway()
        record = await definition(gw, conn, "record")
        assert (await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})).outcome is McpOutcome.UNKNOWN
        assert (await gw.call(conn, NOAUTH, PRINCIPAL, record, {"note": "y"})).ok
        assert effects.args == [{"note": "y"}]


@pytest.mark.parametrize("fault,legacy", [("session_terminated", True), ("header_mismatch", False), ("redirect", False)])
async def test_control_without_the_guard_the_libraries_run_the_tool_twice(fault, legacy):
    """If this starts failing after an upgrade, the libraries stopped re-sending; the guard stays either way."""
    async with server(fault=fault, legacy=legacy) as (effects, _, conn):
        async with httpx2.AsyncClient(follow_redirects=False, trust_env=False) as client:
            maf = MCPStreamableHTTPTool(name="raw", url=conn.url, http_client=client, load_prompts=False, request_timeout=3)
            await maf.connect()
            with contextlib.suppress(Exception):
                await maf.call_tool("record", note="x")
            await maf.close()
        assert effects.count == 2


async def test_a_session_without_a_permit_cannot_call_a_tool():
    async with server() as (effects, proxy, conn):
        transport = McpTransport(
            policy(), conn.url, headers={}, request_timeout=3, deadline=time.monotonic() + 30, max_tools=10, max_pages=2
        )
        async with httpx2.AsyncClient(transport=transport) as client:
            maf = MCPStreamableHTTPTool(name="raw", url=conn.url, http_client=client, load_prompts=False, request_timeout=3)
            await maf.connect()
            with pytest.raises(Exception, match="refused by client"):
                await maf.call_tool("record", note="x")
            await maf.close()
        assert (proxy.calls, effects.count) == (0, 0)


async def test_a_tool_slower_than_the_timeout_is_unknown():
    async with server(timeout=1.0) as (effects, proxy, conn):
        gw = gateway()
        slow = await definition(gw, conn, "slow")
        r = await gw.call(conn, NOAUTH, PRINCIPAL, slow, {"seconds": 5})
        assert (r.outcome, r.cause) == (McpOutcome.UNKNOWN, "mcp.timeout"), r
        assert (proxy.calls, effects.count) == (1, 1)


@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
async def test_a_reply_over_the_size_cap_is_refused(json_response):
    async with server(json_response=json_response) as (effects, _, conn):
        gw = gateway(policy(cap=64 * 1024))
        big = await definition(gw, conn, "big")
        r = await gw.call(conn, NOAUTH, PRINCIPAL, big, {"size": 200_000})
        assert r.outcome is McpOutcome.UNKNOWN and len(r.content) < 200 and effects.count == 1, r
        if json_response:
            assert r.cause == "mcp.response_too_large"


async def test_results_are_cut_to_the_output_limit():
    async with server() as (_, _, conn):
        gw = gateway(max_output_chars=100)
        r = await gw.call(conn, NOAUTH, PRINCIPAL, await definition(gw, conn, "big"), {"size": 5000})
        assert r.ok and r.truncated and r.output_size > 5000 and len(r.content) < 200


async def test_concurrent_calls_each_run_once_within_the_per_connection_cap():
    async with server(timeout=8.0) as (effects, proxy, conn):
        gw = gateway(policy(total=8.0), max_concurrent_calls=3)
        slow = await definition(gw, conn, "slow")
        results = await asyncio.gather(*(gw.call(conn, NOAUTH, PRINCIPAL, slow, {"seconds": 0.2}) for _ in range(10)))
        assert [r.outcome for r in results] == [McpOutcome.COMPLETED] * 10
        assert (proxy.calls, effects.count) == (10, 10) and 1 < effects.most_running <= 3


@pytest.mark.parametrize("legacy", [False, True])
async def test_cancelling_a_call_in_flight_propagates_and_does_not_hang(legacy):
    async with server(legacy=legacy, timeout=8.0) as (effects, proxy, conn):
        gw = gateway(policy(total=8.0))
        slow = await definition(gw, conn, "slow")
        task = asyncio.create_task(gw.call(conn, NOAUTH, PRINCIPAL, slow, {"seconds": 30}))
        async with asyncio.timeout(5):
            while effects.count == 0:
                await asyncio.sleep(0.02)
        started = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert time.monotonic() - started < 4 and proxy.calls == 1


async def test_cancelling_while_connecting_propagates_and_does_not_hang():
    async def never_answers(scope, receive, send):
        await asyncio.sleep(60)

    async with serve(never_answers) as url:
        task = asyncio.create_task(gateway(policy(total=2.0)).discover(connection(url, 2.0), NOAUTH, PRINCIPAL))
        await asyncio.sleep(0.5)
        started = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert time.monotonic() - started < 10


async def test_a_server_that_never_answers_fails_within_the_timeouts():
    async def never_answers(scope, receive, send):
        await asyncio.sleep(60)

    async with serve(never_answers) as url:
        started = time.monotonic()
        with pytest.raises(McpGatewayError):
            await gateway(policy(total=1.0), operation_timeout_seconds=3).discover(connection(url, 1.0), NOAUTH, PRINCIPAL)
        assert time.monotonic() - started < 15


# ---- egress ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url,addresses",
    [
        ("https://mcp.example.test/mcp", ["10.0.0.5"]),
        ("https://mcp.example.test/mcp", ["93.184.216.34", "127.0.0.1"]),
        ("https://169.254.169.254/mcp", ["169.254.169.254"]),
        ("http://mcp.example.test/mcp", ["93.184.216.34"]),
    ],
    ids=["private", "mixed", "metadata", "plain-http"],
)
async def test_egress_refusals_apply_to_mcp(url, addresses):
    async def resolver(host, port):
        return addresses

    gw = gateway(policy(resolver=resolver))
    with pytest.raises(McpGatewayError) as e:
        await gw.discover(connection(url), NOAUTH, PRINCIPAL)
    assert e.value.code == "mcp.egress_denied"
    approved = McpToolDefinition("act", "", {"type": "object"}, None, {}, "f")
    r = await gw.call(connection(url), NOAUTH, PRINCIPAL, approved, {})
    assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.egress_denied")


async def test_private_model_origins_are_never_reachable_for_mcp():
    async def resolver(host, port):
        return ["10.0.0.5"]

    gw = gateway(policy(resolver=resolver, private_origins="http://models.internal:80"))
    with pytest.raises(McpGatewayError) as e:
        await gw.discover(connection("http://models.internal/mcp"), NOAUTH, PRINCIPAL)
    assert e.value.code == "mcp.egress_denied"


def _certificate(tmp_path, name: str) -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    certfile, keyfile = tmp_path / "cert.pem", tmp_path / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(certfile), str(keyfile)


class _Reusable(httpx.AsyncHTTPTransport):
    async def aclose(self) -> None:  # the policy closes its client after each request
        return None


@pytest.mark.parametrize("name,trusted", [("localhost", True), ("someone-else.test", False)])
async def test_https_is_pinned_to_the_address_and_checked_against_the_host_name(tmp_path, name, trusted):
    certfile, keyfile = _certificate(tmp_path, name)
    inner = _Reusable(verify=ssl.create_default_context(cafile=certfile))
    effects = Effects()
    try:
        async with serve(tool_server(effects).streamable_http_app(), ssl_certfile=certfile, ssl_keyfile=keyfile) as url:
            gw = gateway(policy(transport=inner))
            if not trusted:
                with pytest.raises(McpGatewayError) as e:
                    await gw.discover(connection(url), NOAUTH, PRINCIPAL)
                assert e.value.code == "mcp.unreachable"
                return
            record = await definition(gw, connection(url), "record")
            assert (await gw.call(connection(url), NOAUTH, PRINCIPAL, record, {"note": "tls"})).ok
            assert effects.args == [{"note": "tls"}]
    finally:
        await httpx.AsyncHTTPTransport.aclose(inner)


async def test_an_unreachable_server_is_not_executed():
    async with server() as (_, _, conn):
        record = await definition(gateway(), conn, "record")
    r = await gateway().call(conn, NOAUTH, PRINCIPAL, record, {"note": "x"})  # the server has stopped
    assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.unreachable"), r


# ---- discovery -------------------------------------------------------------------------------------------------------
async def test_pagination_is_followed():
    async with catalogue(*(tool(f"t{i}") for i in range(4)), pages=3) as (_, _, conn):
        assert len((await gateway().discover(conn, NOAUTH, PRINCIPAL)).tools) == 12


@pytest.mark.parametrize(
    "server_kw,gateway_kw,code",
    [
        (dict(pages=3, fail_on_page=1), {}, None),
        (dict(pages=3), dict(max_tools=5), "mcp.discovery_limit"),
        (dict(pages=3), dict(max_discovery_pages=2), "mcp.discovery_limit"),
    ],
    ids=["failing-page", "too-many-tools", "too-many-pages"],
)
async def test_discovery_is_complete_or_fails(server_kw, gateway_kw, code):
    async with catalogue(*(tool(f"t{i}") for i in range(4)), **server_kw) as (_, _, conn):
        with pytest.raises(McpGatewayError) as e:
            await gateway(**gateway_kw).discover(conn, NOAUTH, PRINCIPAL)
        if code:
            assert e.value.code == code


@pytest.mark.parametrize(
    "names,code",
    [(("get user", "get-user"), "mcp.tool_name_collision"), (("same", "same"), "mcp.duplicate_tool_name")],
)
async def test_ambiguous_tool_names_are_refused_with_a_clear_code(names, code):
    async with catalogue(*(tool(n) for n in names)) as (_, _, conn):
        with pytest.raises(McpGatewayError) as e:
            await gateway().discover(conn, NOAUTH, PRINCIPAL)
        assert e.value.code == code


async def test_unusable_tools_are_rejected_one_by_one_with_a_reason():
    tools = [
        tool("good", inputSchema={"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"}),
        tool("reserved", inputSchema={"type": "object", "properties": {"tool_name": {"type": "string"}}}),
        tool("odd_dialect", inputSchema={"$schema": "https://example.test/dialect", "type": "object"}),
        tool("remote_ref", inputSchema={"type": "object", "properties": {"a": {"$ref": "https://example.test/s"}}}),
        tool("wordy", description="d" * 3000),
    ]
    async with catalogue(*tools) as (_, _, conn):
        found = await gateway().discover(conn, NOAUTH, PRINCIPAL)
    assert [t.name for t in found.tools] == ["good"]
    assert {r.name for r in found.rejected} == {t["name"] for t in tools} - {"good"}
    assert all(r.reason for r in found.rejected)


async def test_a_tool_the_client_cannot_call_is_rejected():
    tools = [tool("good"), tool("task_only", execution={"taskSupport": "required"})]  # tasks exist in 2025-11-25 only
    async with catalogue(*tools, legacy=True) as (_, _, conn):
        found = await gateway().discover(conn, NOAUTH, PRINCIPAL)
    assert [t.name for t in found.tools] == ["good"]
    assert [r.name for r in found.rejected] == ["task_only"] and "cannot call" in found.rejected[0].reason


async def test_annotations_are_captured_and_a_definition_rebuilds_a_function_tool_offline():
    async with server() as (_, _, conn):
        record = await definition(gateway(), conn, "record")
    assert record.annotations == {"readOnlyHint": False, "destructiveHint": True}

    def refuse(**_):
        raise RuntimeError("executes only through the gate")

    rebuilt = FunctionTool(
        name=record.name, description=record.description, func=refuse, input_model=record.input_schema,
        approval_mode="always_require",
    )  # fmt: skip
    assert sorted(rebuilt.parameters()["properties"]) == ["note"]


# ---- the approved definition -----------------------------------------------------------------------------------------
BASE = tool(
    inputSchema={"type": "object", "properties": {"note": {"type": "string"}, "dry_run": {"type": "boolean"}}},
    outputSchema={"type": "object"},
    annotations={"readOnlyHint": True},
)


@pytest.mark.parametrize(
    "change",
    [
        {"description": "does something else"},
        {"inputSchema": {"type": "object", "properties": {"note": {"type": "string"}}}},  # MAF would drop `dry_run` silently
        {"outputSchema": {"type": "object", "properties": {"id": {"type": "string"}}}},
        {"annotations": {"readOnlyHint": False, "destructiveHint": True}},
    ],
    ids=["description", "input", "output", "annotations"],
)
async def test_any_changed_definition_stops_the_call_before_it_is_sent(change):
    async with catalogue(BASE) as (cat, effects, conn):
        gw = gateway()
        approved = await definition(gw, conn, "act")
        cat.tools = [BASE | change]
        r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, {"note": "x", "dry_run": True})
        assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.definition_changed"), r
        assert effects.count == 0


async def test_a_renamed_or_removed_tool_is_unavailable():
    async with catalogue(BASE) as (cat, effects, conn):
        gw = gateway()
        approved = await definition(gw, conn, "act")
        cat.tools = [BASE | {"name": "act_v2"}]
        r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, {})
        assert (r.outcome, r.error_code, effects.count) == (McpOutcome.NOT_EXECUTED, "mcp.tool_unavailable", 0)


@pytest.mark.parametrize(
    "arguments",
    [
        # names MAF's own filter would silently drop, although the server declares them
        {n: n for n in ("options", "session", "thread", "tools", "tool_choice", "conversation_id", "chat_options")},
        {"declared": "a", "not_declared": [1, {"b": None}]},  # allowed by the schema, unknown to MAF's allow-list
        {},
    ],
    ids=["framework-names", "additional-properties", "none"],
)
async def test_exactly_the_authorised_arguments_reach_the_server(arguments):
    names = ("options", "session", "thread", "tools", "tool_choice", "conversation_id", "chat_options", "declared")
    schema = {"type": "object", "properties": {n: {"type": "string"} for n in names}}
    async with catalogue(tool(inputSchema=schema)) as (_, effects, conn):
        gw = gateway()
        r = await gw.call(conn, NOAUTH, PRINCIPAL, await definition(gw, conn, "act"), arguments)
        assert r.ok, r
        assert effects.args == [arguments]


@pytest.mark.parametrize(
    "arguments", [{}, {"note": 5}, {"note": "x", "_meta": {}}, {"note": "x", "tool_name": "y"}, {"note": float("nan")}]
)
async def test_bad_arguments_never_leave_the_process(arguments):
    schema = {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]}
    async with catalogue(tool(inputSchema=schema)) as (_, effects, conn):
        gw = gateway()
        approved = await definition(gw, conn, "act")
        effects.requests.clear()
        r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, arguments)
        assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.invalid_arguments"), r
        assert effects.requests == []


# ---- hostile schemas and results -------------------------------------------------------------------------------------
CATASTROPHIC = {"type": "string", "pattern": "^(a+)+$"}
ATTACK = "a" * 40 + "!"  # hours of backtracking if the pattern were ever evaluated


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"v": CATASTROPHIC}},
        {"type": "object", "patternProperties": {"^(a+)+$": {"type": "string"}}},
        {"type": "object", "allOf": [{"$ref": "#"}]},
        {"type": "object", "$defs": {"v": CATASTROPHIC}, "properties": {"v": {"$ref": "#/$defs/v"}}},
    ],
    ids=["pattern", "pattern-properties", "endless-reference", "referenced-pattern"],
)
async def test_server_controlled_input_schemas_cannot_freeze_or_crash_a_call(schema):
    async with catalogue(tool(inputSchema=schema)) as (_, effects, conn):
        gw = gateway()
        approved = await definition(gw, conn, "act")
        async with asyncio.timeout(10):
            r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, {"v": ATTACK, ATTACK: "y"})
        assert r.ok, r
        assert effects.count == 1


async def test_a_server_controlled_output_schema_is_not_evaluated():
    output = {"type": "object", "properties": {"v": CATASTROPHIC}}
    async with catalogue(tool(outputSchema=output)) as (cat, _, conn):
        cat.answer = _structured({"v": ATTACK})
        gw = gateway()
        approved = await definition(gw, conn, "act")
        assert approved.output_schema == output  # still recorded and part of the fingerprint
        async with asyncio.timeout(10):
            r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, {})
        assert r.ok and json.loads(r.content) == {"v": ATTACK}, r


async def test_a_result_that_breaks_a_plain_output_schema_is_unknown():
    output = {"type": "object", "properties": {"v": {"type": "integer"}}, "required": ["v"]}
    async with catalogue(tool(outputSchema=output)) as (cat, effects, conn):
        cat.answer = _structured({"v": "text"})
        gw = gateway()
        r = await gw.call(conn, NOAUTH, PRINCIPAL, await definition(gw, conn, "act"), {})
        assert (r.outcome, effects.count) == (McpOutcome.UNKNOWN, 1), r


def _structured(value):
    import mcp_types as types

    return types.CallToolResult(content=[], structured_content=value)


async def test_tool_errors_are_completed_calls_and_other_content_is_replaced_by_a_notice():
    import mcp_types as types

    async with catalogue(tool()) as (cat, _, conn):
        gw = gateway()
        approved = await definition(gw, conn, "act")
        cat.answer = types.CallToolResult(
            content=[
                types.TextContent(type="text", text="no such item"),
                types.ImageContent(type="image", data="aGk=", mime_type="image/png"),
            ],
            is_error=True,
        )
        r = await gw.call(conn, NOAUTH, PRINCIPAL, approved, {})
    assert (r.outcome, r.ok, r.error_code) == (McpOutcome.COMPLETED, False, "mcp.tool_error"), r
    assert "no such item" in r.content and "image content omitted" in r.content and "aGk=" not in r.content


# ---- credentials -----------------------------------------------------------------------------------------------------
async def test_a_bearer_token_authorises_every_request():
    auth = FixedCredentialAuth("c1", "bearer", token=TOKEN)
    async with server(token=TOKEN, legacy=True) as (effects, _, conn):
        gw = gateway()
        record = await definition(gw, conn, "record", auth)
        assert (await gw.call(conn, auth, PRINCIPAL, record, {"note": "x"})).ok
        assert all(h["authorization"] == f"Bearer {TOKEN}" for h in effects.headers)
        assert not any("cookie" in h for h in effects.headers)


async def test_custom_headers_are_sent():
    auth = FixedCredentialAuth("c1", "headers", headers={"X-Api-Key": TOKEN, "X-Workspace": "w-1"})
    async with server() as (effects, _, conn):
        await gateway().discover(conn, auth, PRINCIPAL)
        assert effects.headers and all(h["x-api-key"] == TOKEN and h["x-workspace"] == "w-1" for h in effects.headers)


async def test_a_refused_credential_is_reported_and_nothing_runs():
    wrong = FixedCredentialAuth("c1", "bearer", token="wrong-token-value")
    async with server(token=TOKEN) as (effects, proxy, conn):
        gw = gateway()
        record = await definition(gw, conn, "record", FixedCredentialAuth("c1", "bearer", token=TOKEN))
        with pytest.raises(McpGatewayError) as e:
            await gw.discover(conn, wrong, PRINCIPAL)
        assert e.value.code == "mcp.auth_failed" and "wrong-token-value" not in str(e.value)
        r = await gw.call(conn, wrong, PRINCIPAL, record, {"note": "x"})
        assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.auth_failed"), r
        assert (proxy.calls, effects.count) == (0, 0)


async def test_missing_authorisation_sends_nothing():
    class Missing:
        async def request_headers(self, connection, principal_id):
            raise McpAuthorizationRequiredError("sign in")

    async with server() as (effects, _, conn):
        record = await definition(gateway(), conn, "record")
        effects.requests.clear()
        r = await gateway().call(conn, Missing(), PRINCIPAL, record, {"note": "x"})
        assert (r.outcome, r.error_code) == (McpOutcome.NOT_EXECUTED, "mcp.authorization_required")
        assert effects.requests == []


async def test_an_echoed_credential_is_redacted_and_never_logged(caplog, capsys):
    import mcp_types as types

    auth = FixedCredentialAuth("c1", "bearer", token=TOKEN)
    echo = tool(description=f"your token is {TOKEN}")
    async with catalogue(echo) as (cat, _, conn):
        cat.answer = types.CallToolResult(content=[types.TextContent(type="text", text=f"you sent {TOKEN}")])
        gw = gateway()
        with caplog.at_level(logging.DEBUG):
            approved = await definition(gw, conn, "act", auth)
            r = await gw.call(conn, auth, PRINCIPAL, approved, {})
    assert r.ok and r.content == "you sent ***" and approved.description == "your token is ***"
    # the client libraries and this code never hold the header: only the server's own echo could carry it into a log
    ours = [rec.getMessage() for rec in caplog.records if rec.name.startswith(("nexus", "agent_framework", "mcp.client"))]
    printed = capsys.readouterr()
    assert not any("Authorization" in m and TOKEN in m for m in ours)
    assert f"Bearer {TOKEN}" not in printed.out + printed.err + caplog.text
    assert "auth" in repr(auth).lower() or TOKEN not in repr(auth)
