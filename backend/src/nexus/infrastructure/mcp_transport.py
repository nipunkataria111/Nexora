"""The ONLY way the MCP client reaches a server: an `httpx2` transport given to MAF's MCP tool. One instance serves ONE
session and never opens a socket itself (EgressPolicy.open_stream does, with every egress control).

* At most ONE `tools/call` is forwarded, and only the one that was authorised: same tool name, same arguments. The libraries
  above re-send a call after a lost session, a header mismatch, an `input_required` answer or a redirect; every such attempt
  stops here. A session without a permit (discovery) cannot call a tool at all.
* Redirects are never passed up (the SDK follows same-origin ones even when told not to).
* Credentials are added here, so the libraries above never hold them; cookies and their own credential headers are removed.
* Tools only: no standalone server stream, no change subscriptions, no other MCP method.
* `tools/list` replies are recorded as received. Output schemas whose evaluation cost the server controls are withheld from
  the SDK, which would otherwise evaluate them on the event loop.

A refusal is answered as a JSON-RPC error, because raising inside the SDK's task group would tear the whole session down.
"""

import json
import time
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx2

from nexus.domain.integrations import uses_server_costed_keywords
from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy, EgressStream

_ALLOWED_METHODS = frozenset(
    {"initialize", "notifications/initialized", "notifications/cancelled", "server/discover", "ping", "tools/list", "tools/call"}
)
_REWRITTEN_METHODS = frozenset({"initialize", "server/discover", "tools/list"})
_REPORTED_METHODS = frozenset({"initialize", "tools/list", "tools/call"})  # server/discover may fail: older servers
_STRIPPED_REQUEST = frozenset(
    {"authorization", "cookie", "proxy-authorization", "host", "content-length", "accept-encoding", "connection"}
)
_STRIPPED_RESPONSE = frozenset({"content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"})
_BOM = b"\xef\xbb\xbf"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _limit_code(e: EgressLimitError) -> str:
    return {
        "timeout": "mcp.timeout",
        "response_too_large": "mcp.response_too_large",
        "encoded_response": "mcp.unsupported_response",
    }.get(e.reason, "mcp.connection_lost" if e.request_sent else "mcp.unreachable")


class CallPermit:
    """The right to send one `tools/call`."""

    def __init__(self, name: str, arguments: Mapping[str, Any]) -> None:
        self.name = name
        self._arguments = _canonical(dict(arguments))
        self.used = False  # one attempt has been accepted: nothing else will be
        self.sent = False  # False only while it is PROVEN that no byte of the call left this process
        self.refused = 0  # further attempts stopped

    def accepts(self, params: Any) -> bool:
        if not isinstance(params, dict) or params.get("name") != self.name:
            return False
        if "inputResponses" in params or "requestState" in params:
            return False
        return _canonical(params.get("arguments") or {}) == self._arguments


async def _sse_messages(chunks: AsyncIterator[bytes]) -> AsyncIterator[str]:
    """The data of each `message` event of a server-sent event stream, line by line as the specification splits it."""
    pending: list[bytes] = []
    data: list[bytes] = []
    event, first, after_cr = b"message", True, False
    async for chunk in chunks:
        if after_cr and chunk:  # the second half of a CR LF pair whose CR already ended its line
            chunk, after_cr = chunk.removeprefix(b"\n"), False
        pending.append(chunk)
        if b"\n" not in chunk and b"\r" not in chunk:
            continue
        lines = b"".join(pending).splitlines(keepends=True)
        pending = []
        if not lines[-1].endswith((b"\n", b"\r")):  # unfinished
            pending = [lines.pop()]
        else:
            after_cr = lines[-1].endswith(b"\r")
        for raw in lines:
            line = raw.rstrip(b"\r\n")
            if first:
                line, first = line.removeprefix(_BOM), False
            if not line:
                if data and event == b"message":
                    yield b"\n".join(data).decode("utf-8", errors="replace")
                data, event = [], b"message"
                continue
            field, _, value = line.partition(b":")
            value = value.removeprefix(b" ")
            if field == b"data":
                data.append(value)
            elif field == b"event":
                event = value or b"message"


class _Body(httpx2.AsyncByteStream):
    def __init__(self, stream: EgressStream, failures: list[str]) -> None:
        self._stream, self._failures = stream, failures

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._stream.iter_bytes():
                yield chunk
        except EgressLimitError as e:
            self._failures.append(_limit_code(e))
            raise httpx2.ReadError(e.reason) from None

    async def aclose(self) -> None:
        await self._stream.aclose()


class McpTransport(httpx2.AsyncBaseTransport):
    def __init__(
        self,
        egress: EgressPolicy,
        url: str,
        *,
        headers: Mapping[str, str],
        request_timeout: float,
        deadline: float,  # time.monotonic(): the end of the whole operation
        max_tools: int,
        max_pages: int,
    ) -> None:
        self._egress, self._url, self._headers = egress, httpx2.URL(url), dict(headers)
        self._timeout, self._deadline = request_timeout, deadline
        self._max_tools, self._max_pages = max_tools, max_pages
        self.failures: list[str] = []  # stable codes, oldest first
        self.listed: list[dict[str, Any]] = []  # `tools/list` entries as the server sent them
        self.pages = 0
        self.protocol_version = ""  # the one the session negotiated
        self.permit: CallPermit | None = None

    def __repr__(self) -> str:  # never the headers
        return f"McpTransport(headers={sorted(self._headers)})"

    def allow_one_call(self, name: str, arguments: Mapping[str, Any]) -> CallPermit:
        if self.permit is not None:
            raise RuntimeError("an MCP session carries at most one tool call")
        self.permit = CallPermit(name, arguments)
        return self.permit

    # -- request --------------------------------------------------------------------------------------------------
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        body = await request.aread()
        rpc: dict[str, Any] | None = None
        if request.method == "POST":
            try:
                parsed = json.loads(body)
            except (ValueError, RecursionError):
                parsed = None
            rpc = parsed if isinstance(parsed, dict) else None  # batches are refused
        method = rpc.get("method") if rpc else None
        if request.url != self._url:
            return self._refuse(request, rpc, "mcp.refused")
        permit: CallPermit | None = None
        if request.method == "GET":
            # Only to resume the reply of the call already sent; never the standalone server-to-client stream.
            if "last-event-id" not in request.headers or self.permit is None or not self.permit.sent:
                return httpx2.Response(405, request=request)
        elif request.method == "POST":
            if rpc is None or (method is not None and method not in _ALLOWED_METHODS):
                return self._refuse(request, rpc, "mcp.refused")
            if method == "tools/list":
                self.protocol_version = request.headers.get("mcp-protocol-version", "")
            if method == "tools/call":
                permit = self.permit
                if permit is None or permit.used:
                    if permit is not None:
                        permit.refused += 1
                    return self._refuse(request, rpc, "mcp.repeat_refused" if permit else "mcp.refused")
                if not permit.accepts(rpc.get("params")):
                    return self._refuse(request, rpc, "mcp.call_mismatch")
                permit.used = True
        elif request.method != "DELETE":
            return httpx2.Response(405, request=request)

        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            return self._refuse(request, rpc, "mcp.timeout")
        own = {k.lower() for k in self._headers}
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIPPED_REQUEST | own}
        headers.update(self._headers)
        if permit:
            permit.sent = True  # set before sending: a cancellation from here on must not read as "never sent"
        try:
            stream = await self._egress.open_stream(
                request.method, str(request.url), headers=headers, content=body or None, timeout=min(self._timeout, remaining)
            )
        except EgressDeniedError:
            if permit:
                permit.sent = False
            return self._refuse(request, rpc, "mcp.egress_denied")
        except EgressLimitError as e:
            if permit:
                permit.sent = e.request_sent
            return self._refuse(request, rpc, _limit_code(e))
        return await self._reply(request, rpc, stream)

    def _refuse(self, request: httpx2.Request, rpc: dict[str, Any] | None, code: str) -> httpx2.Response:
        if request.method != "POST":
            return httpx2.Response(405, request=request)
        self.failures.append(code)
        if rpc is not None and "id" in rpc and "method" in rpc:
            document = {"jsonrpc": "2.0", "id": rpc["id"], "error": {"code": -32000, "message": f"refused by client: {code}"}}
            return httpx2.Response(200, headers={"content-type": "application/json"}, json=document, request=request)
        return httpx2.Response(202, request=request)

    # -- reply ----------------------------------------------------------------------------------------------------
    async def _reply(self, request: httpx2.Request, rpc: dict[str, Any] | None, stream: EgressStream) -> httpx2.Response:
        method = rpc.get("method") if rpc else None
        ok = 200 <= stream.status < 300
        refusal = None
        if 300 <= stream.status < 400:
            refusal = "mcp.redirect_refused"
        elif stream.status in (401, 403):
            refusal = "mcp.auth_failed"
        if refusal:
            await stream.aclose()
            return self._refuse(request, rpc, refusal)
        if not ok and method in _REPORTED_METHODS:
            self.failures.append("mcp.server_error")
        headers = {k: v for k, v in stream.headers.items() if k not in _STRIPPED_RESPONSE}
        events = headers.get("content-type", "").lower().startswith("text/event-stream")
        rewrite = ok and rpc is not None and method in _REWRITTEN_METHODS
        if events and ok and not rewrite:  # passed on as it arrives, still capped and timed
            return httpx2.Response(stream.status, headers=headers, stream=_Body(stream, self.failures), request=request)
        try:
            if events and rewrite:  # only the response itself is wanted, whether or not the server then closes the stream
                message = await self._response_event(stream)
                headers["content-type"] = "application/json"
            else:
                content = b"".join([c async for c in stream.iter_bytes()])
                message = _json_object(content) if rewrite else None
        except EgressLimitError as e:
            return self._refuse(request, rpc, _limit_code(e))
        finally:
            await stream.aclose()
        if rewrite and rpc is not None:
            if message is None:
                return self._refuse(request, rpc, "mcp.protocol_error")
            content = json.dumps(self._rewritten(rpc, message)).encode()
        return httpx2.Response(stream.status, headers=headers, content=content, request=request)

    @staticmethod
    async def _response_event(stream: EgressStream) -> dict[str, Any] | None:
        async for data in _sse_messages(stream.iter_bytes()):
            message = _json_object(data)
            if message is not None and "method" not in message and ("result" in message or "error" in message):
                return message
        return None

    def _rewritten(self, rpc: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
        message = message | {"id": rpc.get("id")}
        result = message.get("result")
        if not isinstance(result, dict):
            return message
        if rpc["method"] != "tools/list":
            # A change subscription never ends and a tools-only, one-call session has no use for it.
            capabilities = result.get("capabilities")
            if isinstance(capabilities, dict):
                for capability in capabilities.values():
                    if isinstance(capability, dict):
                        capability.pop("listChanged", None)
            return message
        tools = result.get("tools")
        if not isinstance(tools, list):
            return message
        params = rpc.get("params")
        if not (isinstance(params, dict) and params.get("cursor") is not None):  # a listing starts over
            self.listed, self.pages = [], 0
        self.pages += 1
        self.listed += [t for t in tools if isinstance(t, dict)]
        if len(self.listed) > self._max_tools or (self.pages >= self._max_pages and result.get("nextCursor") is not None):
            self.failures.append("mcp.discovery_limit")
        result["tools"] = [_without_costly_output_schema(t) for t in tools]
        return message


def _json_object(text: str | bytes) -> dict[str, Any] | None:
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def _without_costly_output_schema(tool: Any) -> Any:
    if not isinstance(tool, dict) or tool.get("outputSchema") is None:
        return tool
    try:
        costly = uses_server_costed_keywords(tool["outputSchema"])
    except RecursionError:
        costly = True
    return {k: v for k, v in tool.items() if k != "outputSchema"} if costly else tool
