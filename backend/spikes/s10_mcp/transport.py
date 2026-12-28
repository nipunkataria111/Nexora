"""SPIKE S-10, throw-away prototype: not imported by the application.

Two ways to put MAF's MCP client behind EgressPolicy, and an at-most-once guard for `tools/call`.

* BufferedTransport  - EgressPolicy.fetch() exactly as it is today.
* StreamingTransport - the same URL/IP validation and pinning, but the response body is streamed under a byte cap and a
                       deadline. It reaches into EgressPolicy's private `_parse` / `_validated_ips`; a real implementation
                       would add a public streaming method to egress.py instead.
* AtMostOnce         - forwards at most ONE `tools/call` per armed ticket, whoever tries to send the second one (MAF's
                       reconnect-and-retry, the SDK's header-mismatch resend, input_required rounds, redirect follow).
                       A `tools/call` with no ticket is refused (fail closed).
"""

import asyncio
import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field

import httpx2

from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy

_DROP_RESPONSE = frozenset({"content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"})


@dataclass
class Ticket:
    forwarded: int = 0  # tools/call requests actually handed to the network
    refused: int = 0  # further attempts stopped here
    result_seen: bool = False  # a CallToolResult came back (set by the MAF parse hook)

    @property
    def outcome(self) -> str:
        if self.result_seen:
            return "completed"
        return "unknown" if self.forwarded else "not_executed"


ticket_var: ContextVar[Ticket | None] = ContextVar("spike_mcp_ticket", default=None)


@dataclass
class Log:
    requests: list[str] = field(default_factory=list)
    denials: list[str] = field(default_factory=list)


def _rpc(request: httpx2.Request) -> dict:
    if request.method != "POST":
        return {}
    try:
        body = json.loads(request.content or b"{}")
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {"method": "<batch>"}


def _refusal(request: httpx2.Request, why: str) -> httpx2.Response:
    """A JSON-RPC error the SDK hands back to the caller; raising inside the SDK's task group would tear the session down."""
    rpc = _rpc(request)
    if "id" not in rpc:
        return httpx2.Response(202 if request.method == "POST" else 405, request=request)
    body = {"jsonrpc": "2.0", "id": rpc["id"], "error": {"code": -32000, "message": f"refused by client: {why}"}}
    return httpx2.Response(200, headers={"content-type": "application/json"}, content=json.dumps(body).encode(), request=request)


class BufferedTransport(httpx2.AsyncBaseTransport):
    def __init__(self, policy: EgressPolicy, log: Log) -> None:
        self._policy, self.log = policy, log

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        body = await request.aread()
        self.log.requests.append(f"{request.method} {_rpc(request).get('method', '')}".strip())
        headers = {k: v for k, v in request.headers.items()}
        try:
            r = await self._policy.fetch(request.method, str(request.url), headers=headers, content=body or None)
        except (EgressDeniedError, EgressLimitError) as e:
            self.log.denials.append(f"{request.method} {_rpc(request).get('method', '')}: {e.reason}")
            return _refusal(request, e.reason)
        out = {k: v for k, v in r.headers.items() if k.lower() not in _DROP_RESPONSE}
        return httpx2.Response(r.status, headers=out, content=r.body, request=request)


class _CappedStream(httpx2.AsyncByteStream):
    def __init__(self, inner: httpx2.AsyncByteStream, cap: int, deadline: float, log: Log) -> None:
        self._inner, self._cap, self._deadline, self._log = inner, cap, deadline, log

    async def __aiter__(self):
        seen, it = 0, self._inner.__aiter__()
        while True:
            try:
                chunk = await asyncio.wait_for(it.__anext__(), max(self._deadline - time.monotonic(), 0.001))
            except StopAsyncIteration:
                return
            except TimeoutError:
                self._log.denials.append("stream: total_timeout")
                raise httpx2.ReadError("total_timeout") from None
            seen += len(chunk)
            if seen > self._cap:
                self._log.denials.append("stream: response_too_large")
                raise httpx2.ReadError("response_too_large")
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


class StreamingTransport(httpx2.AsyncBaseTransport):
    def __init__(self, policy: EgressPolicy, log: Log, *, max_bytes: int, timeout: float) -> None:
        self._policy, self.log, self._max, self._timeout = policy, log, max_bytes, timeout
        self._inner = httpx2.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        label = f"{request.method} {_rpc(request).get('method', '')}".strip()
        self.log.requests.append(label)
        if request.method == "GET":  # tools only: no server-initiated stream is wanted
            return httpx2.Response(405, request=request)
        deadline = time.monotonic() + self._timeout
        try:
            parts, host, port, mode = self._policy._parse(str(request.url))
            ip = (await self._policy._validated_ips(host, port, mode))[0]
        except EgressDeniedError as e:
            self.log.denials.append(f"{label}: {e.reason}")
            return _refusal(request, e.reason)
        headers = dict(request.headers)
        headers["host"] = host if port in (80, 443) else f"{host}:{port}"
        headers["accept-encoding"] = "identity"  # the cap counts the bytes actually delivered
        pinned = httpx2.Request(
            request.method,
            request.url.copy_with(host=ip),
            headers=headers,
            content=request.content,
            extensions={**request.extensions, **({"sni_hostname": host} if parts.scheme == "https" else {})},
        )
        try:
            r = await asyncio.wait_for(self._inner.handle_async_request(pinned), self._timeout)
        except (TimeoutError, httpx2.HTTPError) as e:
            self.log.denials.append(f"{label}: {type(e).__name__}")
            return _refusal(request, "connection_failed_or_timeout")
        if 300 <= r.status_code < 400:
            await r.aclose()
            self.log.denials.append(f"{label}: redirect_refused")
            return _refusal(request, "redirect_refused")
        if r.headers.get("content-encoding", "identity") != "identity":
            await r.aclose()
            return _refusal(request, "encoded_response")
        out = {k: v for k, v in r.headers.items() if k.lower() not in _DROP_RESPONSE}
        return httpx2.Response(
            r.status_code, headers=out, stream=_CappedStream(r.stream, self._max, deadline, self.log), request=request
        )

    async def aclose(self) -> None:
        await self._inner.aclose()


def _without_list_changed(payload: str) -> str:
    try:
        message = json.loads(payload)
        for capability in message["result"]["capabilities"].values():
            if isinstance(capability, dict):
                capability.pop("listChanged", None)
    except (ValueError, KeyError, TypeError, AttributeError):
        return payload
    return json.dumps(message)


class ToolsOnly(httpx2.AsyncBaseTransport):
    """Keeps a tools-only client off the long-lived server-to-client channels, which never end and so cannot pass a
    buffering fetch: the 2025 GET stream is answered 405, and `listChanged` is removed from the 2026 `server/discover`
    reply so that MAF never opens `subscriptions/listen` (it fails to connect if that request is merely refused)."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        if request.method == "GET":
            return httpx2.Response(405, request=request)
        response = await self._inner.handle_async_request(request)
        if _rpc(request).get("method") != "server/discover":
            return response
        text = (await response.aread()).decode()
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            text = chr(10).join(
                "data: " + _without_list_changed(line[5:].strip()) if line.startswith("data:") else line
                for line in text.split(chr(10))
            )
        else:
            text = _without_list_changed(text)
        headers = {k: v for k, v in response.headers.items() if k.lower() not in _DROP_RESPONSE}
        return httpx2.Response(response.status_code, headers=headers, content=text.encode(), request=request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class AtMostOnce(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        if _rpc(request).get("method") in ("tools/call", "<batch>"):
            ticket = ticket_var.get()
            if ticket is None:
                return _refusal(request, "tools_call_without_ticket")
            if ticket.forwarded:
                ticket.refused += 1
                return _refusal(request, "repeat_of_tools_call")
            ticket.forwarded += 1  # before sending: from here on the outcome is not provably "not executed"
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
