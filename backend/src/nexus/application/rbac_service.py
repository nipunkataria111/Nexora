"""Roles, role assignment and membership roles. Escalation controls live here:
grant-subset rule (for what you hand out AND what you take away), separate system_admin:grant, built-in roles editable under the same
rules, last-administrator protection (serialised by locks so concurrent removals cannot leave zero administrators). Every
change bumps authz epochs and writes audit rows.

No role is recognised by name: "privileged" is the registry's grant-bypass permission, "administrator" is the platform-administration action,
a project's "administrator" is whoever can perform the project-governing action, and a role owned by another subsystem has `managed_by` set.
"""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, project_guard
from nexus.application.identity_service import holds_platform_admin, lock_system_admins, other_active_system_admins
from nexus.authz import engine as authz_engine
from nexus.authz.registry import get_registry
from nexus.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionRequiredError,
    PreconditionFailedError,
    ValidationFailedError,
)
from nexus.domain.api_keys import RESERVED_ROLE_PREFIX
from nexus.domain.auth import GrantSubsetError, check_grant_subset


async def system_permissions(conn: AsyncConnection, user: UUID) -> frozenset[str]:
    return await authz_engine.system_permissions(conn, user)


async def is_privileged(conn: AsyncConnection, actor: UUID) -> bool:
    """Does the actor hold the permission that lifts the 'only hand out what you hold' rule? (registry kind `grant_bypass`)"""
    return (await get_registry(conn)).is_privileged(await system_permissions(conn, actor))


async def project_permissions_anywhere(conn: AsyncConnection, user: UUID) -> frozenset[str]:
    rows = await conn.execute(
        text("""
        select distinct p.code from project_memberships m join project_member_roles mr on mr.membership_id = m.id
        join role_permissions rp on rp.role_id = mr.role_id join permissions p on p.id = rp.permission_id and p.scope = 'project'
        where m.user_id = :u and m.status = 'active'"""),
        {"u": user},
    )
    return frozenset(r[0] for r in rows)


async def _role(conn: AsyncConnection, role_id: UUID):
    row = (
        await conn.execute(
            text("select id, name, scope, built_in, row_version, managed_by from roles where id = :r"), {"r": role_id}
        )
    ).first()
    if row is None:
        raise NotFoundError("role not found")
    return row


def refuse_managed_role(managed_by: str | None) -> None:
    """Roles owned by another subsystem (per-API-key roles) are created and destroyed only by it: editing or handing them out would let a
    key exceed the scopes it was issued with. Decided by the `managed_by` column, never by a name."""
    if managed_by:
        raise ConflictError("this role belongs to an API key and is managed with it (role.managed)")


def refuse_reserved_name(name: str) -> None:
    """The managed-role namespace is reserved at CREATION so nobody can mint a look-alike (a naming rule, not an authorization decision)."""
    if name.lower().startswith(RESERVED_ROLE_PREFIX):
        raise ConflictError("this name is reserved for API-key roles (role.managed)")


async def refuse_service_target(conn: AsyncConnection, user_id: UUID) -> None:
    """API-key principals (users.kind = 'service') get exactly the key's scopes and nothing else: no member or role endpoint may
    touch them."""
    if (await conn.execute(text("select kind from users where id = :u"), {"u": user_id})).scalar() == "service":
        raise ConflictError("API-key principals are managed through the api-keys endpoints (member.service_principal)")


async def _role_permissions(conn: AsyncConnection, role_id: UUID) -> frozenset[str]:
    rows = await conn.execute(
        text("select p.code from role_permissions rp join permissions p on p.id = rp.permission_id where rp.role_id = :r"),
        {"r": role_id},
    )
    return frozenset(r[0] for r in rows)


def _subset(held: Collection[str], granted: Collection[str], privileged: bool) -> None:
    try:
        check_grant_subset(held, granted, privileged=privileged)
    except GrantSubsetError as e:
        raise PermissionRequiredError(f"cannot grant permissions you do not hold: {', '.join(e.missing)}") from None


async def _codes_for_scope(conn: AsyncConnection, scope: str, codes: Collection[str]) -> dict[str, UUID]:
    rows = (await conn.execute(text("select code, id, scope from permissions where code = any(:c)"), {"c": list(codes)})).all()
    found = {r[0]: r for r in rows}
    unknown = sorted(set(codes) - set(found))
    wrong = sorted(c for c, r in found.items() if r[2] != scope)
    if unknown or wrong:
        raise ValidationFailedError(f"unknown permissions: {unknown}; wrong scope for a {scope} role: {wrong}")
    return {c: r[1] for c, r in found.items()}


async def _keep_a_platform_administrator(
    conn: AsyncConnection, role_id: UUID, scope: str, new_codes: Collection[str] | None
) -> None:
    """A system role edit (new permission set) or delete (None) is refused when it would leave nobody able to administer the platform.
    Built-in roles can be changed like any other; this is what keeps that from locking everyone out."""
    if scope != "system":
        return
    await lock_system_admins(conn)
    registry = await get_registry(conn)
    if await authz_engine.platform_holders(conn, registry) and not await authz_engine.platform_holders_after_role_change(
        conn, registry, role_id, new_codes
    ):
        raise ConflictError("this would leave nobody able to administer the platform (role.last_administrator)")


async def create_role(
    conn: AsyncConnection,
    *,
    actor: UUID,
    name: str,
    scope: str,
    description: str,
    permissions: Collection[str],
    request_id: str | None = None,
) -> UUID:
    refuse_reserved_name(name.strip())
    ids = await _codes_for_scope(conn, scope, permissions)
    held = await (system_permissions(conn, actor) if scope == "system" else project_permissions_anywhere(conn, actor))
    _subset(held, permissions, await is_privileged(conn, actor))
    try:
        role_id = (
            await conn.execute(
                text("""
            insert into roles (name, normalized_name, scope, description) values (:n, lower(:n), :s, :d) returning id"""),
                {"n": name.strip(), "s": scope, "d": description},
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a {scope} role named '{name}' already exists") from None
    for pid in ids.values():
        await conn.execute(
            text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) values (:r, :s, :p, :s)"),
            {"r": role_id, "s": scope, "p": pid},
        )
    await audit_service.record(
        conn,
        actor=actor,
        action="role.create",
        target_type="role",
        target_id=str(role_id),
        request_id=request_id,
        details={"name": name, "scope": scope, "permissions": sorted(permissions)},
    )
    await conn.commit()
    return role_id


async def update_role(
    conn: AsyncConnection,
    *,
    actor: UUID,
    role_id: UUID,
    expected_version: int,
    permissions: Collection[str] | None,
    description: str | None,
    request_id: str | None = None,
) -> int:
    _, name, scope, _, version, managed_by = await _role(conn, role_id)
    refuse_managed_role(managed_by)
    if version != expected_version:
        raise PreconditionFailedError("role was modified by someone else")
    if permissions is not None:
        ids = await _codes_for_scope(conn, scope, permissions)
        await _keep_a_platform_administrator(conn, role_id, scope, permissions)
        held = await (system_permissions(conn, actor) if scope == "system" else project_permissions_anywhere(conn, actor))
        current = await _role_permissions(conn, role_id)
        # BUG-03: you may neither ADD nor REMOVE authority you do not hold (removing it would strip other people's access)
        _subset(held, set(permissions) ^ current, await is_privileged(conn, actor))
        await conn.execute(text("delete from role_permissions where role_id = :r"), {"r": role_id})
        for pid in ids.values():
            await conn.execute(
                text(
                    "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) values (:r, :s, :p, :s)"
                ),
                {"r": role_id, "s": scope, "p": pid},
            )
    new_version = (
        await conn.execute(
            text("""
        update roles set description = coalesce(:d, description), row_version = row_version + 1
        where id = :r and row_version = :v returning row_version"""),
            {"d": description, "r": role_id, "v": version},
        )
    ).scalar_one()
    await _bump_epochs_for_role(conn, role_id, scope)
    await audit_service.record(
        conn,
        actor=actor,
        action="role.update",
        target_type="role",
        target_id=str(role_id),
        request_id=request_id,
        details={"permissions": None if permissions is None else sorted(permissions)},
    )
    await conn.commit()
    return new_version


async def delete_role(conn: AsyncConnection, *, actor: UUID, role_id: UUID, request_id: str | None = None) -> None:
    _, name, scope, _, _, managed_by = await _role(conn, role_id)
    refuse_managed_role(managed_by)
    held = await (system_permissions(conn, actor) if scope == "system" else project_permissions_anywhere(conn, actor))
    _subset(held, await _role_permissions(conn, role_id), await is_privileged(conn, actor))  # same rule as editing it
    designated = (await conn.execute(text("select 1 from role_designations where role_id = :r"), {"r": role_id})).first()
    if designated:
        raise ConflictError(
            "role is the one new administrators or project creators receive and cannot be deleted (role.designated)"
        )
    await _keep_a_platform_administrator(conn, role_id, scope, None)
    in_use = (
        await conn.execute(
            text("""select 1 from workflow_roles wr join workflows w on w.id = wr.workflow_id
                    where wr.role_id = :r and w.deleted_at is null limit 1"""),
            {"r": role_id},
        )
    ).first()
    if in_use:
        raise ConflictError("role is assigned to workflows and cannot be deleted (role.in_use)")
    in_phase = (await conn.execute(text("select 1 from project_phase_roles where role_id = :r limit 1"), {"r": role_id})).first()
    if in_phase:
        raise ConflictError("role is assigned to project phases and cannot be deleted (role.in_use)")
    # deleted workflows keep their history restricted (role_restricted stays set); only the dead link goes
    await conn.execute(text("delete from workflow_roles where role_id = :r"), {"r": role_id})
    try:
        await conn.execute(text("delete from roles where id = :r"), {"r": role_id})
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("role is assigned to users and cannot be deleted (role.in_use)") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="role.delete",
        target_type="role",
        target_id=str(role_id),
        request_id=request_id,
        details={"name": name},
    )
    await conn.commit()


async def _bump_epochs_for_role(conn: AsyncConnection, role_id: UUID, scope: str) -> None:
    if scope == "system":
        await conn.execute(
            text(
                "update users set authz_epoch = authz_epoch + 1 where id in "
                "(select user_id from system_role_assignments where role_id = :r)"
            ),
            {"r": role_id},
        )
    else:
        await conn.execute(
            text(
                "update projects set authz_epoch = authz_epoch + 1 where id in "
                "(select project_id from project_member_roles where role_id = :r)"
            ),
            {"r": role_id},
        )


async def assign_system_role(
    conn: AsyncConnection, *, actor: UUID, target: UUID, role_id: UUID, request_id: str | None = None
) -> None:
    """Caller must already hold system_admin:grant (route dependency); grant-subset rule still applies."""
    await lock_system_admins(conn)
    _, name, scope, _, _, _ = await _role(conn, role_id)
    if scope != "system":
        raise ValidationFailedError("not a system role")
    status = (await conn.execute(text("select status from users where id = :u"), {"u": target})).scalar_one_or_none()
    if status is None:
        raise NotFoundError("user not found")
    if status != "approved":
        raise ConflictError("only approved users can hold a system role")
    _subset(await system_permissions(conn, actor), await _role_permissions(conn, role_id), await is_privileged(conn, actor))
    await conn.execute(
        text("insert into system_role_assignments (user_id, role_id, assigned_by) values (:u, :r, :a) on conflict do nothing"),
        {"u": target, "r": role_id, "a": actor},
    )
    await conn.execute(text("update users set authz_epoch = authz_epoch + 1 where id = :u"), {"u": target})
    await audit_service.record(
        conn,
        actor=actor,
        action="system_role.assign",
        target_type="user",
        target_id=str(target),
        request_id=request_id,
        details={"role": name},
    )
    await conn.commit()


async def remove_system_role(
    conn: AsyncConnection, *, actor: UUID, target: UUID, role_id: UUID, request_id: str | None = None
) -> None:
    await lock_system_admins(conn)
    _, name, scope, _, _, _ = await _role(conn, role_id)
    if scope != "system":
        raise ValidationFailedError("not a system role")
    if (
        await holds_platform_admin(conn, target)
        and not await holds_platform_admin(conn, target, without_role=role_id)
        and await other_active_system_admins(conn, target) == 0
    ):
        raise ConflictError("cannot remove the last system administrator")
    res = await conn.execute(
        text("delete from system_role_assignments where user_id = :u and role_id = :r"), {"u": target, "r": role_id}
    )
    if res.rowcount:
        await conn.execute(text("update users set authz_epoch = authz_epoch + 1 where id = :u"), {"u": target})
        await audit_service.record(
            conn,
            actor=actor,
            action="system_role.remove",
            target_type="user",
            target_id=str(target),
            request_id=request_id,
            details={"role": name},
        )
    await conn.commit()


async def _lock_project(conn: AsyncConnection, project_id: UUID) -> None:
    if (await conn.execute(text("select 1 from projects where id = :p for update"), {"p": project_id})).first() is None:
        raise NotFoundError("not found")


async def _membership(conn: AsyncConnection, project_id: UUID, user: UUID) -> UUID:
    row = (
        await conn.execute(
            text("select id from project_memberships where project_id = :p and user_id = :u and status = 'active'"),
            {"p": project_id, "u": user},
        )
    ).first()
    if row is None:
        raise NotFoundError("not found")
    return row[0]


async def assign_project_role(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    target: UUID,
    role_id: UUID,
    request_id: str | None = None,
) -> None:
    """actor_permissions are the actor's permissions IN THIS PROJECT (from require()); role:assign is already checked."""
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    _, name, scope, _, _, managed_by = await _role(conn, role_id)
    refuse_managed_role(managed_by)
    await refuse_service_target(conn, target)
    if scope != "project":
        raise ValidationFailedError("not a project role")
    membership = await _membership(conn, project_id, target)
    _subset(actor_permissions, await _role_permissions(conn, role_id), await is_privileged(conn, actor))
    await conn.execute(
        text(
            "insert into project_member_roles (membership_id, role_id, project_id, assigned_by) "
            "values (:m, :r, :p, :a) on conflict do nothing"
        ),
        {"m": membership, "r": role_id, "p": project_id, "a": actor},
    )
    await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="project_role.assign",
        target_type="user",
        target_id=str(target),
        project_id=project_id,
        request_id=request_id,
        details={"role": name},
    )
    await conn.commit()


async def remove_project_role(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    target: UUID,
    role_id: UUID,
    request_id: str | None = None,
) -> None:
    """Taking a role away is held to the SAME rule as handing it out (BUG-02): you need the authority the role carries, or the privileged-grant
    permission. The last member able to govern a project cannot lose that ability."""
    await _lock_project(conn, project_id)  # serialises all governance-reducing changes in this project
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    _, name, scope, _, _, managed_by = await _role(conn, role_id)
    refuse_managed_role(managed_by)
    await refuse_service_target(conn, target)
    membership = await _membership(conn, project_id, target)
    _subset(actor_permissions, await _role_permissions(conn, role_id), await is_privileged(conn, actor))
    registry = await get_registry(conn)
    if (
        await authz_engine.membership_governs(conn, registry, membership)
        and not await authz_engine.membership_governs(conn, registry, membership, without_role=role_id)
        and await authz_engine.project_governors(conn, registry, project_id, excluding_membership=membership) == 0
    ):
        raise ConflictError("cannot remove the last project administrator")
    res = await conn.execute(
        text("delete from project_member_roles where membership_id = :m and role_id = :r"), {"m": membership, "r": role_id}
    )
    if res.rowcount:
        await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
        await audit_service.record(
            conn,
            actor=actor,
            action="project_role.remove",
            target_type="user",
            target_id=str(target),
            project_id=project_id,
            request_id=request_id,
            details={"role": name},
        )
    await conn.commit()


async def all_project_permissions(conn: AsyncConnection) -> frozenset[str]:
    """Every project-scope permission in the catalogue: what the platform exception holds in any project (N-58)."""
    return await authz_engine.all_project_permissions(conn)


async def active_project_permissions(conn: AsyncConnection, project_id: UUID, user: UUID) -> frozenset[str] | None:
    """Live project permissions for a principal acting NOW (used by background execution, which has no request).
    None = not an active member of a live project, or the user is not approved: every check fails closed. The platform exception
    applies exactly as it does for a request."""
    return await authz_engine.active_project_permissions(conn, await get_registry(conn), project_id, user)
