"""SPIKE S-10, throw-away: REAL MCP servers built with the official SDK, served on loopback, plus a fault proxy in front of
them. For a faulted `tools/call` the real server executes the tool first (the side-effect counter moves) and only then is
the answer replaced, which is the situation where a repeat would duplicate an action."""

import asyncio
import contextlib
import json

import mcp_types as types
import uvicorn
from mcp.server.lowlevel import Server
from mcp.server.mcpserver import MCPServer

HEADER_MISMATCH = types.HEADER_MISMATCH


class Effects:
    def __init__(self) -> None:
        self.count = 0
        self.args: list[dict] = []
        self.headers: list[dict] = []


def tool_server(effects: Effects) -> MCPServer:
    server = MCPServer("spike-server")

    @server.tool(annotations=types.ToolAnnotations(destructive_hint=True, read_only_hint=False))
    def record(note: str) -> str:
        """Records a note (a side effect)."""
        effects.count += 1
        effects.args.append({"note": note})
        return f"recorded {effects.count}"

    @server.tool()
    def big(size: int) -> str:
        """Returns `size` characters."""
        return "x" * size

    @server.tool()
    async def slow(seconds: float) -> str:
        """Side effect first, then waits."""
        effects.count += 1
        await asyncio.sleep(seconds)
        return "done"

    return server


def paged_server(pages: int, per_page: int, fail_on_page: int | None = None, names: list[str] | None = None) -> Server:
    """Low-level real server with a paginated tools/list."""

    async def list_tools(ctx, params):
        page = int(params.cursor) if params is not None and params.cursor else 0
        if fail_on_page == page:
            raise RuntimeError("page failed")
        listed = names or [f"tool_{page}_{i}" for i in range(per_page)]
        tools = [types.Tool(name=n, description="d", input_schema={"type": "object"}) for n in listed]
        nxt = str(page + 1) if page + 1 < pages else None
        return types.ListToolsResult(tools=tools, next_cursor=nxt)

    return Server("spike-paged", on_list_tools=list_tools)


class FaultProxy:
    """ASGI wrapper. `fault` applies to every tools/call; `legacy` makes `server/discover` fail so that the client falls
    back to the 2025 initialize handshake with the same real server (sessions, GET stream, DELETE)."""

    def __init__(self, app, effects: Effects, *, fault: str | None = None, legacy: bool = False) -> None:
        self.app, self.effects, self.fault, self.legacy = app, effects, fault, legacy
        self.calls = 0
        self.received = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode(): v.decode() for k, v in scope["headers"]}
        body, more = b"", scope["method"] == "POST"
        while more:
            message = await receive()
            body += message.get("body", b"")
            more = message.get("more_body", False)
        rpc = json.loads(body) if body else {}
        method = rpc.get("method")
        self.effects.headers.append(headers)
        if self.legacy and method == "server/discover":
            return await self._reply(send, 404, b"nope", "text/plain")

        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        if method == "tools/call":
            self.received += 1
        if method == "tools/call" and self.fault == "expired_before_execution":
            self.calls += 1
            if self.calls == 1:
                return await self._reply(send, 404, b"session not found", "text/plain")
            return await self.app(scope, replay, send)

        if method != "tools/call" or self.fault is None:
            return await self.app(scope, replay, send)

        self.calls += 1
        if self.fault in ("redirect", "stream_open"):
            if self.fault == "redirect" and b"again" in scope.get("query_string", b""):
                return await self.app(scope, replay, send)

        captured: list[dict] = []

        async def capture(message):
            captured.append(message)

        await self.app(scope, replay, capture)  # the REAL server runs the tool

        rid = rpc.get("id")
        if self.fault == "session_terminated":
            return await self._reply(send, 404, b"session not found", "text/plain")
        if self.fault == "header_mismatch":
            error = {"jsonrpc": "2.0", "id": rid, "error": {"code": HEADER_MISMATCH, "message": "stale"}}
            return await self._reply(send, 400, json.dumps(error).encode(), "application/json")
        if self.fault == "input_required":
            result = {"jsonrpc": "2.0", "id": rid, "result": {"resultType": "input_required", "requestState": "again"}}
            return await self._reply(send, 200, json.dumps(result).encode(), "application/json")
        if self.fault == "drop":
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", b"500")],
                }
            )
            await send({"type": "http.response.body", "body": b"{", "more_body": True})
            raise ConnectionAbortedError("spike: connection dropped")
        if self.fault == "redirect":
            await send(
                {
                    "type": "http.response.start",
                    "status": 307,
                    "headers": [(b"location", b"/mcp?again=1"), (b"content-length", b"0")],
                }
            )
            return await send({"type": "http.response.body", "body": b""})
        if self.fault == "sse_resumable_cut":
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
            return await send({"type": "http.response.body", "body": b"id: 7\nretry: 50\ndata: \n\n"})
        if self.fault == "stream_open":  # correct answer, then the SSE stream is left open
            text = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "resultType": "complete",
                    "content": [{"type": "text", "text": "ok"}],
                    "structuredContent": {"result": "ok"},
                },
            }
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
            await send(
                {
                    "type": "http.response.body",
                    "body": f"event: message\ndata: {json.dumps(text)}\n\n".encode(),
                    "more_body": True,
                }
            )
            with contextlib.suppress(Exception):
                await asyncio.sleep(30)
            return None
        raise AssertionError(self.fault)

    @staticmethod
    async def _reply(send, status: int, body: bytes, content_type: str):
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", content_type.encode()), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})


@contextlib.asynccontextmanager
async def serve(app):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical", timeout_graceful_shutdown=1))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        server.force_exit = True
        await task
