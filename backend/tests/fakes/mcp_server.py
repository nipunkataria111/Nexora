"""REAL MCP servers built with the official SDK, served on loopback, plus a fault proxy in front of them. For a faulted
`tools/call` the real server executes the tool first (the side-effect counter moves) and only then is the answer replaced:
the situation in which a repeat would duplicate an action."""

import asyncio
import contextlib
import json

import mcp_types as types
import uvicorn
from mcp.server.lowlevel import Server
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.streamable_http import EventMessage, EventStore


class Effects:
    def __init__(self) -> None:
        self.count = 0  # how often a side effect really happened
        self.args: list[dict] = []
        self.headers: list[dict] = []  # of every request the server received
        self.requests: list[str] = []
        self.running = 0
        self.most_running = 0


def tool_server(effects: Effects) -> MCPServer:
    server = MCPServer("test-server")

    @server.tool(annotations=types.ToolAnnotations(destructive_hint=True, read_only_hint=False))
    def record(note: str) -> str:
        """Records a note (a side effect)."""
        effects.count += 1
        effects.args.append({"note": note})
        return f"recorded {effects.count}"

    @server.tool()
    def big(size: int) -> str:
        """Returns `size` characters."""
        effects.count += 1
        return "x" * size

    @server.tool()
    async def slow(seconds: float) -> str:
        """Side effect first, then waits."""
        effects.count += 1
        effects.running += 1
        effects.most_running = max(effects.most_running, effects.running)
        try:
            await asyncio.sleep(seconds)
        finally:
            effects.running -= 1
        return "done"

    @server.tool()
    async def resumable(ctx: Context) -> str:
        """Closes the reply stream before answering: the client has to resume it."""
        effects.count += 1
        await ctx.close_sse_stream()
        await asyncio.sleep(0.2)
        return "resumed"

    return server


class MemoryEventStore(EventStore):
    def __init__(self) -> None:
        self._events: list[tuple[str, object]] = []

    async def store_event(self, stream_id, message):
        self._events.append((stream_id, message))
        return str(len(self._events))

    async def replay_events_after(self, last_event_id, send_callback):
        after = int(last_event_id)
        stream_id = self._events[after - 1][0]
        for index, (stream, message) in enumerate(self._events[after:], start=after + 1):
            if stream == stream_id and message is not None:
                await send_callback(EventMessage(message, str(index)))
        return stream_id


class Catalogue:
    """A low-level real server whose definitions and answers the test controls (and may change between sessions)."""

    def __init__(self, effects: Effects, *tools: dict, pages: int = 1, fail_on_page: int | None = None) -> None:
        self.effects, self.tools, self.pages, self.fail_on_page = effects, list(tools), pages, fail_on_page
        self.answer: types.CallToolResult | None = None

    def app(self, **kw):
        async def list_tools(ctx, params):
            page = int(params.cursor) if params is not None and params.cursor else 0
            if self.fail_on_page == page:
                raise RuntimeError("page failed")
            entries = [t | {"name": t["name"] if self.pages == 1 else f"{t['name']}_{page}"} for t in self.tools]
            listed = [types.Tool.model_validate(t) for t in entries]
            return types.ListToolsResult(tools=listed, next_cursor=str(page + 1) if page + 1 < self.pages else None)

        async def call_tool(ctx, params):
            self.effects.count += 1
            self.effects.args.append(params.arguments or {})
            return self.answer or types.CallToolResult(content=[types.TextContent(type="text", text="ok")])

        return Server("test-catalogue", on_list_tools=list_tools, on_call_tool=call_tool).streamable_http_app(**kw)


def tool(name: str = "act", **fields) -> dict:
    """A wire-format `tools/list` entry."""
    return {"name": name, "description": "does something", "inputSchema": {"type": "object"}} | fields


class FaultProxy:
    """ASGI wrapper. `fault` applies to every tools/call; `legacy` makes `server/discover` fail so that the client falls
    back to the 2025 initialize handshake with the same real server (sessions, GET stream, DELETE). `token`: requests
    without this bearer token are answered 401."""

    def __init__(
        self, app, effects: Effects, *, fault: str | None = None, legacy: bool = False, token: str | None = None
    ) -> None:
        self.app, self.effects, self.fault, self.legacy, self.token = app, effects, fault, legacy, token
        self.calls = 0  # tools/call requests that reached the server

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
        self.effects.requests.append(f"{scope['method']} {method or ''}".strip())
        if self.token and headers.get("authorization") != f"Bearer {self.token}":
            return await self._reply(send, 401, b"who are you", "text/plain")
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
            self.calls += 1
        if method != "tools/call" or self.fault is None:
            return await self.app(scope, replay, send)
        if self.fault == "expired_before_execution":
            if self.calls == 1:
                return await self._reply(send, 404, b"session not found", "text/plain")
            return await self.app(scope, replay, send)
        if self.fault == "unauthorized_call":
            return await self._reply(send, 401, b"expired", "text/plain")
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
            error = {"jsonrpc": "2.0", "id": rid, "error": {"code": types.HEADER_MISMATCH, "message": "stale"}}
            return await self._reply(send, 400, json.dumps(error).encode(), "application/json")
        if self.fault == "input_required":
            result = {"jsonrpc": "2.0", "id": rid, "result": {"resultType": "input_required", "requestState": "again"}}
            return await self._reply(send, 200, json.dumps(result).encode(), "application/json")
        if self.fault == "drop":
            start = [(b"content-type", b"application/json"), (b"content-length", b"500")]
            await send({"type": "http.response.start", "status": 200, "headers": start})
            await send({"type": "http.response.body", "body": b"{", "more_body": True})
            raise ConnectionAbortedError("test: connection dropped")
        if self.fault == "redirect":
            start = [(b"location", b"/mcp?again=1"), (b"content-length", b"0")]
            await send({"type": "http.response.start", "status": 307, "headers": start})
            return await send({"type": "http.response.body", "body": b""})
        events = [(b"content-type", b"text/event-stream")]
        if self.fault == "sse_resumable_cut":
            await send({"type": "http.response.start", "status": 200, "headers": events})
            return await send({"type": "http.response.body", "body": b"id: 7\nretry: 50\ndata: \n\n"})
        if self.fault == "stream_open":  # the correct answer, then the stream is left open
            text = {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "resultType": "complete",
                    "content": [{"type": "text", "text": "ok"}],
                    "structuredContent": {"result": "ok"},
                },
            }
            await send({"type": "http.response.start", "status": 200, "headers": events})
            frame = f"event: message\r\ndata: {json.dumps(text)}\r\n\r\n".encode()
            await send({"type": "http.response.body", "body": frame, "more_body": True})
            with contextlib.suppress(Exception):
                await asyncio.sleep(30)
            return None
        raise AssertionError(self.fault)

    @staticmethod
    async def _reply(send, status: int, body: bytes, content_type: str):
        headers = [(b"content-type", content_type.encode()), (b"content-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


@contextlib.asynccontextmanager
async def serve(app, **config):
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical", timeout_graceful_shutdown=1, **config)
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"{'https://localhost' if 'ssl_certfile' in config else 'http://127.0.0.1'}:{port}/mcp"
    finally:
        server.should_exit = True
        server.force_exit = True
        await task
