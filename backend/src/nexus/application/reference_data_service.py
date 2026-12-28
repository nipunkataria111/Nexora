"""Reference data a project can be labelled with: domains and tenants. Both are labels only (Q-6): neither grants access nor
isolates data. Entries can be listed, added and deleted (there is no rename). One that a project uses cannot be deleted, so a
project never points at a missing entry."""

from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service
from nexus.core.errors import ConflictError, NotFoundError, ValidationFailedError

MAX_NAME = 120


class ReferenceKind(StrEnum):
    DOMAIN = "domain"
    TENANT = "tenant"


# Closed sets: the only table and column names ever placed into the SQL below.
TABLES = {ReferenceKind.DOMAIN: "domains", ReferenceKind.TENANT: "tenants"}
PROJECT_COLUMNS = {ReferenceKind.DOMAIN: "domain_id", ReferenceKind.TENANT: "tenant_id"}


def validate_name(name: Any) -> str:
    """Pure. Returns the trimmed name; raises ValidationFailedError."""
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME:
        raise ValidationFailedError(f"name is required (1-{MAX_NAME} characters)")
    return name.strip()


async def list_all(conn: AsyncConnection, kind: ReferenceKind) -> list[dict[str, Any]]:
    rows = await conn.execute(text(f"select id, name from {TABLES[kind]} order by lower(name), id"))  # noqa: S608
    return [dict(r) for r in rows.mappings().all()]


async def create(
    conn: AsyncConnection, *, actor: UUID, kind: ReferenceKind, name: str, request_id: str | None = None
) -> dict[str, Any]:
    """Row + audit row in one transaction. Names are unique ignoring case: the lock serialises concurrent creators, because the
    database constraint only refuses an identical spelling."""
    cleaned = validate_name(name)
    table = TABLES[kind]
    try:
        await conn.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"reference:{table}"})
        taken = await conn.execute(text(f"select 1 from {table} where lower(name) = lower(:n)"), {"n": cleaned})  # noqa: S608
        if taken.first() is not None:
            raise ConflictError(f"a {kind} with this name already exists ({kind}.name_taken)")
        row = (
            (await conn.execute(text(f"insert into {table} (name) values (:n) returning id, name"), {"n": cleaned}))  # noqa: S608
            .mappings()
            .one()
        )
        await audit_service.record(
            conn,
            actor=actor,
            action=f"{kind}.create",
            target_type=str(kind),
            target_id=str(row["id"]),
            request_id=request_id,
            details={"name": row["name"]},
        )
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
    return dict(row)


async def delete(
    conn: AsyncConnection, *, actor: UUID, kind: ReferenceKind, item_id: UUID, request_id: str | None = None
) -> None:
    """Refused (409) while a project uses the entry, whatever that project's status. Soft-deleted projects do not count: nobody
    can see or edit them, so they would block the delete for good; the entry is cleared from them and the audit row names them.
    The row lock makes this wait for a project being saved with the entry (project_service holds a key-share lock on it)."""
    table, column = TABLES[kind], PROJECT_COLUMNS[kind]
    try:
        found = await conn.execute(text(f"select name from {table} where id = :i for update"), {"i": item_id})  # noqa: S608
        name = found.scalar()
        if name is None:
            raise NotFoundError(f"{kind} not found")
        in_use = (
            await conn.execute(
                text(f"select count(*) from projects where {column} = :i and deleted_at is null"),  # noqa: S608
                {"i": item_id},
            )
        ).scalar_one()
        if in_use:
            raise ConflictError(f"the {kind} is used by {in_use} project(s); remove it from them first ({kind}.in_use)")
        cleared = await conn.execute(
            text(f"update projects set {column} = null where {column} = :i returning id"),  # noqa: S608
            {"i": item_id},
        )
        cleared_ids = sorted(str(r[0]) for r in cleared.all())
        await conn.execute(text(f"delete from {table} where id = :i"), {"i": item_id})  # noqa: S608
        await audit_service.record(
            conn,
            actor=actor,
            action=f"{kind}.delete",
            target_type=str(kind),
            target_id=str(item_id),
            request_id=request_id,
            details={"name": name, "clearedFromDeletedProjects": cleared_ids},
        )
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
