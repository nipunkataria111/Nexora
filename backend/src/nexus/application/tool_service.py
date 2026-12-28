"""Project tool definitions. Every query carries project_id, so another project's tool is simply 'not found'."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, project_guard
from nexus.core.errors import ConflictError, NotFoundError, PreconditionFailedError, ValidationFailedError
from nexus.domain.mcp_lifecycle import KIND_MCP
from nexus.domain.tools import validate_parameters_schema, validate_tool
from nexus.infrastructure.egress import EgressPolicy

COLS = (
    "id, project_id, name, description, kind, target, parameters_schema, effect, result_shaping, enabled, timeout_seconds, "
    "max_retries, retry_base_delay_seconds, is_idempotent, requires_approval, secret_ref_id, version, row_version, "
    "created_at, updated_at, "
    "(select s.name from secret_refs s where s.id = tools.secret_ref_id) as credential_key"
)
_INSERT_KEYS = (
    "name",
    "description",
    "kind",
    "target",
    "effect",
    "result_shaping",
    "enabled",
    "timeout_seconds",
    "max_retries",
    "retry_base_delay_seconds",
    "is_idempotent",
    "requires_approval",
    "secret_ref_id",
)
EDITABLE = (
    "name",
    "description",
    "target",
    "parameters_schema",
    "effect",
    "result_shaping",
    "enabled",
    "timeout_seconds",
    "max_retries",
    "retry_base_delay_seconds",
    "is_idempotent",
    "requires_approval",
    "secret_ref_id",
)


def _require_editable(tool: dict[str, Any]) -> None:
    if tool["kind"] == KIND_MCP:
        raise ConflictError(
            "this tool comes from an integration; manage it on the Integrations screen (tool.managed_by_integration)"
        )


async def _check_secret_ref(conn: AsyncConnection, project_id: UUID, ref_id: UUID | None) -> None:
    if ref_id is None:
        return
    stmt = text("select 1 from secret_refs where id = :i and project_id = :p")
    ok = (await conn.execute(stmt, {"i": ref_id, "p": project_id})).first()
    if ok is None:
        raise ValidationFailedError("secretRefId does not reference a secret in this project")


async def secret_ref_id_by_name(conn: AsyncConnection, project_id: UUID, name: str) -> UUID:
    """`credentialKey`: the NAME of a secret reference saved in this project; never a vault secret name. The value is not
    echoed in the error, because someone may have typed the secret itself into that field."""
    stmt = text("select id from secret_refs where project_id = :p and name = :n")
    ref_id = (await conn.execute(stmt, {"p": project_id, "n": name})).scalar_one_or_none()
    if ref_id is None:
        raise ValidationFailedError(
            "credentialKey does not match a secret saved in this project: enter the name of a secret reference "
            "(not the secret itself), or leave it empty"
        )
    return ref_id


async def _validate(conn, egress: EgressPolicy, project_id: UUID, f: dict[str, Any], max_timeout: float) -> None:
    validate_tool(f, max_timeout_seconds=max_timeout)
    validate_parameters_schema(f["parameters_schema"])
    await egress.validate(f["target"])  # SSRF check at save time; repeated at every call
    await _check_secret_ref(conn, project_id, f.get("secret_ref_id"))


async def get_tool(conn: AsyncConnection, project_id: UUID, tool_id: UUID) -> dict[str, Any]:
    stmt = text(f"select {COLS} from tools where id = :i and project_id = :p and deleted_at is null")  # noqa: S608 (constant)
    r = (await conn.execute(stmt, {"i": tool_id, "p": project_id})).mappings().first()
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def list_tools(conn: AsyncConnection, project_id: UUID, limit: int, after, kind: str | None, enabled: bool | None):
    stmt = text(f"""select {COLS} from tools where project_id = :p and deleted_at is null
        and (cast(:k as text) is null or kind = :k) and (cast(:e as boolean) is null or enabled = :e)
        and (cast(:ts as timestamptz) is null or (created_at, id) > (cast(:ts as timestamptz), cast(:id as uuid)))
        order by created_at, id limit :n""")  # noqa: S608 (constant column list)
    rows = (
        (
            await conn.execute(
                stmt,
                {
                    "p": project_id,
                    "k": kind,
                    "e": enabled,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def create_tool(
    conn: AsyncConnection,
    egress: EgressPolicy,
    *,
    actor: UUID,
    project_id: UUID,
    fields: dict[str, Any],
    max_timeout: float,
    request_id: str | None = None,
) -> UUID:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await _validate(conn, egress, project_id, fields, max_timeout)
    try:
        tool_id = (
            await conn.execute(
                text("""
            insert into tools (project_id, name, description, kind, target, parameters_schema, effect, result_shaping, enabled,
                timeout_seconds, max_retries, retry_base_delay_seconds, is_idempotent, requires_approval, secret_ref_id,
                created_by, updated_by)
            values (:p, :name, :description, :kind, :target, cast(:schema as jsonb), :effect, :result_shaping, :enabled,
                :timeout_seconds, :max_retries, :retry_base_delay_seconds, :is_idempotent, :requires_approval, :secret_ref_id,
                :a, :a) returning id"""),
                {
                    "p": project_id,
                    "a": actor,
                    "schema": json.dumps(fields["parameters_schema"]),
                    **{k: fields.get(k) for k in _INSERT_KEYS},
                },
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a tool named '{fields['name']}' already exists in this project") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="tool.create",
        target_type="tool",
        target_id=str(tool_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": fields["name"], "kind": fields["kind"], "effect": fields["effect"]},
    )
    await conn.commit()
    return tool_id


async def update_tool(
    conn: AsyncConnection,
    egress: EgressPolicy,
    *,
    actor: UUID,
    project_id: UUID,
    tool_id: UUID,
    expected_version: int,
    changes: dict[str, Any],
    max_timeout: float,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    cur = await get_tool(conn, project_id, tool_id)
    _require_editable(cur)
    if cur["row_version"] != expected_version:
        raise PreconditionFailedError("tool was modified by someone else")
    if set(changes) - set(EDITABLE):
        raise ValidationFailedError("unsupported fields in update")
    merged = {**cur, **changes}
    await _validate(conn, egress, project_id, merged, max_timeout)
    try:
        await conn.execute(
            text("""
            update tools set name=:name, description=:description, target=:target, parameters_schema=cast(:schema as jsonb),
                effect=:effect, result_shaping=:result_shaping, enabled=:enabled, timeout_seconds=:timeout_seconds,
                max_retries=:max_retries, retry_base_delay_seconds=:retry_base_delay_seconds, is_idempotent=:is_idempotent,
                requires_approval=:requires_approval, secret_ref_id=:secret_ref_id, version = version + 1,
                row_version = row_version + 1, updated_by=:a
            where id=:i and project_id=:p and row_version=:v"""),
            {
                **{k: merged[k] for k in EDITABLE if k != "parameters_schema"},
                "schema": json.dumps(merged["parameters_schema"]),
                "a": actor,
                "i": tool_id,
                "p": project_id,
                "v": expected_version,
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("a tool with that name already exists in this project") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="tool.update",
        target_type="tool",
        target_id=str(tool_id),
        project_id=project_id,
        request_id=request_id,
        details={"fields": sorted(changes)},
    )
    await conn.commit()


async def delete_tool(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, tool_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    _require_editable(await get_tool(conn, project_id, tool_id))
    in_use = (
        await conn.execute(
            text("""
        select (select count(*) from agent_tools at join agents a on a.id = at.agent_id
                where at.tool_id = :t and a.deleted_at is null)
             + (select count(*) from workflow_steps s join workflows w on w.id = s.workflow_id
                where s.tool_id = :t and w.deleted_at is null)"""),
            {"t": tool_id},
        )
    ).scalar_one()
    if in_use:
        raise ConflictError("tool is used by agents or workflow steps (tool.in_use)")
    await conn.execute(
        text("update tools set deleted_at = now(), enabled = false, secret_ref_id = null where id = :t and project_id = :p"),
        {"t": tool_id, "p": project_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="tool.delete",
        target_type="tool",
        target_id=str(tool_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()
