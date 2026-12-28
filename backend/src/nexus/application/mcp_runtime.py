"""MCP tool calls inside a run: what must hold before a call, how a gateway outcome becomes a tool result, and what a failure
leaves behind. The governance around it (mapping, permission, budget, ledger, audit) is the ToolGate's, as for every tool.

    not_executed  never sent: reported to the model, or the run is refused when nothing could be sent until a person acts
    completed     the server answered: its text reaches the model only as untrusted data
    unknown       sent without a trustworthy answer: unless a reviewer marked the tool idempotent, the run STOPS. It is never
                  repeated, neither here nor by the model."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import mcp_store
from nexus.application.ports import (
    CredentialCipher,
    DelegatedAccessTokens,
    McpAuthorizationRequiredError,
    McpAuthProvider,
    McpGateway,
)
from nexus.application.tool_executor import MAX_BACKOFF_SECONDS, ToolResult
from nexus.domain.integrations import AUTH_NONE, McpCallResult, McpConnection, McpOutcome, McpToolDefinition
from nexus.domain.mcp_lifecycle import AUTH_FAILURE, Unusable, concerns_only_the_caller, state_after_failure
from nexus.domain.untrusted import wrap

RESULT_KEY = "mcp_tool_result"
OUTCOME_UNKNOWN = "mcp.outcome_unknown"
# Never sent, and nothing will be until a person acts (review, credential, configuration): the run is refused with the code.
_REFUSING = frozenset(
    {
        AUTH_FAILURE,
        "mcp.authorization_required",
        "mcp.definition_changed",
        "mcp.egress_denied",
        "mcp.invalid_connection",
        "mcp.redirect_refused",
        "mcp.tool_unavailable",
    }
)
_PASSING = frozenset({"mcp.server_error", "mcp.timeout", "mcp.unreachable"})  # never sent, and may work a moment later


@dataclass(frozen=True)
class McpCall:
    """Everything one authorised call needs, read at call time."""

    server_id: UUID
    definition_id: UUID
    auth_type: str
    connection: McpConnection
    approved: McpToolDefinition
    auth: McpAuthProvider
    credential: mcp_store.StoredCredential | None
    is_idempotent: bool
    max_retries: int
    retry_base_delay_seconds: float


@dataclass(frozen=True)
class McpToolResult(ToolResult):
    shown: str = ""  # the server's text without the untrusted-data wrapping, for the run's journal
    stop_code: str | None = None  # the run must stop with this code
    cause: str | None = None  # of an unknown outcome


class McpRefusedError(Exception):
    """`code` completes `tool.denied.`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _approval_refusal(conn: AsyncConnection, run_id: UUID, starter: UUID, tool: Mapping[str, Any]) -> Unusable | None:
    """Why the approvals people gave in this run do not cover the call: someone other than the starter approved a use of the
    starter's account, or the tool has come to mean something else since it was approved (another definition was approved, or
    the server moved)."""
    asked, by_others = (
        await conn.execute(
            text(
                "select max(requested_at), count(*) filter (where decided_by <> :u) from human_requests "
                "where run_id = :r and kind = 'approval' and status = 'approved' and tool_name = :n"
            ),
            {"r": run_id, "n": tool["tool_name"], "u": starter},
        )
    ).one()
    if by_others and tool["auth_type"] != AUTH_NONE:
        return Unusable.APPROVAL_NOT_BY_STARTER
    changed_at = tool["meaning_changed_at"]
    if asked is not None and changed_at is not None and asked < changed_at:
        return Unusable.DEFINITION_CHANGED
    return None


class McpToolExecutor:
    def __init__(
        self,
        gateway: McpGateway,
        cipher: CredentialCipher,
        *,
        request_timeout_seconds: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        tokens: DelegatedAccessTokens | None = None,  # for connections with a Microsoft sign-in; None = those are refused
    ) -> None:
        self._gateway, self._cipher, self._timeout, self._sleep = gateway, cipher, request_timeout_seconds, sleep
        self._tokens = tokens

    async def authorize(
        self, conn: AsyncConnection, *, project_id: UUID, tool_id: UUID, run_id: UUID, principal_id: UUID
    ) -> McpCall:
        """The checks an MCP tool adds: connection enabled and connected, tool listed, definition approved and unchanged, tool
        activated, and the credential of `principal_id` (who started the run) usable; no other one is ever read. Whether the
        server still declares that definition is checked by the gateway, on the wire."""
        state = (await mcp_store.tool_states(conn, project_id, [tool_id], principal_id)).get(tool_id)
        if state is None:
            raise McpRefusedError(Unusable.TOOL_UNAVAILABLE)
        if reason := state.unusable:
            raise McpRefusedError(reason)
        row = state.row
        if row["requires_approval"] and (reason := await _approval_refusal(conn, run_id, principal_id, row)):
            raise McpRefusedError(reason)
        try:
            auth = mcp_store.authorization(
                self._cipher,
                connection_id=str(row["server_id"]),
                auth_type=row["auth_type"],
                url=row["url"],
                credential=state.credential,
                tokens=self._tokens,
                oauth_scopes=row["oauth_scopes"],
            )
        except McpAuthorizationRequiredError:
            raise McpRefusedError(Unusable.CREDENTIAL_UNAVAILABLE) from None
        timeout = row["tool_timeout"] or row["server_timeout"] or self._timeout
        return McpCall(
            row["server_id"],
            row["definition_id"],
            row["auth_type"],
            McpConnection(str(row["server_id"]), row["url"], float(timeout)),
            state.approved,
            auth,
            state.credential,
            row["is_idempotent"],
            row["max_retries"] or 0,
            float(row["retry_base_delay_seconds"] or 0),
        )

    async def execute(self, call: McpCall, principal_id: UUID, arguments: Mapping[str, Any]) -> McpToolResult:
        """One call; repeated, within its bound, only for a tool a reviewer marked idempotent. A cancellation propagates."""
        retries = call.max_retries if call.is_idempotent else 0
        attempt = 1
        while True:
            result = await self._gateway.call(call.connection, call.auth, principal_id, call.approved, arguments)
            passing = result.outcome == McpOutcome.UNKNOWN or (
                result.outcome == McpOutcome.NOT_EXECUTED and result.error_code in _PASSING
            )
            if not passing or attempt > retries or AUTH_FAILURE in (result.error_code, result.cause):
                return _tool_result(call, result, attempt)
            await self._sleep(min(call.retry_base_delay_seconds * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS))
            attempt += 1


def _tool_result(call: McpCall, result: McpCallResult, attempts: int) -> McpToolResult:
    if result.outcome == McpOutcome.COMPLETED:
        return McpToolResult(
            result.ok,
            wrap(RESULT_KEY, result.content),
            result.error_code,
            truncated=result.truncated,
            output_size=result.output_size,
            attempts=attempts,
            shown=result.content,
        )
    unknown = result.outcome == McpOutcome.UNKNOWN
    if unknown and not call.is_idempotent:
        stop = OUTCOME_UNKNOWN
    elif AUTH_FAILURE in (result.error_code, result.cause):
        stop = AUTH_FAILURE
    else:
        stop = result.error_code if result.error_code in _REFUSING else None
    return McpToolResult(
        False,
        result.content,
        result.error_code,
        attempts=attempts,
        outcome_unknown=unknown,
        shown=result.content,
        stop_code=stop,
        cause=result.cause,
    )


async def record_failure(conn: AsyncConnection, project_id: UUID, call: McpCall, result: McpToolResult) -> None:
    """What a refused call leaves behind: a refused credential is not used again, and what it says about the connection is kept
    for the screens. What may follow from the starter's own token or access never changes the connection others use."""
    code = AUTH_FAILURE if AUTH_FAILURE in (result.error_code, result.cause) else result.stop_code
    if code not in _REFUSING:
        return
    if code == AUTH_FAILURE and call.credential is not None:
        await mcp_store.require_reauthentication(conn, credential_id=call.credential.id, generation=call.credential.generation)
    if concerns_only_the_caller(call.auth_type, code):
        return
    current = (
        await conn.execute(
            text("select state from mcp_servers where id = :i and project_id = :p for update"),
            {"i": call.server_id, "p": project_id},
        )
    ).scalar_one()
    await conn.execute(
        text("update mcp_servers set state = :st, last_error = :c, last_error_at = now() where id = :i and project_id = :p"),
        {"st": state_after_failure(current, code), "c": code, "i": call.server_id, "p": project_id},
    )


async def repeats_unknown_call(conn: AsyncConnection, run_id: UUID, tool_id: UUID, input_sha256: str, call_id: str) -> bool:
    """The same operation (tool and arguments) already has an unknown outcome in this run. A new call id does not make it a
    different operation."""
    return (
        await conn.execute(
            text(
                "select 1 from tool_invocations where run_id = :r and tool_id = :t and input_sha256 = :s and call_id <> :c "
                "and status = 'indeterminate' and mcp_definition_id is not null limit 1"
            ),
            {"r": run_id, "t": tool_id, "s": input_sha256, "c": call_id},
        )
    ).first() is not None


@dataclass(frozen=True)
class InterruptedCall:
    tool_id: UUID
    tool_name: str
    call_id: str
    step_key: str | None
    agent_id: UUID | None
    repeatable: bool


async def settle_interrupted_calls(conn: AsyncConnection, run_id: UUID) -> list[InterruptedCall]:
    """Calls an earlier attempt of the run was making when it ended (crash, shutdown, lost lease): their outcome is unknown.
    Each is reported once. The caller holds the run row and knows that no other attempt is alive."""
    rows = (
        await conn.execute(
            text("""
            update tool_invocations ti set status = 'indeterminate', error_code = :code,
                   finished_at = coalesce(ti.finished_at, now())
            from tools t
            where t.id = ti.tool_id and ti.run_id = :r and ti.mcp_definition_id is not null
              and (ti.status = 'started' or (ti.status = 'indeterminate' and ti.error_code = 'tool.interrupted'))
            returning ti.tool_id, ti.tool_name, ti.call_id, ti.step_key, ti.agent_id, t.is_idempotent"""),
            {"r": run_id, "code": OUTCOME_UNKNOWN},
        )
    ).all()
    return [InterruptedCall(*row) for row in rows]
