"""What may the caller do? The frontend asks here instead of keeping its own idea of roles and permissions.

Everything is computed by the same registry and the same effective-permission reads the routes enforce with, so an answer here and the
outcome of the real call cannot disagree. The answers are advisory: every route re-checks on its own, and the backend is the final authority.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authenticated_only, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import rbac_service
from nexus.authz import engine as authz_engine
from nexus.authz.registry import get_registry
from nexus.core.errors import ValidationFailedError

router = APIRouter(tags=["authorization"])


async def _project_capabilities(conn: AsyncConnection, registry, principal: Principal, project_id: UUID) -> dict[str, bool]:
    """Every project action for this caller in this project. A project that does not exist, or that they cannot see, answers all-false (the
    same answer, so existence is not revealed)."""
    access = await authz_engine.project_access(conn, principal.user_id, project_id, platform_admin=principal.is_platform_admin)
    visible = access.exists and (access.member_status == "active" or principal.is_platform_admin)
    return authz_engine.evaluate_all(registry, access.permissions if visible else frozenset(), "project")


@router.get("/me/capabilities")
async def my_capabilities(
    project_id: UUID | None = Query(None, alias="projectId"),
    principal: Principal = Depends(authenticated_only),
    conn: AsyncConnection = Depends(get_conn),
):
    registry = await get_registry(conn)
    system = await authz_engine.system_permissions(conn, principal.user_id)
    return {
        "policyEpoch": registry.epoch,
        "platform": authz_engine.evaluate_all(registry, system, "platform"),
        "project": None
        if project_id is None
        else {"id": str(project_id), "actions": await _project_capabilities(conn, registry, principal, project_id)},
        # What the platform exception gives in a project the caller is not a member of (null for everyone else): lets a platform
        # administrator with no project yet still open project screens, exactly as the backend would let them act.
        "implicitProject": authz_engine.evaluate_all(registry, await authz_engine.all_project_permissions(conn), "project")
        if principal.is_platform_admin
        else None,
    }


class CheckItem(ApiModel):
    action: str = Field(max_length=100)
    project_id: UUID | None = None
    owner_user_id: UUID | None = (
        None  # the resource's owner, when the action has an owner rule; omitted = treated as the caller's own
    )


class CheckIn(ApiModel):
    checks: list[CheckItem] = Field(min_length=1, max_length=100)


@router.post("/authz/check")
async def check(body: CheckIn, principal: Principal = Depends(authenticated_only), conn: AsyncConnection = Depends(get_conn)):
    registry = await get_registry(conn)
    system = await authz_engine.system_permissions(conn, principal.user_id)
    cache: dict[UUID, frozenset[str]] = {}
    out = []
    for c in body.checks:
        action = registry.actions.get(c.action)
        if action is None or action.status != "active":
            out.append({"action": c.action, "projectId": str(c.project_id) if c.project_id else None, "allowed": False})
            continue
        owned = c.owner_user_id is None or c.owner_user_id == principal.user_id
        if action.scope == "platform":
            allowed = action.satisfied(system, owned=owned)
        elif c.project_id is None:
            allowed = False
        else:
            if c.project_id not in cache:
                access = await authz_engine.project_access(
                    conn, principal.user_id, c.project_id, platform_admin=principal.is_platform_admin
                )
                visible = access.exists and (access.member_status == "active" or principal.is_platform_admin)
                cache[c.project_id] = access.permissions if visible else frozenset()
            allowed = action.satisfied(cache[c.project_id], owned=owned)
        out.append({"action": c.action, "projectId": str(c.project_id) if c.project_id else None, "allowed": allowed})
    return {"items": out}


@router.get("/authz/registry")
async def registry_listing(_: Principal = Depends(authenticated_only), conn: AsyncConnection = Depends(get_conn)):
    """The action identifiers (and what kind of thing each acts on). No requirements, no role data."""
    registry = await get_registry(conn)
    return {
        "policyEpoch": registry.epoch,
        "items": [
            {"id": a.id, "scope": a.scope, "resourceType": a.resource_type, "status": a.status, "description": a.description}
            for a in sorted(registry.actions.values(), key=lambda a: a.id)
        ],
    }


class SimulateIn(ApiModel):
    role_ids: list[UUID] = Field(default_factory=list, max_length=20)
    permissions: list[str] = Field(default_factory=list, max_length=200)


@router.post("/authz/simulate")
async def simulate(
    body: SimulateIn, _: AuthContext = Depends(require_action("role.read")), conn: AsyncConnection = Depends(get_conn)
):
    """What a HYPOTHETICAL holder of these roles / permissions could do: feeds the access-preview mode and a role's "what can it do" view."""
    registry = await get_registry(conn)
    held: set[str] = set(body.permissions)
    for rid in body.role_ids:
        held |= await rbac_service._role_permissions(conn, rid)  # noqa: SLF001
    unknown = sorted(held - set(registry.permissions))
    if unknown:
        raise ValidationFailedError(f"unknown permissions: {unknown}")
    return {
        "policyEpoch": registry.epoch,
        "platform": authz_engine.evaluate_all(registry, held, "platform"),
        "project": authz_engine.evaluate_all(registry, held, "project"),
    }
