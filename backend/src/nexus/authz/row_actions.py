"""Per-row decisions: "may I do this to THIS user / role / member?" (the resource-aware part of the engine).

The same rules the services enforce (state machine, authority-over-target, no self-disable, grant guard) evaluated for a whole page at once,
so the UI never offers a control the backend would refuse. The backend still re-checks on every call; this only informs the UI.
"""

from collections.abc import Collection, Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.authz.registry import Registry
from nexus.domain.auth import USER_TRANSITIONS

# lifecycle verb (domain/auth.USER_TRANSITIONS key) -> the registry action that gates it. Identifiers only; what each needs is data.
USER_VERB_ACTIONS = {"approve": "user.approve", "reject": "user.reject", "disable": "user.disable", "enable": "user.enable"}
ROLE_MANAGE_ACTION = "role.manage"
MEMBER_MANAGE_ACTION = "member.manage"
ROLE_ASSIGN_ACTION = "role.assign"


async def _system_perms_by_user(conn: AsyncConnection, user_ids: Collection[UUID]) -> dict[UUID, frozenset[str]]:
    if not user_ids:
        return {}
    rows = (
        await conn.execute(
            text("""
        select sa.user_id, array_agg(distinct p.code) from system_role_assignments sa
        join role_permissions rp on rp.role_id = sa.role_id join permissions p on p.id = rp.permission_id
        where sa.user_id = any(:u) group by sa.user_id"""),
            {"u": list(user_ids)},
        )
    ).all()
    return {r[0]: frozenset(r[1]) for r in rows}


async def _perms_by_role(conn: AsyncConnection, role_ids: Collection[UUID]) -> dict[UUID, frozenset[str]]:
    if not role_ids:
        return {}
    rows = (
        await conn.execute(
            text("""select rp.role_id, array_agg(p.code) from role_permissions rp join permissions p on p.id = rp.permission_id
                    where rp.role_id = any(:r) group by rp.role_id"""),
            {"r": list(role_ids)},
        )
    ).all()
    return {r[0]: frozenset(r[1]) for r in rows}


def _covers(registry: Registry, held: Collection[str], needed: Collection[str]) -> bool:
    """The grant rule: you hold everything involved, or you hold the privileged-grant permission."""
    return registry.is_privileged(held) or frozenset(needed) <= frozenset(held)


async def user_row_actions(
    conn: AsyncConnection, registry: Registry, *, actor: UUID, actor_permissions: frozenset[str], rows: list[Mapping[str, Any]]
) -> dict[UUID, list[str]]:
    theirs = await _system_perms_by_user(conn, [r["id"] for r in rows])
    out: dict[UUID, list[str]] = {}
    for r in rows:
        allowed: list[str] = []
        authority = _covers(registry, actor_permissions, theirs.get(r["id"], frozenset()))
        for verb, action_id in USER_VERB_ACTIONS.items():
            sources, _ = USER_TRANSITIONS[verb]
            if r["status"] not in sources or not authority:
                continue
            if verb == "disable" and r["id"] == actor:
                continue
            if registry.action(action_id).satisfied(actor_permissions):
                allowed.append(action_id)
        out[r["id"]] = allowed
    return out


async def role_row_actions(
    conn: AsyncConnection,
    registry: Registry,
    *,
    actor_permissions: frozenset[str],
    project_permissions: frozenset[str],
    rows: list[Mapping[str, Any]],
) -> dict[UUID, list[str]]:
    perms = await _perms_by_role(conn, [r["id"] for r in rows])
    can_manage = registry.action(ROLE_MANAGE_ACTION).satisfied(actor_permissions)
    out: dict[UUID, list[str]] = {}
    for r in rows:
        held = actor_permissions if r["scope"] == "system" else project_permissions
        editable = can_manage and _covers(registry, held, perms.get(r["id"], frozenset()))
        out[r["id"]] = [ROLE_MANAGE_ACTION] if editable else []
    return out


async def member_row_actions(
    conn: AsyncConnection,
    registry: Registry,
    *,
    actor_system_permissions: frozenset[str],
    actor_permissions: frozenset[str],
    rows: list[Mapping[str, Any]],
) -> dict[UUID, list[str]]:
    role_ids = {UUID(str(role["id"])) for r in rows for role in r["roles"]}
    perms = await _perms_by_role(conn, role_ids)
    out: dict[UUID, list[str]] = {}
    for r in rows:
        involved: set[str] = set()
        for role in r["roles"]:
            involved |= perms.get(UUID(str(role["id"])), frozenset())
        allowed: list[str] = []
        if registry.is_privileged(actor_system_permissions) or involved <= actor_permissions:
            for a in (MEMBER_MANAGE_ACTION, ROLE_ASSIGN_ACTION):
                if registry.action(a).satisfied(actor_permissions):
                    allowed.append(a)
        out[r["user_id"]] = allowed
    return out
