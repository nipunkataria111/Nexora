"""User lifecycle (approve / reject / disable / enable) with a state machine, last-administrator protection and audit.

No role is looked up by name here. "Administrator" means "can perform the platform-administration action", read from the registry; the
role handed to the configured first administrator is the one the `platform_bootstrap` designation points at.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, mcp_store
from nexus.authz import engine as authz_engine
from nexus.authz.registry import get_registry
from nexus.core.errors import ConflictError, NotFoundError, PermissionRequiredError
from nexus.domain.auth import GrantSubsetError, check_grant_subset, next_user_status

SYSTEM_ADMIN_LOCK = 726_001_002  # serialises every operation that can reduce the set of platform administrators


async def lock_system_admins(conn: AsyncConnection) -> None:
    await conn.execute(text("select pg_advisory_xact_lock(:k)"), {"k": SYSTEM_ADMIN_LOCK})


async def other_active_system_admins(conn: AsyncConnection, excluding: UUID) -> int:
    """Approved users, other than one, who can administer the platform."""
    return await authz_engine.platform_holders(conn, await get_registry(conn), excluding_user=excluding)


async def holds_platform_admin(conn: AsyncConnection, user_id: UUID, *, without_role: UUID | None = None) -> bool:
    """Can this user administer the platform (optionally: if one of their roles were taken away)?"""
    return await authz_engine.holds_platform_action(conn, await get_registry(conn), user_id, without_role=without_role)


async def designated_role(conn: AsyncConnection, designation: str) -> UUID | None:
    return (await conn.execute(text("select role_id from role_designations where designation = :d"), {"d": designation})).scalar()


async def ensure_default_admin(conn: AsyncConnection, user_id: UUID) -> None:
    """Approve the configured default administrator and give them the bootstrap role. Runs in the caller's transaction.
    A rejected or disabled account is left alone."""
    await lock_system_admins(conn)
    status = (await conn.execute(text("select status from users where id = :u for update"), {"u": user_id})).scalar_one()
    if status not in ("pending", "approved") or (status == "approved" and await holds_platform_admin(conn, user_id)):
        return
    await conn.execute(
        text(
            "update users set status = 'approved', approved_at = coalesce(approved_at, now()), "
            "authz_epoch = authz_epoch + 1 where id = :u"
        ),
        {"u": user_id},
    )
    await conn.execute(
        text("""
        insert into system_role_assignments (user_id, role_id) select :u, role_id from role_designations
        where designation = 'platform_bootstrap' on conflict do nothing"""),
        {"u": user_id},
    )
    await audit_service.record(conn, actor=None, action="admin.default", target_type="user", target_id=str(user_id))


async def _require_authority_over(conn: AsyncConnection, actor: UUID, target: UUID) -> None:
    """You may not change the standing of someone whose system authority exceeds yours (BUG-04): the same grant rule that stops you
    handing out permissions you lack. A platform administrator holds the grant-bypass permission, so they may act on anyone."""
    registry = await get_registry(conn)
    held = await authz_engine.system_permissions(conn, actor)
    theirs = await authz_engine.system_permissions(conn, target)
    try:
        check_grant_subset(held, theirs, privileged=registry.is_privileged(held))
    except GrantSubsetError:
        raise PermissionRequiredError("this account holds authority you do not have, so you cannot change its standing") from None


async def transition_user(
    conn: AsyncConnection, *, actor: UUID, target: UUID, action: str, reason: str | None = None, request_id: str | None = None
) -> str:
    await lock_system_admins(conn)
    row = (await conn.execute(text("select status from users where id = :u for update"), {"u": target})).first()
    if row is None:
        raise NotFoundError("user not found")
    new = next_user_status(row[0], action)
    if action == "disable" and actor == target:
        raise ConflictError("you cannot disable your own account (user.self_action)")
    await _require_authority_over(conn, actor, target)
    if action == "disable" and await holds_platform_admin(conn, target) and await other_active_system_admins(conn, target) == 0:
        raise ConflictError("cannot disable the last system administrator")
    approved = action == "approve"
    await conn.execute(
        text("""
        update users set status = :s, status_reason = :r, authz_epoch = authz_epoch + 1,
            approved_by = case when :a then cast(:actor as uuid) else approved_by end,
            approved_at = case when :a then now() else approved_at end where id = :u"""),
        {"s": new, "r": reason, "a": approved, "actor": actor, "u": target},
    )
    destroyed = 0
    if new != "approved":  # no longer allowed on the platform: what they connected is destroyed everywhere
        destroyed = await mcp_store.destroy_user_credentials(conn, actor=actor, user_id=target, project_id=None)
    await audit_service.record(
        conn,
        actor=actor,
        action=f"user.{action}",
        target_type="user",
        target_id=str(target),
        request_id=request_id,
        details={"from": row[0], "to": new, "reason": reason, **({"destroyed_credentials": destroyed} if destroyed else {})},
    )
    await conn.commit()
    return new
