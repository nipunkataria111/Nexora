"""Read-only directory of users and roles for administrators (user:read / role:read, system scope). Searches escape LIKE
wildcards; lists are cursor-paged; nothing here mutates."""

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.project_service import like_escape
from nexus.core.errors import NotFoundError, ValidationFailedError

USER_STATUSES = ("pending", "approved", "rejected", "disabled")
USER_KINDS = ("user", "service")

_USER = """select u.id, u.kind, u.display_name, u.email, u.status, u.status_reason, u.created_at, u.last_login_at, u.row_version,
    coalesce((select jsonb_agg(jsonb_build_object('id', r.id, 'name', r.name) order by r.name)
              from system_role_assignments sa join roles r on r.id = sa.role_id
              where sa.user_id = u.id), '[]'::jsonb) as system_roles,
    (u.status = 'approved' and exists (select 1 from system_role_assignments sa join role_permissions rp on rp.role_id = sa.role_id
        join permissions p on p.id = rp.permission_id where sa.user_id = u.id and p.kind = 'platform_exception')) as is_platform_admin
    from users u"""


async def list_users(
    conn: AsyncConnection, *, limit: int, after: tuple[Any, UUID] | None, status: str | None, kind: str | None, search: str | None
) -> list[dict[str, Any]]:
    if status is not None and status not in USER_STATUSES:
        raise ValidationFailedError(f"status must be one of {list(USER_STATUSES)}")
    if kind is not None and kind not in USER_KINDS:
        raise ValidationFailedError(f"kind must be one of {list(USER_KINDS)}")
    rows = (
        (
            await conn.execute(
                text(
                    _USER
                    + """ where (cast(:st as text) is null or u.status = :st) and (cast(:k as text) is null or u.kind = :k)
                and (cast(:q as text) is null or u.display_name ilike :q escape '\\' or u.email ilike :q escape '\\')
                and (cast(:ts as timestamptz) is null or (u.created_at, u.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
                order by u.created_at, u.id limit :n"""
                ),
                {
                    "st": status,
                    "k": kind,
                    "q": f"%{like_escape(search)}%" if search else None,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit + 1,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def get_user(conn: AsyncConnection, user_id: UUID) -> dict[str, Any]:
    row = (await conn.execute(text(_USER + " where u.id = :u"), {"u": user_id})).mappings().first()
    if row is None:
        raise NotFoundError("user not found")
    ids = (
        await conn.execute(
            text("select issuer, subject, tenant_id from user_identities where user_id = :u order by issuer, subject"),
            {"u": user_id},
        )
    ).all()
    return {**row, "identities": [{"issuer": i[0], "subject": i[1], "tenantId": i[2]} for i in ids]}


async def user_memberships(conn: AsyncConnection, user_id: UUID) -> list[dict[str, Any]]:
    await get_user(conn, user_id)
    rows = (
        (
            await conn.execute(
                text("""select p.id as project_id, p.name, p.status as project_status, m.status, m.added_at,
                coalesce((select jsonb_agg(jsonb_build_object('id', r.id, 'name', r.name) order by r.name)
                          from project_member_roles mr join roles r on r.id = mr.role_id
                          where mr.membership_id = m.id), '[]'::jsonb) as roles
                from project_memberships m join projects p on p.id = m.project_id and p.deleted_at is null
                where m.user_id = :u order by p.name, p.id"""),
                {"u": user_id},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


_ROLE = """select r.id, r.name, r.scope, r.description, r.built_in, r.row_version, r.created_at,
    coalesce((select jsonb_agg(p.code order by p.code) from role_permissions rp
              join permissions p on p.id = rp.permission_id where rp.role_id = r.id), '[]'::jsonb) as permissions from roles r"""


async def list_roles(
    conn: AsyncConnection, *, limit: int, after: tuple[Any, UUID] | None, scope: str | None, search: str | None
) -> list[dict[str, Any]]:
    if scope is not None and scope not in ("system", "project"):
        raise ValidationFailedError("scope must be 'system' or 'project'")
    rows = (
        (
            await conn.execute(
                text(
                    _ROLE
                    + """ where r.managed_by is null and (cast(:s as text) is null or r.scope = :s)
                and (cast(:q as text) is null or r.name ilike :q escape '\\')
                and (cast(:ts as timestamptz) is null or (r.created_at, r.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
                order by r.created_at, r.id limit :n"""
                ),
                {
                    "s": scope,
                    "q": f"%{like_escape(search)}%" if search else None,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit + 1,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def role_assignments(
    conn: AsyncConnection, role_id: UUID, *, limit: int, after: tuple[Any, UUID] | None, project_id: UUID | None
) -> list[dict[str, Any]]:
    scope = (await conn.execute(text("select scope from roles where id = :r"), {"r": role_id})).scalar()
    if scope is None:
        raise NotFoundError("role not found")
    keyset = "(cast(:ts as timestamptz) is null or (assigned_at, user_id) > (cast(:ts as timestamptz), cast(:id as uuid)))"
    params = {"r": role_id, "p": project_id, "ts": after[0] if after else None, "id": after[1] if after else None, "n": limit + 1}
    if scope == "system":
        sql = f"""select user_id, null::uuid as project_id, assigned_at from system_role_assignments
                  where role_id = :r and {keyset} order by assigned_at, user_id limit :n"""  # noqa: S608
    else:
        sql = f"""select m.user_id, mr.project_id, mr.assigned_at from project_member_roles mr
                  join project_memberships m on m.id = mr.membership_id
                  join projects p on p.id = mr.project_id and p.deleted_at is null
                  where mr.role_id = :r and (cast(:p as uuid) is null or mr.project_id = :p)
                  and {keyset.replace("assigned_at", "mr.assigned_at").replace("user_id", "m.user_id")}
                  order by mr.assigned_at, m.user_id limit :n"""  # noqa: S608
    return [dict(r) for r in (await conn.execute(text(sql), params)).mappings().all()]
