"""Transports that send EVERY model request through EgressPolicy (host allow-list or listed private model origin, pinned
IP, size and time limits, no redirects). The provider SDK never opens a socket itself. The API key lives only in this object:
any credential header the SDK adds is stripped (including one an SDK took from the process environment, e.g.
OLLAMA_API_KEY) and replaced by the configured one. A keyless configuration (a provider whose descriptor allows it, e.g. a
local Ollama) sends no credential at all.

The OpenAI and Ollama SDKs speak `httpx`; the Anthropic SDK (2.x) speaks `httpx2` and rejects `httpx` objects. The policy
lives ONCE in `_Forward`; `EgressTransport` (httpx) and `EgressTransport2` (httpx2) are thin adapters, so the two can never
diverge."""

from collections.abc import Callable, Iterable
from typing import Any

import httpx
import httpx2

from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy
from nexus.infrastructure.llm.scrub import is_event_stream, is_ndjson, sanitize_error_body, scrub_ndjson, scrub_sse

_STRIPPED_REQUEST = frozenset(
    {"authorization", "api-key", "x-api-key", "proxy-authorization", "host", "content-length", "cookie"}
)
_STRIPPED_RESPONSE = frozenset({"content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"})
_LIMIT_CODES = {"timeout": "llm.timeout", "response_too_large": "llm.response_too_large"}


def status_code_for(status: int) -> str | None:
    """Stable failure code for a non-2xx provider answer (the body is never inspected or stored)."""
    if status < 400:
        return None
    return {
        401: "llm.auth_failed",
        403: "llm.auth_failed",
        404: "llm.not_found",
        408: "llm.timeout",
        429: "llm.rate_limited",
    }.get(status, "llm.upstream_error" if status >= 500 else "llm.bad_request")


class _Refused(Exception):
    """The request never reached the provider (egress denied / limit hit). The failure code is already recorded."""


class _Forward:
    def __init__(
        self,
        egress: EgressPolicy,
        *,
        auth_header: str | None,
        auth_value: str | None,
        static_headers: dict[str, str],
        on_failure: Callable[[str], None],
    ) -> None:
        self._egress, self._auth, self._static, self._on_failure = (
            egress,
            (auth_header, auth_value),
            dict(static_headers),
            on_failure,
        )

    def __repr__(self) -> str:  # never let the key reach logs or tracebacks
        return f"EgressTransport(auth_header={self._auth[0]!r}, auth_value='***')"

    async def __call__(
        self, method: str, url: str, headers: Iterable[tuple[str, str]], body: bytes
    ) -> tuple[int, dict[str, str], bytes]:
        out = {k: v for k, v in headers if k.lower() not in _STRIPPED_REQUEST}
        out.update(self._static)
        if self._auth[0] and self._auth[1] is not None:  # keyless: nothing is added (and the SDK's own was stripped above)
            out[self._auth[0]] = self._auth[1]
        try:
            resp = await self._egress.fetch(method, url, headers=out, content=body or None)
        except EgressDeniedError:
            self._on_failure("llm.egress_denied")
            raise _Refused("egress denied") from None
        except EgressLimitError as e:
            self._on_failure(_LIMIT_CODES.get(e.reason, "llm.unavailable"))
            raise _Refused("egress limit") from None
        body = resp.body
        code = status_code_for(resp.status)
        if code:
            self._on_failure(code)
            body = sanitize_error_body(body)  # the provider's own words stop here
        elif is_event_stream(resp.headers) or is_ndjson(resp.headers):  # HTTP 200 can still carry an in-band error
            body, in_band = scrub_sse(body) if is_event_stream(resp.headers) else scrub_ndjson(body)
            for c in in_band:
                self._on_failure(c)
        return resp.status, {k: v for k, v in resp.headers.items() if k.lower() not in _STRIPPED_RESPONSE}, body


class EgressTransport(httpx.AsyncBaseTransport):
    """For SDKs built on `httpx` (OpenAI, Azure OpenAI, Ollama)."""

    def __init__(self, egress: EgressPolicy, **kw: Any) -> None:
        self._fwd = _Forward(egress, **kw)

    def __repr__(self) -> str:
        return repr(self._fwd)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        try:
            status, headers, content = await self._fwd(request.method, str(request.url), request.headers.items(), body)
        except _Refused as e:
            raise httpx.ConnectError(str(e), request=request) from None
        return httpx.Response(status, headers=headers, content=content, request=request)


class EgressTransport2(httpx2.AsyncBaseTransport):
    """For SDKs built on `httpx2` (Anthropic 2.x). Same policy object, different HTTP library."""

    def __init__(self, egress: EgressPolicy, **kw: Any) -> None:
        self._fwd = _Forward(egress, **kw)

    def __repr__(self) -> str:
        return repr(self._fwd)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        body = await request.aread()
        try:
            status, headers, content = await self._fwd(request.method, str(request.url), request.headers.items(), body)
        except _Refused as e:
            raise httpx2.ConnectError(str(e), request=request) from None
        return httpx2.Response(status, headers=headers, content=content, request=request)
