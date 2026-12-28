"""SPIKE S-10, throw-away. MAF's MCP client (agent-framework-core 1.26.0 + mcp 2.x) against EgressPolicy, and duplicate
execution of `tools/call`. No database, no LLM, no secrets, loopback only.

`mcp` is deliberately NOT in the project's lockfile yet, so run it from a separate environment that has the locked
packages plus `mcp` (see SPIKE_RESULTS.md, S-10):
    PYTHONPATH=src <env>/python spikes/s10_mcp/run.py
"""

import asyncio
import importlib.metadata as md
import logging
import sys
import time
from pathlib import Path

import httpx2
from agent_framework import FunctionTool, MCPStreamableHTTPTool

sys.path.insert(0, str(Path(__file__).parent))
from servers import Effects, FaultProxy, paged_server, serve, tool_server  # noqa: E402
from transport import AtMostOnce, BufferedTransport, Log, StreamingTransport, Ticket, ToolsOnly, ticket_var  # noqa: E402

from nexus.application.tool_executor import argument_problems  # noqa: E402
from nexus.domain.tools import validate_parameters_schema  # noqa: E402
from nexus.infrastructure.egress import EgressPolicy  # noqa: E402

REQUEST_TIMEOUT = 3
SCENARIO_LIMIT = 25
CAP = 1024 * 1024


def policy(*, redirects: int = 0, cap: int = CAP, resolver=None) -> EgressPolicy:
    kw = {"resolver": resolver} if resolver else {}
    return EgressPolicy(
        allowed_hosts=[],
        allow_local_http=True,
        max_response_bytes=cap,
        connect_timeout=2,
        total_timeout=REQUEST_TIMEOUT,
        max_redirects=redirects,
        **kw,
    ).for_tools()


def http_client(
    kind: str, log: Log, *, guard: bool = True, redirects: int = 0, cap: int = CAP, listen: bool = False
) -> httpx2.AsyncClient:
    if kind == "plain":
        transport = httpx2.AsyncHTTPTransport(trust_env=False)
    elif kind == "buffered":
        transport = BufferedTransport(policy(redirects=redirects, cap=cap), log)
    else:
        transport = StreamingTransport(policy(cap=cap), log, max_bytes=cap, timeout=REQUEST_TIMEOUT)
    if kind != "plain" and not listen:
        transport = ToolsOnly(transport)
    if guard:
        transport = AtMostOnce(transport)
    return httpx2.AsyncClient(transport=transport, follow_redirects=False, trust_env=False, timeout=REQUEST_TIMEOUT * 3)


def parse(result):
    ticket = ticket_var.get()
    if ticket is not None:
        ticket.result_seen = True
    return "\n".join(c.text for c in result.content if c.type == "text")


def maf_tool(url: str, client: httpx2.AsyncClient, **kw) -> MCPStreamableHTTPTool:
    return MCPStreamableHTTPTool(
        name="spike",
        url=url,
        http_client=client,
        load_prompts=False,
        request_timeout=REQUEST_TIMEOUT,
        parse_tool_results=parse,
        **kw,
    )


def short(e: BaseException) -> str:
    return f"{type(e).__name__}: {str(e).splitlines()[0][:110] if str(e) else ''}"


async def call(tool, name: str, **arguments) -> tuple[Ticket, str]:
    ticket = Ticket()
    token = ticket_var.set(ticket)
    try:
        return ticket, f"ok {str(await tool.call_tool(name, **arguments))[:40]!r}"
    except Exception as e:  # noqa: BLE001
        return ticket, short(e)
    finally:
        ticket_var.reset(token)


async def session(
    kind: str,
    *,
    name="record",
    arguments=None,
    fault=None,
    legacy=False,
    guard=True,
    json_response=False,
    redirects=0,
    cap=CAP,
    calls=1,
    listen=False,
    idle=0.0,
) -> dict:
    effects, log = Effects(), Log()
    app = FaultProxy(tool_server(effects).streamable_http_app(json_response=json_response), effects, fault=fault, legacy=legacy)
    out: dict = {"connected": False, "calls": [], "effects": 0}
    started = time.monotonic()
    try:
        async with (
            asyncio.timeout(SCENARIO_LIMIT),
            serve(app) as url,
            http_client(kind, log, guard=guard, redirects=redirects, cap=cap, listen=listen) as client,
        ):
            tool = maf_tool(url, client)
            try:
                await tool.connect()
                out["connected"] = True
                out["protocol"] = tool._connection.client.protocol_version
                for _ in range(calls):
                    await asyncio.sleep(idle)
                    ticket, text = await call(tool, name, **(arguments or {"note": "x"}))
                    out["calls"].append((text, ticket.outcome if guard else "n/a", ticket.forwarded, ticket.refused))
            finally:
                await tool.close()
    except BaseException as e:  # noqa: BLE001 - a spike reports whatever happens, hangs included
        out["error"] = short(e)
    out.update(
        received=app.received,
        effects=effects.count,
        seconds=round(time.monotonic() - started, 1),
        requests=log.requests,
        denials=sorted(set(log.denials)),
    )
    return out


def show(label: str, r: dict) -> None:
    calls = "; ".join(f"{t} -> {o} (sent {f}, refused {x})" for t, o, f, x in r["calls"])
    print(
        f"{label}\n    connected={r['connected']} protocol={r.get('protocol')} server_executions={r['effects']} "
        f"tools_call_requests_reaching_server={r.get('received', '-')} {r['seconds']}s"
    )
    if calls:
        print(f"    {calls}")
    if r["denials"]:
        print(f"    transport: {r['denials']}")
    if r.get("error"):
        print(f"    error: {r['error']}")


async def compatibility() -> None:
    print("\n== A. Transport compatibility with EgressPolicy (guard on, two calls each)")
    for kind, listen in (("buffered", True), ("streaming", True), ("buffered", False), ("streaming", False)):
        tag = f"[{kind}, long-lived channels {'allowed' if listen else 'suppressed'}]"
        kw = {"calls": 2, "listen": listen}
        show(f"{tag} 2026 protocol, SSE responses", await session(kind, **kw))
        show(f"{tag} 2026 protocol, JSON responses", await session(kind, json_response=True, **kw))
        show(f"{tag} 2025 handshake (session)", await session(kind, legacy=True, **kw))
        r = await session(kind, fault="stream_open", listen=listen)
        show(f"{tag} server answers, then keeps the SSE stream open", r)
        for legacy in (False, True):
            r = await session(kind, listen=listen, legacy=legacy)
            if r["connected"]:
                print(f"    one-call session requests ({r.get('protocol')}): {r['requests']}")
    for legacy in (False, True):
        r = await session("buffered", calls=2, legacy=legacy, idle=REQUEST_TIMEOUT + 2)
        show(f"[buffered, suppressed] idle {REQUEST_TIMEOUT + 2}s before each call ({'2025' if legacy else '2026'})", r)
        print(f"    requests: {r['requests']}")


async def duplicates() -> None:
    print("\n== B. How often does the server execute ONE tool call?")
    cases = [
        ("session lost after execution (2025)", {"fault": "session_terminated", "legacy": True}),
        ("header mismatch after execution (2026)", {"fault": "header_mismatch"}),
        ("input_required after execution (2026)", {"fault": "input_required"}),
        ("same-origin 307 after execution", {"fault": "redirect", "kind": "plain"}),
        ("connection dropped mid-answer", {"fault": "drop"}),
        ("resumable SSE stream cut (2025)", {"fault": "sse_resumable_cut", "legacy": True}),
        ("pooled session expired BEFORE execution (2025)", {"fault": "expired_before_execution", "legacy": True}),
        ("tool slower than the timeout", {"name": "slow", "arguments": {"seconds": REQUEST_TIMEOUT + 2}}),
    ]
    for label, kw in cases:
        for guard in (False, True):
            args = dict(kw)
            kind = args.pop("kind", "streaming")
            if guard and kind == "plain":
                kind = "streaming"
            show(f"{label} | guard {'ON' if guard else 'OFF'} ({kind})", await session(kind, guard=guard, **args))
    show(
        "307 followed INSIDE EgressPolicy.fetch (max_redirects=3, the settings default) | guard ON",
        await session("buffered", fault="redirect", redirects=3),
    )


async def security() -> None:
    print("\n== C. Egress controls through the transport")

    async def to(address):
        async def resolver(host, port):
            return address

        return resolver

    for label, url, answer in (
        ("name resolving to a private address", "https://mcp.example.test/mcp", ["10.0.0.5"]),
        ("mixed public + loopback answer", "https://mcp.example.test/mcp", ["93.184.216.34", "127.0.0.1"]),
        ("cloud metadata literal", "https://169.254.169.254/mcp", ["169.254.169.254"]),
        ("plain http to a public name", "http://mcp.example.test/mcp", ["93.184.216.34"]),
    ):
        log = Log()
        transport = StreamingTransport(policy(resolver=await to(answer)), log, max_bytes=CAP, timeout=REQUEST_TIMEOUT)
        async with httpx2.AsyncClient(transport=transport) as client:
            await client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        print(f"{label}: {log.denials}")
    for kind in ("buffered", "streaming"):
        show(f"[{kind}] reply over the 64 KiB cap", await session(kind, name="big", arguments={"size": 200_000}, cap=64 * 1024))
    show("tools/call with no ticket is refused", await no_ticket())


async def no_ticket() -> dict:
    effects, log = Effects(), Log()
    async with serve(tool_server(effects).streamable_http_app()) as url, http_client("streaming", log) as client:
        tool = maf_tool(url, client)
        await tool.connect()
        try:
            text = f"ok {await tool.call_tool('record', note='x')}"
        except Exception as e:  # noqa: BLE001
            text = short(e)
        await tool.close()
    return {"connected": True, "effects": effects.count, "seconds": 0, "calls": [(text, "-", 0, 0)], "denials": log.denials}


async def discover(server, **kw) -> tuple[list, str | None]:
    log = Log()
    try:
        async with (
            asyncio.timeout(SCENARIO_LIMIT),
            serve(server.streamable_http_app()) as url,
            http_client("streaming", log) as client,
        ):
            tool = maf_tool(url, client, **kw)
            try:
                await tool.connect()
                return list(tool.functions), None
            finally:
                await tool.close()
    except BaseException as e:  # noqa: BLE001
        return [], short(e)


async def discovery() -> None:
    print("\n== D. Discovery and persisted definitions")
    functions, error = await discover(paged_server(3, 4))
    print(f"3 pages of 4: {len(functions)} tools, error={error}")
    functions, error = await discover(paged_server(3, 4, fail_on_page=1))
    print(f"page 2 fails: {len(functions)} tools, error={error}")
    functions, error = await discover(paged_server(3, 4), max_discovery_items=5)
    print(f"12 tools, limit 5: {len(functions)} tools, error={error}")
    functions, error = await discover(paged_server(1, 0, names=["get user", "get-user"]))
    print(f"two names that normalise alike: {len(functions)} tools, error={error}")

    seen: dict = {}

    def capture(remote):
        seen[remote.name] = remote.annotations
        return "always_require"

    effects = Effects()
    functions, error = await discover(tool_server(effects), approval_mode=capture)
    record = next(f for f in functions if f.name == "record")
    persisted = {"name": record.name, "description": record.description, "schema": record.parameters()}
    print(f"captured: name={persisted['name']!r} schema={persisted['schema']}")
    print(f"annotations seen by the approval callback: {seen['record']}")
    for f in functions:
        validate_parameters_schema(f.parameters())
    print(f"all {len(functions)} discovered schemas pass the existing validate_parameters_schema")

    def refuse(**_):
        raise RuntimeError("executes only through the gate")

    offline = FunctionTool(
        name=persisted["name"],
        description=persisted["description"],
        func=refuse,
        input_model=persisted["schema"],
        approval_mode="always_require",
    )
    print(f"MAF FunctionTool rebuilt with the server stopped: {offline.name} {sorted(offline.parameters()['properties'])}")

    r = await session("streaming", arguments={"note": "x", "dry_run": True})
    effects = Effects()
    async with serve(tool_server(effects).streamable_http_app()) as url, http_client("streaming", Log()) as client:
        tool = maf_tool(url, client)
        await tool.connect()
        _, text = await call(tool, "record", note="x", dry_run=True)
        await tool.close()
    print(f"approved argument the live schema no longer declares: call result {text}; server received {effects.args}")
    assert r["effects"] == 1


async def concurrency() -> None:
    print("\n== E. One connected session shared by concurrent calls")
    effects, log = Effects(), Log()
    async with serve(tool_server(effects).streamable_http_app()) as url, http_client("streaming", log) as client:
        tool = maf_tool(url, client)
        await tool.connect()
        results = await asyncio.gather(*(call(tool, "record", note=str(i)) for i in range(10)))
        await tool.close()
    print(
        f"10 concurrent calls from separate tasks: executions={effects.count} "
        f"outcomes={sorted({t.outcome for t, _ in results})} sent={sorted({t.forwarded for t, _ in results})}"
    )


def schema_cost() -> None:
    print("\n== F. A server-supplied regular expression in a schema")
    schema = {"type": "object", "properties": {"v": {"type": "string", "pattern": "^(a+)+$"}}}
    validate_parameters_schema(schema)
    print("accepted by validate_parameters_schema")
    for n in (18, 22, 24):
        started = time.perf_counter()
        argument_problems(schema, {"v": "a" * n + "!"})
        print(f"  validating a {n + 1}-character argument: {time.perf_counter() - started:.2f}s (blocks the event loop)")


async def main() -> None:
    logging.disable(logging.CRITICAL)  # the SDKs log every injected fault
    print("python", sys.version.split()[0], *(f"{p}={md.version(p)}" for p in ("agent-framework-core", "mcp", "httpx2")))
    await compatibility()
    await duplicates()
    await security()
    await discovery()
    await concurrency()
    schema_cost()


if __name__ == "__main__":
    asyncio.run(main())
