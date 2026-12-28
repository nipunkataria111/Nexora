"""McpGateway on MAF's `MCPStreamableHTTPTool`, with every request going through McpTransport.

One session per operation, never shared between runs or principals. `call` sends at most one `tools/call`, only when the live
definition still has the approved fingerprint, and never retries: whether a repeat is safe is the caller's decision.

An outcome is COMPLETED only when a result came back, NOT_EXECUTED only when it is proven that the call never left this
process, and UNKNOWN otherwise.
"""

import asyncio
import json
import math
import re
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import httpx2
import structlog
from agent_framework import MCPStreamableHTTPTool

from nexus.application.ports import McpAuthorizationRequiredError, McpAuthProvider, McpGatewayError
from nexus.application.tool_executor import MAX_ARGUMENT_BYTES, REDACTED, shape
from nexus.core.config import Settings
from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import (
    McpCallResult,
    McpConnection,
    McpDiscovery,
    McpLimits,
    McpOutcome,
    McpRejectedTool,
    McpToolDefinition,
    check_server_url,
    definition_from_wire,
    mcp_argument_problems,
)
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.mcp_transport import McpTransport

log = structlog.get_logger()

_MIN_SECRET_CHARS = 8  # shorter header values are not credentials, and replacing them would corrupt results
_UNKNOWN_TEXT = "the outcome of this call is unknown: it may or may not have been executed"
_NOT_SENT_TEXT = "the call was not sent to the MCP server"


def mcp_limits(s: Settings) -> McpLimits:
    return McpLimits(
        max_tools=s.mcp_max_tools,
        max_discovery_pages=s.mcp_max_discovery_pages,
        max_concurrent_calls=s.mcp_max_concurrent_calls,
        operation_timeout_seconds=s.mcp_operation_timeout_seconds,
        max_description_chars=s.mcp_max_description_chars,
        max_output_chars=s.tool_max_output_chars,
    )


@dataclass
class _Session:
    tool: MCPStreamableHTTPTool
    transport: McpTransport
    callable_names: set[str]  # tools the MCP client can actually call
    results: list[Any]  # CallToolResult objects received


async def _attempt(operation: Awaitable[Any]) -> BaseException | None:
    """Runs one library call and returns its failure. Our own cancellation propagates; a CancelledError that leaks out of the
    library's task groups while nobody cancelled us is a failure like any other."""
    try:
        await operation
    except asyncio.CancelledError as e:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise
        return e
    except Exception as e:  # noqa: BLE001 - classified by the caller from what the transport saw
        return e
    return None


def _secrets(headers: Mapping[str, str]) -> list[str]:
    found = {part for value in headers.values() for part in (value, value.partition(" ")[2]) if len(part) >= _MIN_SECRET_CHARS}
    return sorted(found, key=len, reverse=True)


def _redact(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, REDACTED)
        return value
    if isinstance(value, dict):
        return {_redact(k, secrets): _redact(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, secrets) for v in value]
    return value


def _render(result: Any) -> str:
    """Text and structured content only."""
    if result.structured_content is not None:
        return json.dumps(result.structured_content, ensure_ascii=False)
    parts = []
    for block in result.content:
        text = block.text if block.type == "text" else getattr(getattr(block, "resource", None), "text", None)
        parts.append(text if text is not None else f"[{block.type} content omitted: only text results are supported]")
    return "\n".join(parts)


def _not_executed(code: str, content: str = _NOT_SENT_TEXT) -> McpCallResult:
    return McpCallResult(McpOutcome.NOT_EXECUTED, False, content, error_code=code)


def _printable(name: Any) -> str:
    return "".join(c for c in str(name)[:128] if c.isprintable())


def _connect_failure(transport: McpTransport) -> str:
    if "mcp.discovery_limit" in transport.failures:
        return "mcp.discovery_limit"
    if transport.failures:
        return transport.failures[0]
    # MAF refuses a server whose tool names collide once reduced to its identifier alphabet: say so
    names = {str(t.get("name")) for t in transport.listed}
    if len({re.sub(r"[^A-Za-z0-9_.-]", "-", n) for n in names}) < len(names):
        return "mcp.tool_name_collision"
    return "mcp.protocol_error"


class MafMcpGateway:
    def __init__(self, egress: EgressPolicy, limits: McpLimits) -> None:
        self._egress = egress.for_tools()  # public endpoints only, whatever policy was handed in
        self._limits = limits
        self._slots: dict[str, asyncio.Semaphore] = {}

    # -- discovery ------------------------------------------------------------------------------------------------
    async def discover(self, connection: McpConnection, auth: McpAuthProvider, principal_id: UUID) -> McpDiscovery:
        check_server_url(connection.url)
        headers = await auth.request_headers(connection, principal_id)
        async with self._session(connection, headers) as session:
            listed = session.transport.listed
            if "mcp.discovery_limit" in session.transport.failures:
                raise McpGatewayError("mcp.discovery_limit")
            if any(count > 1 for count in Counter(str(t.get("name")) for t in listed).values()):
                raise McpGatewayError("mcp.duplicate_tool_name", "the MCP server lists the same tool name more than once")
            tools: list[McpToolDefinition] = []
            rejected: list[McpRejectedTool] = []
            for raw in listed:
                try:
                    definition = self._definition(raw, headers)
                except ValidationFailedError as e:
                    rejected.append(McpRejectedTool(_printable(raw.get("name")), e.detail))
                    continue
                if definition.name in session.callable_names:
                    tools.append(definition)
                else:
                    reason = "the MCP client cannot call this tool (task-only execution or an invalid header annotation)"
                    rejected.append(McpRejectedTool(_printable(definition.name), reason))
            protocol = session.transport.protocol_version
        log.info("mcp_discovery", connection_id=connection.id, tools=len(tools), rejected=len(rejected))
        return McpDiscovery(protocol, tuple(tools), tuple(rejected))

    def _definition(self, raw: dict[str, Any], headers: Mapping[str, str]) -> McpToolDefinition:
        try:  # a server that echoes the credential must not get it stored or shown
            return definition_from_wire(_redact(raw, _secrets(headers)), max_description_chars=self._limits.max_description_chars)
        except RecursionError:
            raise ValidationFailedError("the definition is nested too deeply") from None

    # -- execution ------------------------------------------------------------------------------------------------
    async def call(
        self,
        connection: McpConnection,
        auth: McpAuthProvider,
        principal_id: UUID,
        approved: McpToolDefinition,
        arguments: Mapping[str, Any],
    ) -> McpCallResult:
        result = await self._call(connection, auth, principal_id, approved, arguments)
        log.info(
            "mcp_call",
            connection_id=connection.id,
            outcome=result.outcome.value,
            error_code=result.error_code,
            cause=result.cause,
        )
        return result

    async def _call(
        self,
        connection: McpConnection,
        auth: McpAuthProvider,
        principal_id: UUID,
        approved: McpToolDefinition,
        arguments: Mapping[str, Any],
    ) -> McpCallResult:
        if problems := mcp_argument_problems(approved, arguments):
            return _not_executed("mcp.invalid_arguments", "argument validation failed: " + "; ".join(problems))
        try:
            encoded = json.dumps(dict(arguments), allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            return _not_executed("mcp.invalid_arguments", "the arguments are not JSON")
        if len(encoded.encode()) > MAX_ARGUMENT_BYTES:
            return _not_executed("mcp.arguments_too_large", "arguments are too large")
        sent: dict[str, Any] = json.loads(encoded)  # a detached copy: exactly what may be sent
        try:
            check_server_url(connection.url)
            headers = await auth.request_headers(connection, principal_id)
        except ValidationFailedError:
            return _not_executed("mcp.invalid_connection")
        except McpAuthorizationRequiredError as e:
            return _not_executed(e.code)
        slot = self._slots.setdefault(connection.id, asyncio.Semaphore(self._limits.max_concurrent_calls))
        async with slot:
            try:
                # MAF forwards only declared argument names and drops some even then (`options`, `session`...): naming the
                # arguments explicitly makes it deliver exactly these, and the transport verifies that it did
                async with self._session(connection, headers, argument_names={approved.name: list(sent)}) as session:
                    if refusal := self._differs(session, headers, approved):
                        return _not_executed(refusal, "the tool on the MCP server is not the approved one")
                    return await self._send(session, headers, approved.name, sent)
            except McpGatewayError as e:  # raised only while connecting: nothing was called
                return _not_executed(e.code)

    def _differs(self, session: _Session, headers: Mapping[str, str], approved: McpToolDefinition) -> str | None:
        live = [t for t in session.transport.listed if _redact(t.get("name"), _secrets(headers)) == approved.name]
        if len(live) != 1 or approved.name not in session.callable_names:
            return "mcp.tool_unavailable"
        try:
            current = self._definition(live[0], headers)
        except ValidationFailedError:
            return "mcp.definition_changed"
        return None if current.fingerprint == approved.fingerprint else "mcp.definition_changed"

    async def _send(self, session: _Session, headers: Mapping[str, str], name: str, arguments: dict[str, Any]) -> McpCallResult:
        before = len(session.transport.failures)
        permit = session.transport.allow_one_call(name, arguments)
        await _attempt(session.tool.call_tool(name, **arguments))  # judged by what came back, not by what was raised
        failures = session.transport.failures[before:]
        if session.results:
            answer = session.results[-1]
            text = _redact(_render(answer), _secrets(headers))
            content, truncated = shape(text, "default", self._limits.max_output_chars)
            return McpCallResult(
                McpOutcome.COMPLETED,
                not answer.is_error,
                content,
                error_code="mcp.tool_error" if answer.is_error else None,
                truncated=truncated,
                output_size=len(text),
            )
        if permit.sent:
            cause = failures[0] if failures else "mcp.protocol_error"
            return McpCallResult(McpOutcome.UNKNOWN, False, _UNKNOWN_TEXT, error_code="mcp.outcome_unknown", cause=cause)
        return _not_executed(failures[0] if failures else "mcp.call_failed")

    # -- session --------------------------------------------------------------------------------------------------
    @asynccontextmanager
    async def _session(
        self, connection: McpConnection, headers: Mapping[str, str], *, argument_names: dict[str, list[str]] | None = None
    ) -> AsyncIterator[_Session]:
        """A connected session with its complete tool listing, or McpGatewayError."""
        timeout = min(connection.timeout_seconds, self._egress.total_timeout)
        transport = McpTransport(
            self._egress,
            connection.url,
            headers=headers,
            request_timeout=timeout,
            deadline=time.monotonic() + self._limits.operation_timeout_seconds,
            max_tools=self._limits.max_tools,
            max_pages=self._limits.max_discovery_pages,
        )
        callable_names: set[str] = set()
        results: list[Any] = []

        def seen(remote: Any) -> Literal["always_require"]:  # MAF asks once per tool it can call
            callable_names.add(remote.name)
            return "always_require"

        def keep(result: Any) -> str:
            results.append(result)
            return ""

        async with httpx2.AsyncClient(
            transport=transport, follow_redirects=False, max_redirects=0, trust_env=False, timeout=None
        ) as client:
            tool = MCPStreamableHTTPTool(
                name="mcp",
                url=connection.url,
                http_client=client,
                load_prompts=False,
                request_timeout=math.ceil(timeout) + 1,  # the transport's own deadline fires first
                approval_mode=seen,
                parse_tool_results=keep,
                additional_tool_argument_names=argument_names,
                max_discovery_items=self._limits.max_tools,
                max_discovery_pages=self._limits.max_discovery_pages,
            )
            try:
                if await _attempt(tool.connect()) is not None:
                    raise McpGatewayError(_connect_failure(transport))
                yield _Session(tool, transport, callable_names, results)
            finally:
                if (error := await _attempt(tool.close())) is not None:  # never changes an outcome already decided
                    log.warning("mcp_close_failed", connection_id=connection.id, error_type=type(error).__name__)
