"""The system safety ceilings: one row, filled by an administrator (decisions N-3, N-52). Runs read it on every submission, so
a change applies to the NEXT run; a run already started keeps its immutable snapshot."""

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service
from nexus.domain.system_limits import KEEP_WHEN_OMITTED, LIMIT_FIELDS, validate_system_limits

_COLUMNS = ", ".join(LIMIT_FIELDS)
_READ = text(f"select {_COLUMNS}, updated_at from system_limits where id = 1")  # noqa: S608 - constant column list
_WRITE = text(
    "update system_limits set "  # noqa: S608 - constant column list
    + ", ".join(f"{name} = :{name}" for name in LIMIT_FIELDS)
    + ", updated_by = :actor, updated_at = now() where id = 1"
)

# Where each limit is also used, so lowering it can say how many saved agents / projects now exceed it.
_USERS: tuple[tuple[str, str, str, str], ...] = (
    ("max_output_tokens", "agents", "max_output_tokens", "deleted_at is null"),
    ("max_run_tokens", "agents", "max_tokens", "deleted_at is null"),
    ("max_run_cost", "agents", "max_cost", "deleted_at is null"),
    ("max_turns", "agents", "max_turns", "deleted_at is null"),
    ("max_tool_calls", "agents", "max_tool_calls", "deleted_at is null"),
    ("max_temperature", "agents", "temperature", "deleted_at is null"),
    ("max_concurrent_runs", "project_settings", "max_concurrent_runs", "true"),
)


async def get_limits(conn: AsyncConnection) -> dict[str, Any]:
    """Every limit (None = not configured) and when they were last saved."""
    row = (await conn.execute(_READ)).mappings().first()
    return dict(row) if row else {**dict.fromkeys(LIMIT_FIELDS), "updated_at": None}


async def _exceeding(conn: AsyncConnection, limits: dict[str, Any]) -> list[dict[str, Any]]:
    """Saved values above the limits just set: their next run is refused until they are lowered or the limit is raised."""
    out: list[dict[str, Any]] = []
    for limit, table, column, condition in _USERS:
        if limits[limit] is None:
            continue
        count = (
            await conn.execute(
                text(f"select count(*) from {table} where {column} > :v and {condition}"),  # noqa: S608 - constants above
                {"v": limits[limit]},
            )
        ).scalar_one()
        if count:
            out.append({"limit": limit, "count": count, "kind": "projects" if table == "project_settings" else "agents"})
    return out


async def update_limits(
    conn: AsyncConnection, *, actor: UUID, values: dict[str, Any], request_id: str | None = None
) -> dict[str, Any]:
    """Replaces all limits. Raises ValidationFailedError listing every problem; nothing is saved then."""
    before = await get_limits(conn)
    new = validate_system_limits({**{k: before[k] for k in KEEP_WHEN_OMITTED if k not in values}, **values})
    await conn.execute(_WRITE, {**new, "actor": actor})
    await audit_service.record(
        conn,
        actor=actor,
        action="system_limits.update",
        target_type="system_limits",
        target_id="1",
        request_id=request_id,
        details={"before": _plain({k: before[k] for k in LIMIT_FIELDS}), "after": _plain(new)},
    )
    warnings = await _exceeding(conn, new)
    await conn.commit()
    return {**await get_limits(conn), "warnings": warnings}


def _plain(limits: dict[str, Any]) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in limits.items()}
