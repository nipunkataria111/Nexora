"""Project membership. Every mutation: serialised per project (project row lock, the same one role changes use), grant-subset
checked (you cannot hand out, or take away, permissions you do not hold unless you hold the privileged-grant permission), protected by the
last-project-administrator rule (whoever can govern the project: an action in the registry, not a role name), audited, and
bumps the project's authz epoch. Members are addressed by user id only: e-mail is an
unverified claim (R-03), so add-by-e-mail is NOT built (decision N-26)."""

from collections.abc import Collection
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, mcp_store, project_guard
from nexus.application.project_service import like_escape
from nexus.application.rbac_service import (
    _lock_project,
    _role_permissions,
    _subset,
    is_privileged,
    refuse_managed_role,
    refuse_service_target,
)
from nexus.authz import engine as authz_engine
from nexus.authz.registry import get_registry
from nexus.core.errors import ConflictError, NotFoundError, ValidationFailedError

MEMBER_STATUSES = ("active", "suspended")
MAX_ROLES = 20

_MEMBER_SQL = """
    select m.id as membership_id, m.user_id, u.display_name, u.email, m.status, m.added_at, u.status as user_status,
      coalesce((select jsonb_agg(jsonb_build_object('id', r.id, 'name', r.name) order by r.name)
                from project_member_roles mr join roles r on r.id = mr.role_id
                where mr.membership_id = m.id), '[]'::jsonb) as roles
    from project_memberships m join users u on u.id = m.user_id"""


async def _role_ids(conn: AsyncConnection, project_id: UUID, ids: Collection[UUID]) -> dict[UUID, tuple[str, frozenset[str]]]:
    """Validates a role-id list: distinct, bounded, all PROJECT-scope roles. Returns id -> (name, permissions)."""
    ids = list(ids)
    if len(ids) > MAX_ROLES or len(set(ids)) != len(ids):
        raise ValidationFailedError(f"roleIds must be at most {MAX_ROLES} distinct ids")
    out: dict[UUID, tuple[str, frozenset[str]]] = {}
    for rid in ids:
        row = (await conn.execute(text("select name, scope, managed_by from roles where id = :r"), {"r": rid})).first()
        if row is None or row[1] != "project":
            raise ValidationFailedError("every roleId must be an existing project-scope role")
        refuse_managed_role(row[2])
        out[rid] = (row[0], await _role_permissions(conn, rid))
    return out


async def _get_member(conn: AsyncConnection, project_id: UUID, user_id: UUID) -> dict[str, Any]:
    row = (
        (await conn.execute(text(_MEMBER_SQL + " where m.project_id = :p and m.user_id = :u"), {"p": project_id, "u": user_id}))
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("not found")
    return dict(row)


async def list_members(
    conn: AsyncConnection, project_id: UUID, *, limit: int, after: tuple[Any, UUID] | None, search: str | None
) -> list[dict[str, Any]]:
    rows = (
        (
            await conn.execute(
                text(
                    _MEMBER_SQL
                    + """ where m.project_id = :p and (cast(:q as text) is null or u.display_name ilike :q escape '\\'
                    or u.email ilike :q escape '\\')
                    and (cast(:ts as timestamptz) is null or (m.added_at, m.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
                    order by m.added_at, m.id limit :n"""
                ),
                {
                    "p": project_id,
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


async def member_roles(conn: AsyncConnection, project_id: UUID, user_id: UUID) -> list[dict[str, Any]]:
    return (await _get_member(conn, project_id, user_id))["roles"]


async def _target_user(conn: AsyncConnection, user_id: UUID) -> None:
    """Only approved users can be added. Unknown and not-approved are indistinguishable to the caller."""
    st = (await conn.execute(text("select status from users where id = :u"), {"u": user_id})).scalar()
    if st != "approved":
        raise NotFoundError("user not found or not eligible")


async def add_member(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    user_id: UUID,
    role_ids: Collection[UUID],
    request_id: str | None = None,
) -> dict[str, Any]:
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    await refuse_service_target(conn, user_id)
    await _target_user(conn, user_id)
    roles = await _role_ids(conn, project_id, role_ids)
    privileged = await is_privileged(conn, actor)
    for _name, perms in roles.values():
        _subset(actor_permissions, perms, privileged)
    existing = (
        await conn.execute(
            text("select 1 from project_memberships where project_id = :p and user_id = :u"), {"p": project_id, "u": user_id}
        )
    ).first()
    if existing:
        await conn.rollback()
        raise ConflictError("the user is already a member of this project (member.exists)")
    mid = (
        await conn.execute(
            text("insert into project_memberships (project_id, user_id, added_by) values (:p, :u, :a) returning id"),
            {"p": project_id, "u": user_id, "a": actor},
        )
    ).scalar_one()
    for rid in roles:
        await conn.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id, assigned_by) values (:m, :r, :p, :a)"),
            {"m": mid, "r": rid, "p": project_id, "a": actor},
        )
    await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="member.add",
        target_type="user",
        target_id=str(user_id),
        project_id=project_id,
        request_id=request_id,
        details={"roles": sorted(n for n, _ in roles.values())},
    )
    await conn.commit()
    return await _get_member(conn, project_id, user_id)


async def admin_assign_member(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    user_id: UUID,
    role_ids: Collection[UUID],
    request_id: str | None = None,
) -> bool:
    """System-administrator onboarding: put a pending, rejected or approved user into any project with (at least) the given roles,
    without the administrator being a member of that project. This is what lets an administrator add a new (or previously
    rejected, N-59) user to a project and approve the account afterwards. Disabled accounts are refused: they are re-enabled.
    Additive: roles already held are kept, nothing is taken away. The caller must be a system administrator (the router
    guarantees it); the grant-subset rule is still applied, and is satisfied by `role:assign_privileged`, which that role holds.
    Returns True when the membership was created."""
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    await refuse_service_target(conn, user_id)
    st = (await conn.execute(text("select status from users where id = :u"), {"u": user_id})).scalar()
    if st not in ("pending", "rejected", "approved"):  # disabled / unknown are indistinguishable to the caller
        raise NotFoundError("user not found or not eligible")
    wanted = await _role_ids(conn, project_id, role_ids)
    privileged = await is_privileged(conn, actor)
    for _name, perms in wanted.values():
        _subset(frozenset(), perms, privileged)
    cur = (
        await conn.execute(
            text("select id from project_memberships where project_id = :p and user_id = :u for update"),
            {"p": project_id, "u": user_id},
        )
    ).first()
    created = cur is None
    if created:
        mid = (
            await conn.execute(
                text("insert into project_memberships (project_id, user_id, added_by) values (:p, :u, :a) returning id"),
                {"p": project_id, "u": user_id, "a": actor},
            )
        ).scalar_one()
        have: set[UUID] = set()
    else:
        mid = cur[0]
        have = {
            r[0]
            for r in (
                await conn.execute(text("select role_id from project_member_roles where membership_id = :m"), {"m": mid})
            ).all()
        }
    added = {r: v for r, v in wanted.items() if r not in have}
    for rid in added:
        await conn.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id, assigned_by) values (:m, :r, :p, :a)"),
            {"m": mid, "r": rid, "p": project_id, "a": actor},
        )
    if created or added:
        await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
        await audit_service.record(
            conn,
            actor=actor,
            action="member.add" if created else "member.update",
            target_type="user",
            target_id=str(user_id),
            project_id=project_id,
            request_id=request_id,
            details={"added": sorted(n for n, _ in added.values()), "userStatus": st, "via": "admin"},
        )
    await conn.commit()
    return created


async def replace_member(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    user_id: UUID,
    role_ids: Collection[UUID],
    status: str | None,
    request_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Atomic upsert: membership + its COMPLETE role set. Returns (member, created)."""
    if status is not None and status not in MEMBER_STATUSES:
        raise ValidationFailedError(f"status must be one of {list(MEMBER_STATUSES)}")
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    await refuse_service_target(conn, user_id)
    wanted = await _role_ids(conn, project_id, role_ids)
    privileged = await is_privileged(conn, actor)
    cur = (
        await conn.execute(
            text("select id, status from project_memberships where project_id = :p and user_id = :u for update"),
            {"p": project_id, "u": user_id},
        )
    ).first()
    created = cur is None
    if created:
        await _target_user(conn, user_id)
        mid = (
            await conn.execute(
                text(
                    "insert into project_memberships (project_id, user_id, added_by, status) values (:p, :u, :a, :s) returning id"
                ),
                {"p": project_id, "u": user_id, "a": actor, "s": status or "active"},
            )
        ).scalar_one()
        old: dict[UUID, tuple[str, frozenset[str]]] = {}
    else:
        mid = cur[0]
        have = [
            r[0]
            for r in (
                await conn.execute(text("select role_id from project_member_roles where membership_id = :m"), {"m": mid})
            ).all()
        ]
        old = await _role_ids(conn, project_id, have)
    added = {r: v for r, v in wanted.items() if r not in old}
    removed = {r: v for r, v in old.items() if r not in wanted}
    for _n, perms in [*added.values(), *removed.values()]:  # neither grant nor take away what you do not hold
        _subset(actor_permissions, perms, privileged)
    new_status = status or (cur[1] if cur else "active")
    registry = await get_registry(conn)
    was_admin = cur is not None and cur[1] == "active" and await authz_engine.membership_governs(conn, registry, mid)
    stays_admin = new_status == "active" and authz_engine.role_codes_govern(
        registry, {c for _n, perms in wanted.values() for c in perms}
    )
    if (
        not created
        and was_admin
        and not stays_admin
        and await authz_engine.project_governors(conn, registry, project_id, excluding_membership=mid) == 0
    ):
        await conn.rollback()
        raise ConflictError("this would leave the project without an administrator (project.last_admin)")
    destroyed = 0
    if not created and new_status != cur[1]:
        await conn.execute(text("update project_memberships set status = :s where id = :m"), {"s": new_status, "m": mid})
        if new_status != "active":  # disabled in this project: what they connected here goes with it
            destroyed = await mcp_store.destroy_user_credentials(conn, actor=actor, user_id=user_id, project_id=project_id)
    for rid in removed:
        await conn.execute(
            text("delete from project_member_roles where membership_id = :m and role_id = :r"), {"m": mid, "r": rid}
        )
    for rid in added:
        await conn.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id, assigned_by) values (:m, :r, :p, :a)"),
            {"m": mid, "r": rid, "p": project_id, "a": actor},
        )
    if created or added or removed or (cur and new_status != cur[1]):
        await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
        await audit_service.record(
            conn,
            actor=actor,
            action="member.add" if created else "member.update",
            target_type="user",
            target_id=str(user_id),
            project_id=project_id,
            request_id=request_id,
            details={
                "status": new_status,
                "added": sorted(n for n, _ in added.values()),
                "removed": sorted(n for n, _ in removed.values()),
                **({"destroyed_credentials": destroyed} if destroyed else {}),
            },
        )
    await conn.commit()
    return await _get_member(conn, project_id, user_id), created


async def remove_member(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    user_id: UUID,
    request_id: str | None = None,
) -> None:
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    await refuse_service_target(conn, user_id)
    cur = (
        await conn.execute(
            text("select id, status from project_memberships where project_id = :p and user_id = :u for update"),
            {"p": project_id, "u": user_id},
        )
    ).first()
    if cur is None:
        await conn.rollback()
        raise NotFoundError("not found")
    mid = cur[0]
    have = [
        r[0]
        for r in (await conn.execute(text("select role_id from project_member_roles where membership_id = :m"), {"m": mid})).all()
    ]
    held = await _role_ids(conn, project_id, have)
    privileged = await is_privileged(conn, actor)
    for _n, perms in held.values():
        _subset(actor_permissions, perms, privileged)
    registry = await get_registry(conn)
    if (
        cur[1] == "active"
        and await authz_engine.membership_governs(conn, registry, mid)
        and await authz_engine.project_governors(conn, registry, project_id, excluding_membership=mid) == 0
    ):
        await conn.rollback()
        raise ConflictError("cannot remove the last project administrator (project.last_admin)")
    await conn.execute(text("delete from project_member_roles where membership_id = :m"), {"m": mid})
    await conn.execute(text("delete from project_memberships where id = :m"), {"m": mid})
    destroyed = await mcp_store.destroy_user_credentials(conn, actor=actor, user_id=user_id, project_id=project_id)
    await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="member.remove",
        target_type="user",
        target_id=str(user_id),
        project_id=project_id,
        request_id=request_id,
        details={"roles": sorted(n for n, _ in held.values()), **({"destroyed_credentials": destroyed} if destroyed else {})},
    )
    await conn.commit()
