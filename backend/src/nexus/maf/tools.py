"""Tool compiler and authorizing middleware.

ToolCompiler turns tool rows into MAF FunctionTools (declaration only: the wrapped function refuses direct calls).
AuthorizingFunctionMiddleware is the ONLY path to execution and runs seven checks, in order, at call time (never trusting
what the model or the compile-time snapshot claimed):
  1. the tool is mapped to THIS agent (live agent_tools row)      5. the endpoint passes the egress policy
  2. the tool exists, is enabled, not deleted, kind has executor  6. a tool_calls budget slot is reserved (run + agent)
  3. the run's principal holds tool:execute in the project NOW    7. a tool_invocations row + audit row are written
  4. its secret reference belongs to the project and resolves
A tool from an MCP integration passes the same checks; for 2 and 4 see nexus.application.mcp_runtime.
Governance denials end the loop with MiddlewareTermination (spike S-6: a plain exception would let the model continue).
Tool-level failures (bad arguments, upstream errors) go back to the model as short generic text.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from agent_framework import FunctionMiddleware, FunctionTool, MiddlewareTermination, SkillsProvider
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import audit_service, mcp_runtime, rbac_service
from nexus.application import budget_service as bs
from nexus.application.mcp_runtime import McpRefusedError, McpToolExecutor, McpToolResult
from nexus.application.ports import CredentialCipher, SecretStore
from nexus.application.secret_service import credential_context
from nexus.application.tool_executor import RestToolExecutor, ToolResult
from nexus.authz.registry import get_registry
from nexus.core.errors import DomainError
from nexus.domain.budgets import RUN_SCOPE, BudgetExceededError, Limits, Request, UsageUnknownError, agent_scope
from nexus.domain.hitl import ASK_HUMAN_DESCRIPTION, ASK_HUMAN_NAME, ASK_HUMAN_SCHEMA, redact_arguments, redact_result
from nexus.domain.mcp_lifecycle import KIND_MCP
from nexus.domain.runs import ORCHESTRATION_LIMIT_EXCEEDED
from nexus.domain.tools import (
    PROJECT_ARGUMENT,
    RUNTIME_KINDS,
    SUPPORTED_KINDS,
    execution_schema,
    is_project_scoped,
    model_schema,
)
from nexus.domain.untrusted import wrap
from nexus.infrastructure.egress import EgressDeniedError, EgressPolicy
from nexus.infrastructure.secrets.crypto import UnconfiguredCredentialCipher
from nexus.maf.middleware import RunFailureState

log = structlog.get_logger()

_ZERO = Decimal(0)
_REPLAY_UNAVAILABLE = "\x00replay-unavailable"
TOOL_ID_KEY = "nexus_tool_id"
# Marks a built-in function. A database tool's id is always a UUID, so the two can never be confused.
_BUILTIN_ID_PREFIX = "builtin:"
ASK_HUMAN_TOOL_ID = f"{_BUILTIN_ID_PREFIX}{ASK_HUMAN_NAME}"
RETRIEVAL_TOOL_ID = f"{_BUILTIN_ID_PREFIX}retrieve_agent_output"  # upstream originals; offered by maf/context/provider.py


def is_builtin_tool_id(raw_id: Any) -> bool:
    """A function every agent has built in (not a tool from the Tools page or an integration)."""
    return isinstance(raw_id, str) and raw_id.startswith(_BUILTIN_ID_PREFIX)


_BUILTIN_KIND = "builtin"
ANSWER_KEY = "human_answer"
ANSWER_NOT_JOURNALED = "(a person's answer: not recorded)"


def qualify_call_id(agent_id: UUID | None, step_key: str | None, call_id: str, pass_number: int = 1) -> str:
    """A provider's call id is only unique within ONE response (OpenAI-compatible servers often emit `call_0`, `0`, ...), so two
    agents of a parallel step, or two turns, could present the same id. The invocation ledger and the ask_human answer link are
    therefore keyed by (agent, step, call id), and by the step's pass when the step is on a loop and runs again (pass 1 keeps
    the id it always had). Workflow tool steps already have deterministic ids and are left as they are."""
    if agent_id is None or not call_id:
        return call_id
    return f"{agent_id}:{step_key}:{call_id}" if pass_number <= 1 else f"{agent_id}:{step_key}#{pass_number}:{call_id}"


EXECUTE_ACTION = "tool.execute"  # what it takes is in the database (authz_action_requirements), like every route


def _refuse(**_: Any) -> None:
    raise RuntimeError("nexus tools execute only through AuthorizingFunctionMiddleware")


def compile_ask_human() -> FunctionTool:
    """The built-in question. `always_require` is MAF's own pause: the agent's executor turns the call into a workflow
    request (`ctx.request_info`), and the run resumes only when a person has answered."""
    return FunctionTool(
        name=ASK_HUMAN_NAME,
        description=ASK_HUMAN_DESCRIPTION,
        func=_refuse,
        input_model=ASK_HUMAN_SCHEMA,
        approval_mode="always_require",
        additional_properties={TOOL_ID_KEY: ASK_HUMAN_TOOL_ID},
    )


def compile_tool(row: dict[str, Any]) -> FunctionTool:
    """row: a tools row (snake_case). The JSON Schema is passed through as the model-facing input schema (a project-scoped
    tool's without `project_id`). For an MCP tool the row holds the approved definition: building an agent never contacts a
    server."""
    if row["kind"] not in RUNTIME_KINDS:
        raise DomainError(f"tool kind '{row['kind']}' cannot be compiled")

    schema = row["parameters_schema"]
    return FunctionTool(
        name=row["name"],
        description=row.get("description") or "",
        func=_refuse,
        input_model=model_schema(schema) if is_project_scoped(row["kind"], schema) else schema,
        approval_mode="always_require" if row["requires_approval"] else "never_require",
        additional_properties={TOOL_ID_KEY: str(row["id"])},
    )


_LOAD = text("""
    select t.id, t.project_id, t.name, t.kind, t.target, t.parameters_schema, t.enabled, t.timeout_seconds, t.max_retries,
           t.retry_base_delay_seconds, t.is_idempotent, t.result_shaping, t.secret_ref_id, sr.vault_secret_name, sr.project_id,
           sr.ciphertext, sr.encryption_key_id
    from agent_tools at
    join tools t on t.id = at.tool_id and t.project_id = at.project_id
    left join secret_refs sr on sr.id = t.secret_ref_id
    where at.agent_id = :a and at.project_id = :p and at.tool_id = :t and t.deleted_at is null""")

_LOAD_DIRECT = text("""
    select t.id, t.project_id, t.name, t.kind, t.target, t.parameters_schema, t.enabled, t.timeout_seconds, t.max_retries,
           t.retry_base_delay_seconds, t.is_idempotent, t.result_shaping, t.secret_ref_id, sr.vault_secret_name, sr.project_id,
           sr.ciphertext, sr.encryption_key_id
    from tools t left join secret_refs sr on sr.id = t.secret_ref_id
    where t.id = :t and t.project_id = :p and t.deleted_at is null""")

_START = text("""
    insert into tool_invocations (run_id, project_id, tool_id, tool_name, step_key, agent_id, call_id, status, input_sha256,
                                  mcp_definition_id)
    values (:run, :p, :t, :name, :step, :a, :call, 'started', :sha, :definition)
    on conflict (run_id, call_id) do nothing returning id""")
_EXISTING = text("select status from tool_invocations where run_id = :run and call_id = :call")
_RESTART = text(
    "update tool_invocations set status = 'started', started_at = now(), finished_at = null, error_code = null, "
    "mcp_definition_id = :definition where run_id = :run and call_id = :call and status in ('started','indeterminate','failed')"
)
_FINISH = text("""update tool_invocations set status = :st, finished_at = now(), error_code = :err, output_size = :size,
                  truncated = :trunc where run_id = :run and call_id = :call""")
_DENIED = text("""
    insert into tool_invocations (run_id, project_id, tool_id, tool_name, step_key, agent_id, call_id, status, error_code,
                                  finished_at, input_sha256)
    values (:run, :p, :t, :name, :step, :a, :call, 'failed', :err, now(), :sha) on conflict (run_id, call_id) do nothing""")


class _Denied(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RunToolContext:
    run_id: UUID
    project_id: UUID
    agent_id: UUID | None
    principal_id: UUID
    run_limits: Limits
    agent_limits: Limits | None
    step_key: str | None = None
    pass_of: Callable[[], int] | None = None  # the step's current pass (steps on a loop); None = always the first

    def pass_number(self) -> int:
        return self.pass_of() if self.pass_of is not None else 1


def _sha(arguments: Any) -> str:
    return hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode()).hexdigest()


class ToolRefusedError(Exception):
    """Governance denial (not a tool failure). `code` is safe to show; nothing else is carried."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    ok: bool
    error_code: str | None = None


# Told about each call as it happens: ("started" | "completed" | "failed", the call's context, what to show of it).
ToolJournal = Callable[[str, RunToolContext, dict[str, str | dict[str, Any]]], Awaitable[None]]


class ToolGate:
    """The seven checks + execution + accounting. Used by the MAF function middleware (agent tool calls) and by workflow tool
    steps, so both paths are governed identically. ctx.agent_id None = a workflow tool step (no agent mapping, run-scope
    budget only)."""

    def __init__(
        self,
        engine: AsyncEngine,
        ctx: RunToolContext,
        *,
        secrets: SecretStore,
        cipher: CredentialCipher | None = None,  # None: a database-held secret cannot be read (denied)
        egress: EgressPolicy,
        executor: RestToolExecutor,
        state: RunFailureState,
        journal: ToolJournal | None = None,
        mcp: McpToolExecutor | None = None,  # None: MCP tools are refused
    ) -> None:
        self._e, self._ctx, self._secrets, self._egress, self._exec, self._state = engine, ctx, secrets, egress, executor, state
        self._mcp = mcp
        self._cipher = cipher or UnconfiguredCredentialCipher()
        self._journal = journal

    async def run(
        self, raw_id: Any, name: str, call_id: str, arguments: dict[str, Any], *, strict_replay: bool = False
    ) -> ToolOutcome:
        """strict_replay (workflow tool steps, deterministic call ids): the result of an earlier SUCCESS is not stored, so a
        replay fails closed instead of returning a placeholder that would corrupt the data flow; a recorded FAILURE is retried."""
        sha, c = _sha(arguments), self._ctx
        raw_call_id, call_id = call_id, qualify_call_id(self._ctx.agent_id, self._ctx.step_key, call_id, self._ctx.pass_number())
        # a built-in function runs and is recorded (ledger, audit, budget) like any tool, but the screens list only the
        # project's own tools: its calls stay out of the run journal
        listed = not is_builtin_tool_id(raw_id)
        tool: dict[str, Any] | None = None
        if self._state.code:  # the run is already ending: no further tool calls
            raise ToolRefusedError(self._state.code)
        try:
            if raw_id == ASK_HUMAN_TOOL_ID:
                tool = await self._authorize_ask_human(raw_call_id)
            else:
                tool = await self._authorize(self._parse_tool_id(raw_id, raw_call_id))
            if is_project_scoped(tool["kind"], tool.get("parameters_schema", {})):
                arguments = {**arguments, PROJECT_ARGUMENT: str(c.project_id)}
                tool["parameters_schema"] = execution_schema(tool["parameters_schema"])
                sha = _sha(arguments)  # the record is of what is actually sent
            secret = await self._secret(tool)
            await self._egress_check(tool)
            reservations, replay = await self._start(tool, call_id, sha, strict_replay)
        except _Denied as d:
            await self._record_denial(raw_id, name, call_id, sha, d.code)
            self._state.fail(d.code)
            await self._report("failed", tool, name, call_id, listed, error=d.code)
            raise ToolRefusedError(d.code) from None
        if replay == _REPLAY_UNAVAILABLE:
            return ToolOutcome("the earlier result of this step was not stored", False, "tool.replay_result_unavailable")
        if replay is not None:
            if tool["kind"] == _BUILTIN_KIND:  # a retried attempt must get the person's answer, not a placeholder
                stored = await self._answer(call_id)
                return ToolOutcome(stored.content, stored.ok, stored.error_code)
            return ToolOutcome(replay, True)
        try:
            await self._report("started", tool, name, call_id, listed, arguments=redact_arguments(arguments))
            result = await self._execute(tool, call_id, arguments, secret)
        except BaseException:
            async with self._e.begin() as conn:  # cancelled/crashed mid-call: outcome unknown, slot stays consumed
                await conn.execute(
                    _FINISH,
                    {
                        "run": c.run_id,
                        "call": call_id,
                        "st": "indeterminate",
                        "err": "tool.interrupted",
                        "size": None,
                        "trunc": False,
                    },
                )
                for r in reservations:
                    await bs.settle(conn, r, actual_tokens=0, actual_cost=_ZERO, turns=0)
            await self._report("failed", tool, name, call_id, listed, error="tool.interrupted")
            raise
        status = "succeeded" if result.ok else ("indeterminate" if result.outcome_unknown else "failed")
        async with self._e.begin() as conn:
            await conn.execute(
                _FINISH,
                {
                    "run": c.run_id,
                    "call": call_id,
                    "st": status,
                    "err": result.error_code,
                    "size": result.output_size,
                    "trunc": result.truncated,
                },
            )
            for r in reservations:
                await bs.settle(conn, r, actual_tokens=0, actual_cost=_ZERO, turns=0)
            mcp_details: dict[str, Any] = {}
            if isinstance(result, McpToolResult):
                call = tool["mcp"]
                await mcp_runtime.record_failure(conn, c.project_id, call, result)
                mcp_details = {
                    "integration_id": str(call.server_id),
                    "definition_id": str(call.definition_id),
                    "outcome_unknown": result.outcome_unknown,
                    "cause": result.cause,
                }
            await audit_service.record(
                conn,
                actor=c.principal_id,
                action="tool.invoke",
                target_type="tool",
                target_id=str(tool["id"]) if tool["id"] else None,
                project_id=c.project_id,
                outcome="success" if result.ok else "failure",
                details={
                    "run_id": str(c.run_id),
                    "call_id": call_id,
                    "tool": tool["name"],
                    "status": status,
                    "error_code": result.error_code,
                    "input_sha256": sha,
                    "attempts": result.attempts,
                    "output_size": result.output_size,
                    **mcp_details,
                },
            )
        # what a person answered stays out of the journal; the screens read it from the request itself
        content = result.shown if isinstance(result, McpToolResult) else result.content
        shown = ANSWER_NOT_JOURNALED if tool["kind"] == _BUILTIN_KIND and result.ok else redact_result(content)
        if result.ok:
            await self._report("completed", tool, name, call_id, listed, result=shown)
        else:
            unknown = {"outcome": "outcome_unknown"} if result.outcome_unknown and tool["kind"] == KIND_MCP else {}
            error = result.error_code or "tool.failed"
            await self._report("failed", tool, name, call_id, listed, result=shown, error=error, **unknown)
        if isinstance(result, McpToolResult) and result.stop_code:  # reporting it to the model would invite another attempt
            self._state.fail(result.stop_code)
            raise ToolRefusedError(result.stop_code)
        return ToolOutcome(result.content, result.ok, result.error_code)

    async def _execute(self, tool: dict[str, Any], call_id: str, arguments: dict[str, Any], secret: str | None) -> ToolResult:
        if tool["kind"] == _BUILTIN_KIND:
            return await self._answer(call_id)
        if tool["kind"] == KIND_MCP:
            return await self._mcp.execute(tool["mcp"], self._ctx.principal_id, arguments)
        return await self._exec.execute(tool, arguments, secret=secret)

    async def _report(
        self,
        kind: str,
        tool: dict[str, Any] | None,
        name: str,
        call_id: str,
        listed: bool,
        **shown: str | dict[str, Any],
    ) -> None:
        """Puts the call in the run's journal. The journal only shows what happened (the ledger and the audit log are the
        record), so failing to write it never fails a call. `listed` False: a built-in function, not journaled."""
        if self._journal is None or not listed:
            return
        data: dict[str, str | dict[str, Any]] = {"tool": tool["name"] if tool else name, "toolCallId": call_id, **shown}
        if tool and tool["id"] is not None:
            data["toolId"] = str(tool["id"])
        try:
            await self._journal(kind, self._ctx, data)
        except Exception as e:  # noqa: BLE001
            log.warning("tool_journal_failed", run_id=str(self._ctx.run_id), error_type=type(e).__name__)

    async def _answer(self, call_id: str) -> ToolResult:
        """`ask_human`: the run paused for a person; their stored answers ARE the tool result. Reads only, so it can be
        replayed. A call with a list of questions has one stored request per question and returns all of them together."""
        async with self._e.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "select status, decision, question, arguments->>'batchOf' from human_requests "
                        "where run_id = :r and kind = 'input' and arguments->>'callId' = :c "
                        "order by (arguments->>'position')::int"
                    ),
                    {"r": self._ctx.run_id, "c": call_id},
                )
            ).all()
        answered = [status == "provided" and decision is not None for status, decision, _, _ in rows]
        # every question is settled (answered, or expired unanswered) and at least one was answered
        if not any(answered) or any(not ok and row[0] != "expired" for ok, row in zip(answered, rows, strict=True)):
            return ToolResult(ok=False, content="no answer was recorded for this question", error_code="human.no_answer")
        answers = [
            {"selectedOptions": decision.get("selectedOptions", []), "response": decision.get("response")}
            if ok
            else {"unanswered": "expired"}
            for ok, (_, decision, _, _) in zip(answered, rows, strict=True)
        ]
        if rows[0][3] is None:  # the single-question form: the answer on its own
            result: dict[str, Any] = answers[0]
        else:
            result = {"answers": [{"question": row[2], **answer} for row, answer in zip(rows, answers, strict=True)]}
        # a person's text is DATA: same delimiter convention (and the same breakout protection) as upstream workflow data
        content = wrap(ANSWER_KEY, json.dumps(result, ensure_ascii=False))
        return ToolResult(ok=True, content=content, output_size=len(content))

    # -- checks ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _parse_tool_id(raw: Any, call_id: str) -> UUID:
        if not call_id:
            raise _Denied("tool.denied.no_call_id")
        try:
            return UUID(str(raw))
        except ValueError:
            raise _Denied("tool.denied.unknown_tool") from None

    async def _require_execute_permission(self, conn: Any) -> None:  # check 3
        c = self._ctx
        perms = await rbac_service.active_project_permissions(conn, c.project_id, c.principal_id)
        if perms is None or not (await get_registry(conn)).action(EXECUTE_ACTION).satisfied(perms):
            raise _Denied("tool.denied.permission")

    async def _authorize_ask_human(self, call_id: str) -> dict[str, Any]:
        """The built-in question has no database row: nothing to map, no secret, no endpoint. Only an agent may call it, and
        the permission, budget, invocation and audit checks apply as for any tool. Reading the stored answer has no side
        effect, so repeating it after an interrupted attempt is safe."""
        if not call_id:
            raise _Denied("tool.denied.no_call_id")
        if self._ctx.agent_id is None:
            raise _Denied("tool.denied.unknown_tool")
        async with self._e.connect() as conn:
            await self._require_execute_permission(conn)
        builtin = {"id": None, "name": ASK_HUMAN_NAME, "kind": _BUILTIN_KIND, "is_idempotent": True}
        return builtin | {"vault": None, "ciphertext": None}  # no secret

    async def _authorize(self, tool_id: UUID) -> dict[str, Any]:
        c = self._ctx
        async with self._e.connect() as conn:
            if c.agent_id is None:  # workflow tool step: the published definition is the mapping; project still enforced
                row = (await conn.execute(_LOAD_DIRECT, {"p": c.project_id, "t": tool_id})).first()
            else:
                row = (await conn.execute(_LOAD, {"a": c.agent_id, "p": c.project_id, "t": tool_id})).first()  # check 1
            if row is None:
                raise _Denied("tool.denied.not_mapped")
            (
                tid,
                pid,
                name,
                kind,
                target,
                schema,
                enabled,
                timeout,
                retries,
                delay,
                idem,
                shaping,
                ref_id,
                vault,
                ref_project,
                ciphertext,
                key_id,
            ) = row
            if kind == KIND_MCP:
                return await self._authorize_mcp(conn, tid, name)
            if not enabled or kind not in SUPPORTED_KINDS:  # check 2
                raise _Denied("tool.denied.disabled")
            await self._require_execute_permission(conn)
            if ref_id is not None and (ref_project != c.project_id or (vault is None and ciphertext is None)):  # check 4 (part)
                raise _Denied("tool.denied.secret_scope")
        return {
            "id": tid,
            "project_id": pid,
            "name": name,
            "target": target,
            "parameters_schema": schema,
            "timeout_seconds": timeout,
            "max_retries": retries or 0,
            "retry_base_delay_seconds": delay,
            "is_idempotent": idem,
            "result_shaping": shaping,
            "vault": vault,
            "ref_id": ref_id,
            "ciphertext": ciphertext,
            "key_id": key_id,
            "kind": kind,
        }

    async def _authorize_mcp(self, conn: Any, tool_id: UUID, name: str) -> dict[str, Any]:  # checks 2 to 4 of an MCP tool
        c = self._ctx
        if c.agent_id is None:  # workflow tool steps run REST tools only
            raise _Denied("tool.denied.unknown_tool")
        await self._require_execute_permission(conn)
        if self._mcp is None:
            raise _Denied("tool.denied.mcp_unavailable")
        try:
            call = await self._mcp.authorize(
                conn, project_id=c.project_id, tool_id=tool_id, run_id=c.run_id, principal_id=c.principal_id
            )
        except McpRefusedError as e:
            raise _Denied(f"tool.denied.{e.code}") from None
        except DomainError:  # a stored credential that cannot be read fails closed
            raise _Denied("tool.denied.secret_unavailable") from None
        connection = {"target": call.connection.url, "is_idempotent": call.is_idempotent, "mcp": call}
        return {"id": tool_id, "name": name, "kind": KIND_MCP, "vault": None, "ciphertext": None} | connection

    async def _secret(self, tool: dict[str, Any]) -> str | None:
        if tool["vault"] is None and tool["ciphertext"] is None:
            return None
        try:
            if tool["ciphertext"] is not None:  # the value is in the database, encrypted
                return self._cipher.decrypt(tool["key_id"], tool["ciphertext"], context=credential_context(tool["ref_id"]))
            return await self._secrets.get(tool["vault"])
        except Exception:  # noqa: BLE001 - any store failure fails closed (a plain exception would let the model continue)
            raise _Denied("tool.denied.secret_unavailable") from None

    async def _egress_check(self, tool: dict[str, Any]) -> None:  # check 5
        if tool["kind"] == _BUILTIN_KIND:  # no network target
            return
        try:
            await self._egress.validate(tool["target"] or "")
        except EgressDeniedError:
            raise _Denied("tool.denied.egress") from None

    async def _start(self, tool: dict[str, Any], call_id: str, sha: str, strict: bool = False):  # checks 6 + 7
        """Returns (reservations, replay_text). replay_text is set when this call_id already ran (resume)."""
        c = self._ctx
        params = {
            "run": c.run_id,
            "p": c.project_id,
            "t": tool["id"],
            "name": tool["name"],
            "step": c.step_key,
            "a": c.agent_id,
            "call": call_id,
            "sha": sha,
            "definition": tool["mcp"].definition_id if tool["kind"] == KIND_MCP else None,
        }
        scopes = [(RUN_SCOPE, c.run_limits)]
        if c.agent_id is not None and c.agent_limits is not None:
            scopes.append((agent_scope(str(c.agent_id)), c.agent_limits))
        try:
            async with self._e.begin() as conn:
                if (
                    tool["kind"] == KIND_MCP
                    and not tool["is_idempotent"]
                    and await mcp_runtime.repeats_unknown_call(conn, c.run_id, tool["id"], sha, call_id)
                ):
                    raise _Denied("tool.denied.indeterminate_replay")
                if (await conn.execute(_START, params)).first() is None:
                    status = (await conn.execute(_EXISTING, params)).scalar_one()
                    if status == "succeeded" and strict:
                        return [], _REPLAY_UNAVAILABLE
                    if status in ("succeeded", "failed") and not (strict and status == "failed"):
                        return [], "[this tool call already ran in an earlier attempt; it was not repeated]"
                    if status == "started" or status == "indeterminate":
                        if not tool["is_idempotent"]:  # D-8: outcome unknown and not safe to repeat
                            raise _Denied("tool.denied.indeterminate_replay")
                    await conn.execute(_RESTART, params)
                reservations = await bs.reserve_all(conn, str(c.run_id), scopes, Request(tool_calls=1))
        except BudgetExceededError:
            raise _Denied("tool.denied.budget") from None
        except UsageUnknownError:
            raise _Denied("tool.denied.usage_unknown") from None
        return reservations, None

    async def _record_denial(self, raw_id: Any, name: str, call_id: str, sha: str, code: str) -> None:
        c = self._ctx
        try:
            tid = UUID(str(raw_id))
        except ValueError:
            tid = None
        async with self._e.begin() as conn:
            if call_id:
                known = (
                    (
                        await conn.execute(
                            text("select 1 from tools where id = :t and project_id = :p"), {"t": tid, "p": c.project_id}
                        )
                    ).first()
                    if tid
                    else None
                )
                await conn.execute(
                    _DENIED,
                    {
                        "run": c.run_id,
                        "p": c.project_id,
                        "t": tid if known else None,
                        "name": name,
                        "step": c.step_key,
                        "a": c.agent_id,
                        "call": call_id,
                        "err": code,
                        "sha": sha,
                    },
                )
            await audit_service.record(
                conn,
                actor=c.principal_id,
                action="tool.invoke",
                target_type="tool",
                target_id=str(tid) if tid else None,
                project_id=c.project_id,
                outcome="denied",
                details={"run_id": str(c.run_id), "call_id": call_id, "tool": name, "reason": code, "input_sha256": sha},
            )


class HandoffGate:
    """One Handoff orchestration's control transfers, shared by its participants: how many were taken (capped by the
    workflow's limit), and whether the conversation is finished. MAF evaluates the termination condition (`finished`) before
    an agent runs and after an agent answered without handing off; while a transfer is under way its target has not
    answered yet, so the check before that target runs must not end the run."""

    def __init__(self, names: frozenset[str], limit: int, taken: int = 0) -> None:
        self.names, self.limit, self.taken = names, limit, taken
        self.exceeded = False
        self._pending = False

    def take(self) -> bool:
        """A transfer is requested. False (and `exceeded`) once the limit has been used up."""
        if self.taken >= self.limit:
            self.exceeded = True
            return False
        self.taken += 1
        self._pending = True
        return True

    def finished(self, conversation: Any) -> bool:
        if self.exceeded:
            return True
        if self._pending:
            self._pending = False
            return False
        last = conversation[-1] if conversation else None
        return bool(last is not None and last.role == "assistant" and (last.text or "").strip())


class AuthorizingFunctionMiddleware(FunctionMiddleware):
    """MAF adapter: agent tool calls. Never calls call_next; denials end the loop (spike S-6).

    The one exception is MAF's own Handoff control transfer: a function MAF generated (it carries no tool id) whose name is in
    `handoff_tools`, the allow-list built from the routes configured for this agent. MAF's handoff middleware, which runs
    after this one, answers it without executing anything. A project tool always carries an id, so one with the same name
    still goes through the gate."""

    def __init__(
        self,
        gate: ToolGate,
        state: RunFailureState,
        *,
        handoff_tools: frozenset[str] = frozenset(),
        handoffs: HandoffGate | None = None,
    ) -> None:
        self._gate, self._state, self._handoff_tools, self._handoffs = gate, state, handoff_tools, handoffs

    async def process(self, context, call_next) -> None:  # call_next: the skill loader only; db tools execute in the gate
        raw_id = (context.function.additional_properties or {}).get(TOOL_ID_KEY)
        # The skills provider's own loader is not a database tool. It only returns the text of a skill attached to this agent.
        # A database tool always carries an id, so one with the same name still goes through the gate.
        if raw_id is None and getattr(context.function, "name", None) == SkillsProvider.LOAD_SKILL_TOOL_NAME:
            await call_next()
            return
        # The built-in retrieval of upstream originals (maf/context/provider.py) is not a database tool either: it reads only
        # this run's own outputs, authorises each request itself, and has its own call limit and token budget.
        if raw_id == RETRIEVAL_TOOL_ID:
            await call_next()
            return
        if raw_id is None and getattr(context.function, "name", None) in self._handoff_tools:
            if not self._state.code and self._handoffs is not None and not self._handoffs.take():
                self._state.fail(ORCHESTRATION_LIMIT_EXCEEDED)  # the workflow's handoff limit is used up: the run fails
            if self._state.code:  # the run is ending: no control transfer either
                raise MiddlewareTermination(self._state.code, result=f"[tool call refused: {self._state.code}]")
            await call_next()
            return
        call_id = str(context.metadata.get("call_id") or "")
        args = context.arguments
        arguments = args.model_dump() if hasattr(args, "model_dump") else dict(args)
        try:
            context.result = (await self._gate.run(raw_id, getattr(context.function, "name", "?"), call_id, arguments)).content
        except ToolRefusedError as d:
            raise MiddlewareTermination(d.code, result=f"[tool call refused: {d.code}]") from None
