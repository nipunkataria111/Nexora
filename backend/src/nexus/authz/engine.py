"""Effective permissions, decisions, capabilities and the two invariants that used to be role-name checks.

The only places a caller's authority is read: system permissions (platform scope) and project permissions (membership roles). They are read
from the database on EVERY request (a request-scoped memo at most), so a revocation is effective on the next request. The single platform
exception (a holder of the registry's `platform_exception` permission acts in every live project with every project permission) is
evaluated in `project_permissions` and nowhere else.
"""

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.authz.registry import Action, Registry

PLATFORM_ADMIN_ACTION = "platform.administer"  # action ids the invariants are expressed in (what they need lives in the database)
PROJECT_GOVERN_ACTION = "project.govern"
WORKFLOW_VIEW_ALL_ACTION = "workflow.view_all"  # sees workflows assigned to other roles (application/workflow_access)
# screen only: the documents live in the RAG service, so no route here serves them; the UI asks the backend whether to offer them
DOCUMENT_ACTIONS = ("document.read", "document.delete")

_SYSTEM_PERMS = text("""
    select distinct p.code from system_role_assignments sa
    join role_permissions rp on rp.role_id = sa.role_id
    join permissions p on p.id = rp.permission_id and p.scope = 'system'
    where sa.user_id = :u""")

_PROJECT_PERMS = text("""
    select m.status, coalesce(array_agg(distinct p.code) filter (where p.code is not null), '{}') as perms
    from projects pr
    left join project_memberships m on m.project_id = pr.id and m.user_id = :u
    left join project_member_roles mr on mr.membership_id = m.id
    left join role_permissions rp on rp.role_id = mr.role_id
    left join permissions p on p.id = rp.permission_id and p.scope = 'project'
    where pr.id = :p and pr.deleted_at is null
    group by m.status""")

_ALL_PROJECT_PERMS = text("select code from permissions where scope = 'project'")


async def system_permissions(conn: AsyncConnection, user: UUID) -> frozenset[str]:
    return frozenset(r[0] for r in (await conn.execute(_SYSTEM_PERMS, {"u": user})).all())


async def all_project_permissions(conn: AsyncConnection) -> frozenset[str]:
    """Every project-scope permission in the catalogue: what the platform exception holds in any project."""
    return frozenset(r[0] for r in (await conn.execute(_ALL_PROJECT_PERMS)).all())


@dataclass(frozen=True)
class ProjectAccess:
    exists: bool  # a live project with that id
    member_status: str | None  # 'active' | 'suspended' | None (not a member)
    permissions: frozenset[str]


async def project_access(conn: AsyncConnection, user: UUID, project_id: UUID, *, platform_admin: bool) -> ProjectAccess:
    row = (await conn.execute(_PROJECT_PERMS, {"u": user, "p": project_id})).first()
    if row is None:
        return ProjectAccess(False, None, frozenset())
    if platform_admin:  # the explicit platform exception: every project permission, member or not
        return ProjectAccess(True, row[0], await all_project_permissions(conn))
    return ProjectAccess(True, row[0], frozenset(row[1]) if row[0] == "active" else frozenset())


async def active_project_permissions(
    conn: AsyncConnection, registry: Registry, project_id: UUID, user: UUID
) -> frozenset[str] | None:
    """Live project permissions for a principal acting NOW (background execution has no request). None = no access: not an
    active member of a live project, or not an approved user. Same rules as a request."""
    status = (await conn.execute(text("select status from users where id = :u"), {"u": user})).scalar()
    if status != "approved":
        return None
    sys_perms = await system_permissions(conn, user)
    access = await project_access(conn, user, project_id, platform_admin=registry.is_platform_admin(sys_perms))
    if not access.exists or (access.member_status != "active" and not registry.is_platform_admin(sys_perms)):
        return None
    return access.permissions


# --- capabilities (what the UI asks) -------------------------------------------------------------------------------------------
def evaluate_all(registry: Registry, held: Collection[str], scope: str) -> dict[str, bool]:
    """Every active action of a scope evaluated against ONE permission set, in memory. Used for a caller's capabilities, for a
    hypothetical role (simulate) and for the generated test snapshot: the same function, so they cannot disagree."""
    held = frozenset(held)
    return {
        a.id: a.satisfied(held)
        for a in sorted(registry.actions.values(), key=lambda a: a.id)
        if a.scope == scope and a.status == "active"
    }


# --- invariants (the last administrator can never be removed), expressed through actions, not role names ----------------------------
def _codes(action: Action) -> tuple[list[str], int]:
    if action.any_of or action.foreign:
        raise ValueError(f"action {action.id} cannot define an invariant (it has any-of / foreign requirements)")
    return sorted(action.all_of), len(action.all_of)


async def platform_holders(conn: AsyncConnection, registry: Registry, *, excluding_user: UUID | None = None) -> int:
    """Approved users who can perform the platform-administration action."""
    codes, n = _codes(registry.action(PLATFORM_ADMIN_ACTION))
    return (
        await conn.execute(
            text("""
        select count(*) from users u where u.status = 'approved' and (cast(:ex as uuid) is null or u.id <> :ex)
        and (select count(distinct p.code) from system_role_assignments sa join role_permissions rp on rp.role_id = sa.role_id
             join permissions p on p.id = rp.permission_id where sa.user_id = u.id and p.code = any(:c)) = :n"""),
            {"c": codes, "n": n, "ex": excluding_user},
        )
    ).scalar_one()


async def platform_holders_after_role_change(
    conn: AsyncConnection, registry: Registry, role_id: UUID, new_codes: Collection[str] | None
) -> int:
    """Approved users who would still perform the platform-administration action if this role's permissions became
    `new_codes` (None: the role is deleted). Lets a role edit or delete be refused when it would leave nobody able to administer."""
    codes, n = _codes(registry.action(PLATFORM_ADMIN_ACTION))
    return (
        await conn.execute(
            text("""
        select count(*) from users u where u.status = 'approved'
        and (select count(distinct x.code) from (
               select p.code from system_role_assignments sa join role_permissions rp on rp.role_id = sa.role_id
               join permissions p on p.id = rp.permission_id where sa.user_id = u.id and sa.role_id <> :r
               union
               select c as code from unnest(cast(:new as text[])) c
               where exists (select 1 from system_role_assignments s2 where s2.user_id = u.id and s2.role_id = :r)
             ) x where x.code = any(:c)) = :n"""),
            {"r": role_id, "new": sorted(new_codes or ()), "c": codes, "n": n},
        )
    ).scalar_one()


async def holds_platform_action(
    conn: AsyncConnection, registry: Registry, user: UUID, *, without_role: UUID | None = None
) -> bool:
    """Does this user perform the platform-administration action (optionally if one of their roles were taken away)?"""
    codes, n = _codes(registry.action(PLATFORM_ADMIN_ACTION))
    return bool(
        (
            await conn.execute(
                text("""
        select (select count(distinct p.code) from system_role_assignments sa join role_permissions rp on rp.role_id = sa.role_id
                join permissions p on p.id = rp.permission_id
                where sa.user_id = :u and p.code = any(:c) and (cast(:x as uuid) is null or sa.role_id <> :x)) = :n"""),
                {"u": user, "c": codes, "n": n, "x": without_role},
            )
        ).scalar_one()
    )


async def project_governors(
    conn: AsyncConnection, registry: Registry, project_id: UUID, *, excluding_membership: UUID | None = None
) -> int:
    """Active members (approved users) of a project who can govern it: whoever the registry says holds the governing action."""
    codes, n = _codes(registry.action(PROJECT_GOVERN_ACTION))
    return (
        await conn.execute(
            text("""
        select count(*) from project_memberships m join users u on u.id = m.user_id
        where m.project_id = :p and m.status = 'active' and u.status = 'approved' and (cast(:m as uuid) is null or m.id <> :m)
        and (select count(distinct p.code) from project_member_roles mr join role_permissions rp on rp.role_id = mr.role_id
             join permissions p on p.id = rp.permission_id where mr.membership_id = m.id and p.code = any(:c)) = :n"""),
            {"p": project_id, "m": excluding_membership, "c": codes, "n": n},
        )
    ).scalar_one()


async def membership_governs(
    conn: AsyncConnection, registry: Registry, membership_id: UUID, *, without_role: UUID | None = None
) -> bool:
    codes, n = _codes(registry.action(PROJECT_GOVERN_ACTION))
    return bool(
        (
            await conn.execute(
                text("""
        select (select count(distinct p.code) from project_member_roles mr join role_permissions rp on rp.role_id = mr.role_id
                join permissions p on p.id = rp.permission_id
                where mr.membership_id = :m and p.code = any(:c) and (cast(:x as uuid) is null or mr.role_id <> :x)) = :n"""),
                {"m": membership_id, "c": codes, "n": n, "x": without_role},
            )
        ).scalar_one()
    )


def role_codes_govern(registry: Registry, role_permission_codes: Collection[str]) -> bool:
    """Would a member holding exactly these permissions be able to govern a project?"""
    return registry.action(PROJECT_GOVERN_ACTION).satisfied(frozenset(role_permission_codes))
