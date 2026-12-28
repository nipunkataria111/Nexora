"""Central egress policy (SSRF defence). Every outbound call made on behalf of configuration or model output
(LLM probes, REST tools, MCP) goes through EgressPolicy.fetch(), or open_stream() where the reply must be read as it arrives
(MCP); nothing else may open sockets for those purposes.

Controls: https only (loopback http only when explicitly enabled in local/test); default-deny host allow-list (project
tools use for_tools(): any public host and port, every other control unchanged); an operator-supplied list of EXACT model
origins (`EGRESS_MODEL_PRIVATE_ENDPOINTS`: scheme+host+port, no wildcards or CIDRs) that may be private/loopback and use
http, for self-hosted model servers such as Ollama (model egress only, never tools; link-local and metadata addresses stay
refused even there); no userinfo; every other resolved address must be globally routable (blocks private, loopback,
link-local incl. the cloud metadata address, CGNAT, multicast, reserved, IPv4-mapped/6to4/Teredo/NAT64 forms); the
connection is pinned to the validated IP so DNS cannot change between check and use (rebinding); redirects are off by
default and re-validated per hop; connect and total timeouts; hard response-size cap. Error messages carry a reason
category only, never an address.
"""

import asyncio
import copy
import ipaddress
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx
import structlog

from nexus.core.errors import DomainError

log = structlog.get_logger()

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
Resolver = Callable[[str, int], Awaitable[list[str]]]

_BLOCKED_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "2002::/16",  # 6to4 (embeds an IPv4 address)
        "2001::/32",  # Teredo
        "64:ff9b::/96",  # NAT64 (embeds an IPv4 address)
        "64:ff9b:1::/48",
        "100.64.0.0/10",  # CGNAT / shared address space
        "192.0.0.0/24",
        "198.18.0.0/15",
        "240.0.0.0/4",
    )
)
_SAFE_REQUEST_HEADERS_DROPPED_ON_CROSS_HOST = ("authorization", "cookie", "proxy-authorization")
# Never reachable, even through an explicitly listed private model origin: cloud metadata services and link-local ranges.
_NEVER_NETS = tuple(
    ipaddress.ip_network(n)
    for n in ("169.254.0.0/16", "fe80::/10", "fd00:ec2::254/128", "100.100.100.200/32", "0.0.0.0/8", "240.0.0.0/4")
)
_DEFAULT_PORTS = {"http": 80, "https": 443}
Origin = tuple[str, str, int]  # (scheme, normalized host, port)


class EgressDeniedError(DomainError):
    code = "egress.denied"
    status_hint = 422

    def __init__(self, reason: str) -> None:
        super().__init__(f"outbound request not permitted ({reason})")
        self.reason = reason


class EgressLimitError(DomainError):
    code = "egress.limit_exceeded"
    status_hint = 502
    request_sent = True  # unless proven otherwise, the upstream may have received the request

    def __init__(self, reason: str) -> None:
        super().__init__(f"outbound request exceeded a limit ({reason})")
        self.reason = reason


class _ConnectFailedError(EgressLimitError):
    """The TCP/TLS connection could not be opened, so no byte of the request was sent (safe to try another address)."""

    request_sent = False


class EgressStream:
    """A reply whose body is read as it arrives, under the policy's size cap and one deadline for the whole exchange.
    The caller must close it."""

    def __init__(self, client: httpx.AsyncClient, response: httpx.Response, deadline: float, max_bytes: int) -> None:
        self._client, self._response, self._deadline, self._max_bytes = client, response, deadline, max_bytes
        self.status = response.status_code
        self.headers: Mapping[str, str] = {k.lower(): v for k, v in response.headers.items()}

    async def iter_bytes(self) -> AsyncIterator[bytes]:
        seen, chunks = 0, self._response.aiter_raw()
        while True:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise EgressLimitError("timeout")
            try:
                async with asyncio.timeout(remaining):
                    chunk = await anext(chunks)
            except StopAsyncIteration:
                return
            except (TimeoutError, httpx.TimeoutException):
                raise EgressLimitError("timeout") from None
            except httpx.HTTPError:
                raise EgressLimitError("connection_failed") from None
            seen += len(chunk)
            if seen > self._max_bytes:
                raise EgressLimitError("response_too_large")
            yield chunk

    async def aclose(self) -> None:
        try:
            await self._response.aclose()
        finally:
            await self._client.aclose()


@dataclass(frozen=True)
class EgressResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(i[4][0] for i in infos))


def is_public_address(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if any(ip in net for net in _BLOCKED_NETS):
        return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def is_private_endpoint_address(addr: str) -> bool:
    """For an EXPLICITLY listed private model origin: private, loopback, CGNAT and public addresses are fine; link-local
    (incl. every cloud metadata address), multicast, unspecified and reserved ranges are never reachable."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if any(ip in net for net in _NEVER_NETS):
        return False
    return not (ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved)


class EgressConfigError(ValueError):
    """An operator-supplied egress setting is malformed. Raised at start-up; never carries more than the entry's position."""


def parse_private_origins(raw: str | list[str]) -> frozenset[Origin]:
    """`EGRESS_MODEL_PRIVATE_ENDPOINTS`: comma-separated `scheme://host[:port]` origins. Exact entries only: no wildcard, no
    CIDR, no path, no userinfo, no query. A link-local / metadata IP literal is refused outright."""
    entries = [e.strip() for e in (raw.split(",") if isinstance(raw, str) else raw) if e.strip()]
    out: set[Origin] = set()
    for i, entry in enumerate(entries, 1):
        problem = f"EGRESS_MODEL_PRIVATE_ENDPOINTS entry #{i} must be an exact origin such as http://ollama.internal:11434"
        if "*" in entry:
            raise EgressConfigError(problem + " (wildcards are not allowed)")
        try:
            parts = urlsplit(entry)
            host_raw, port = parts.hostname, parts.port
        except ValueError:
            raise EgressConfigError(problem) from None
        if (
            parts.scheme not in _DEFAULT_PORTS
            or not host_raw
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or parts.path not in ("", "/")
        ):
            raise EgressConfigError(problem + " (no path, CIDR, query or credentials)")
        try:
            host = normalize_host(host_raw)
        except EgressDeniedError:
            raise EgressConfigError(problem) from None
        if _is_ip_literal(host) and not is_private_endpoint_address(host):
            raise EgressConfigError(problem + " (link-local, metadata and reserved addresses are never allowed)")
        out.add((parts.scheme, host, port or _DEFAULT_PORTS[parts.scheme]))
    return frozenset(out)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return True


def normalize_host(host: str) -> str:
    host = host.strip().rstrip(".").lower()
    if not host or any(c in host for c in " \t\r\n\\@/#?") or any(ord(c) < 33 for c in host):
        raise EgressDeniedError("invalid_host")
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        raise EgressDeniedError("invalid_host") from None


class EgressPolicy:
    def __init__(
        self,
        *,
        allowed_hosts: list[str],
        allow_local_http: bool = False,
        max_response_bytes: int,
        connect_timeout: float,
        total_timeout: float,
        max_redirects: int = 0,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        allowed_ports: frozenset[int] = frozenset({443}),
        private_origins: frozenset[Origin] | str = frozenset(),
        model_timeout_ceiling: float | None = None,
    ) -> None:
        entries = [x.strip() for x in allowed_hosts]
        self._allowed = [("*." + normalize_host(h[2:])) if h.startswith("*.") else normalize_host(h) for h in entries]
        self._local_http, self._max_bytes = allow_local_http, max_response_bytes
        self._connect, self._total, self._max_redirects = connect_timeout, total_timeout, max_redirects
        self._resolve, self._transport, self._ports = resolver, transport, allowed_ports
        self._any_host = False
        self._private = parse_private_origins(private_origins) if isinstance(private_origins, str) else private_origins
        self._timeout_ceiling = max(total_timeout, model_timeout_ceiling or total_timeout)

    @property
    def total_timeout(self) -> float:
        return self._total

    @property
    def model_timeout_ceiling(self) -> float:
        return self._timeout_ceiling

    def with_total_timeout(self, seconds: float) -> "EgressPolicy":
        """A copy for ONE model configuration with its own total timeout (slow self-hosted models, cold starts). It can never
        exceed the operator ceiling (EGRESS_MODEL_TIMEOUT_CEILING_SECONDS, default = EGRESS_TOTAL_TIMEOUT_SECONDS)."""
        if not 0 < seconds <= self._timeout_ceiling:
            raise ValueError("timeout outside the operator ceiling")
        policy = copy.copy(self)
        policy._total = seconds
        return policy

    def for_tools(self) -> "EgressPolicy":
        """The policy for project REST tools: users choose the endpoint, so no host allow-list and no port restriction.
        The SSRF controls stay: https only, no userinfo, every resolved address public (checked per call and per redirect
        hop) with the connection pinned to it, and the same time and size limits. The original policy is not changed."""
        policy = copy.copy(self)
        policy._any_host = True
        policy._private = frozenset()  # private MODEL origins are never reachable from tools
        policy._timeout_ceiling = policy._total
        return policy

    @classmethod
    def from_settings(cls, s, **kw) -> "EgressPolicy":
        hosts = [h.strip() for h in s.egress_allowed_hosts.split(",") if h.strip()]
        private = parse_private_origins(getattr(s, "egress_model_private_endpoints", "") or "")
        if getattr(s, "environment", "local") in ("staging", "production"):
            for scheme, host, port in sorted(private):
                if scheme == "http":  # allowed (a private network), but plaintext model traffic deserves a visible warning
                    log.warning("egress_private_model_endpoint_uses_http", host=host, port=port)
        return cls(
            allowed_hosts=hosts,
            private_origins=private,
            model_timeout_ceiling=getattr(s, "egress_model_timeout_ceiling_seconds", None),
            allow_local_http=s.egress_allow_local_http,
            max_response_bytes=s.egress_max_response_bytes,
            connect_timeout=s.egress_connect_timeout_seconds,
            total_timeout=s.egress_total_timeout_seconds,
            max_redirects=s.egress_max_redirects,
            **kw,
        )

    # -- validation ---------------------------------------------------------------------------------------------
    def _host_allowed(self, host: str) -> bool:
        for entry in self._allowed:
            if entry.startswith("*."):
                if host.endswith(entry[1:]) and host != entry[2:]:
                    return True
            elif host == entry:
                return True
        return False

    def _parse(self, url: str) -> tuple[SplitResult, str, int, str]:
        """Returns (parts, host, port, mode); mode is 'public', 'loopback' or 'private' (a listed private model origin)."""
        if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 32 for c in url):
            raise EgressDeniedError("invalid_url")
        try:
            parts = urlsplit(url)
            host_raw, port = parts.hostname, parts.port
        except ValueError:
            raise EgressDeniedError("invalid_url") from None
        if parts.username or parts.password or "@" in parts.netloc:
            raise EgressDeniedError("userinfo_not_allowed")
        if host_raw is None:
            raise EgressDeniedError("invalid_url")
        host = normalize_host(host_raw)
        if parts.scheme in _DEFAULT_PORTS and (parts.scheme, host, port or _DEFAULT_PORTS[parts.scheme]) in self._private:
            return parts, host, port or _DEFAULT_PORTS[parts.scheme], "private"  # exact origin listed by the operator
        loopback = host in LOOPBACK_HOSTS
        if parts.scheme == "https":
            port = port or 443
        elif parts.scheme == "http" and loopback and self._local_http:
            port = port or 80
        else:
            raise EgressDeniedError("scheme_not_allowed")
        if not loopback:
            if self._any_host:
                if _is_ip_literal(host) and not is_public_address(host):  # refused here too, whatever the resolver says
                    raise EgressDeniedError("address_not_public")
                return parts, host, port, "public"
            if port not in self._ports:
                raise EgressDeniedError("port_not_allowed")
            if not self._host_allowed(host):
                raise EgressDeniedError("host_not_allowlisted")
        elif not self._local_http:
            raise EgressDeniedError("host_not_allowlisted")
        return parts, host, port, "loopback" if loopback else "public"

    async def _validated_ip(self, host: str, port: int, mode: str) -> str:
        """Resolve ONCE; every address must be acceptable for the mode. Returns the pinned IP."""
        return (await self._validated_ips(host, port, mode))[0]

    async def _validated_ips(self, host: str, port: int, mode: str) -> list[str]:
        """Every address of ONE resolution, each validated for the mode (the connection is pinned to one of them)."""
        try:
            addrs = await asyncio.wait_for(self._resolve(host, port), self._connect)
        except (TimeoutError, OSError):
            raise EgressDeniedError("dns_failure") from None
        if not addrs:
            raise EgressDeniedError("dns_failure")
        for a in addrs:
            if mode == "loopback":
                if not ipaddress.ip_address(a.split("%")[0]).is_loopback:
                    raise EgressDeniedError("loopback_name_resolves_elsewhere")
            elif mode == "private":
                if not is_private_endpoint_address(a):
                    raise EgressDeniedError("address_not_allowed")
            elif not is_public_address(a):
                raise EgressDeniedError("address_not_public")
        return addrs

    def check_url(self, url: str) -> None:
        """Scheme, port and allow-list only: NO DNS lookup, no network at all. Raises EgressDeniedError."""
        self._parse(url)

    async def validate(self, url: str) -> None:
        """Pre-flight for configuration time (e.g. saving an LLM base_url). fetch() repeats it per request."""
        _, host, port, mode = self._parse(url)
        await self._validated_ip(host, port, mode)

    # -- request ------------------------------------------------------------------------------------------------
    async def fetch(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        timeout: float | None = None,
    ) -> EgressResponse:
        """`timeout` can only NARROW the policy's total timeout, never extend it."""
        deadline = time.monotonic() + (self._total if timeout is None else min(self._total, timeout))
        hdrs = dict(headers or {})
        current_url, first_host = url, None
        for _ in range(self._max_redirects + 1):
            parts, host, port, mode = self._parse(current_url)
            if first_host is None:
                first_host = host
            elif host != first_host:
                hdrs = {k: v for k, v in hdrs.items() if k.lower() not in _SAFE_REQUEST_HEADERS_DROPPED_ON_CROSS_HOST}
            ips = await self._validated_ips(host, port, mode)
            resp = None
            for index, ip in enumerate(ips):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise EgressLimitError("total_timeout")
                try:
                    resp = await self._send_pinned(method, parts, host, port, ip, hdrs, content, remaining)
                    break
                except _ConnectFailedError:
                    # Nothing was sent (the TCP connection itself failed): try the next address of the SAME validated
                    # answer, e.g. `localhost` -> ::1 then 127.0.0.1 for a server that listens on IPv4 only.
                    if index == len(ips) - 1:
                        raise
            if resp is None:  # unreachable: the loop either breaks with a response or raises
                raise EgressLimitError("connection_failed")
            if resp.status in (301, 302, 303, 307, 308) and self._max_redirects:
                loc = resp.headers.get("location")
                if not loc:
                    return resp
                nxt = urlsplit(loc)
                relative = not nxt.netloc and not nxt.scheme
                current_url = urlunsplit(parts._replace(path=nxt.path, query=nxt.query, fragment="")) if relative else loc
                if resp.status == 303:
                    method, content = "GET", None
                continue
            return resp
        raise EgressLimitError("too_many_redirects")

    async def open_stream(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        timeout: float | None = None,
    ) -> EgressStream:
        """Like fetch(), with every control kept, but the body is read by the caller as it arrives. Redirects are NEVER
        followed, whatever the policy allows for fetch(): a 3xx is returned as it is. Only an unencoded body is accepted,
        so the size cap counts exactly what is delivered. `timeout` can only NARROW the total timeout."""
        deadline = time.monotonic() + (self._total if timeout is None else min(self._total, timeout))
        parts, host, port, mode = self._parse(url)
        ips = await self._validated_ips(host, port, mode)
        hdrs = {k: v for k, v in (headers or {}).items() if k.lower() != "accept-encoding"} | {"Accept-Encoding": "identity"}
        for index, ip in enumerate(ips):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EgressLimitError("timeout")
            try:
                return await self._open_pinned(method, parts, host, port, ip, hdrs, content, remaining, deadline)
            except _ConnectFailedError:
                if index == len(ips) - 1:
                    raise
        raise _ConnectFailedError("connection_failed")  # unreachable: validated addresses are never empty

    async def _open_pinned(
        self,
        method: str,
        parts: SplitResult,
        host: str,
        port: int,
        ip: str,
        headers: Mapping[str, str],
        content: bytes | None,
        timeout: float,
        deadline: float,
    ) -> EgressStream:
        target, h, ext = self._pinned(parts, host, port, ip, headers)
        t = httpx.Timeout(timeout, connect=min(self._connect, timeout))
        client = httpx.AsyncClient(timeout=t, follow_redirects=False, trust_env=False, transport=self._transport)
        opened = False
        try:
            async with asyncio.timeout(timeout):
                request = client.build_request(method, target, headers=h, content=content, extensions=ext)
                response = await client.send(request, stream=True)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                await response.aclose()
                raise EgressLimitError("encoded_response")
            opened = True
            return EgressStream(client, response, deadline, self._max_bytes)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise _ConnectFailedError("connection_failed") from None
        except (TimeoutError, httpx.TimeoutException):
            raise EgressLimitError("timeout") from None
        except httpx.HTTPError:
            raise EgressLimitError("connection_failed") from None
        finally:
            if not opened:
                await client.aclose()

    @staticmethod
    def _pinned(
        parts: SplitResult, host: str, port: int, ip: str, headers: Mapping[str, str]
    ) -> tuple[str, dict[str, str], dict[str, str]]:
        """Target URL, headers and extensions of a request that connects to the validated `ip` for the original `host`."""
        ip_literal = f"[{ip}]" if ":" in ip else ip
        target = urlunsplit((parts.scheme, f"{ip_literal}:{port}", parts.path or "/", parts.query, ""))
        h = {k: v for k, v in headers.items() if k.lower() not in ("host", "content-length")}
        h["Host"] = host if port in (80, 443) else f"{host}:{port}"
        ext = {"sni_hostname": host} if parts.scheme == "https" else {}  # TLS name + cert check use the ORIGINAL hostname
        return target, h, ext

    async def _send_pinned(
        self,
        method: str,
        parts: SplitResult,
        host: str,
        port: int,
        ip: str,
        headers: dict[str, str],
        content: bytes | None,
        timeout: float,
    ) -> EgressResponse:
        target, h, ext = self._pinned(parts, host, port, ip, headers)
        t = httpx.Timeout(timeout, connect=min(self._connect, timeout))
        kwargs = {"transport": self._transport} if self._transport else {}
        try:
            async with httpx.AsyncClient(timeout=t, follow_redirects=False, trust_env=False, **kwargs) as client:
                async with asyncio.timeout(timeout):
                    async with client.stream(method, target, headers=h, content=content, extensions=ext) as r:
                        buf = bytearray()
                        async for chunk in r.aiter_bytes():
                            buf += chunk
                            if len(buf) > self._max_bytes:
                                raise EgressLimitError("response_too_large")
                        return EgressResponse(r.status_code, {k.lower(): v for k, v in r.headers.items()}, bytes(buf))
        except (TimeoutError, httpx.TimeoutException):
            raise EgressLimitError("timeout") from None
        except httpx.ConnectError:
            raise _ConnectFailedError("connection_failed") from None
        except httpx.HTTPError:
            raise EgressLimitError("connection_failed") from None
