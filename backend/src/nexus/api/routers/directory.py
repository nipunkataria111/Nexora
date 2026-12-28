"""Administrator read APIs: users and roles (system scope)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.application import directory_service, rbac_service
from nexus.authz import row_actions

router = APIRouter(tags=["directory"])


def _user(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "kind": r["kind"],
        "displayName": r["display_name"],
        "email": r["email"],
        "status": r["status"],
        "statusReason": r["status_reason"],
        "systemRoles": r["system_roles"],
        "isPlatformAdmin": r["is_platform_admin"],
        "createdAt": r["created_at"].isoformat(),
        "lastLoginAt": r["last_login_at"].isoformat() if r["last_login_at"] else None,
    }


def _role(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "name": r["name"],
        "scope": r["scope"],
        "description": r["description"],
        "builtIn": r["built_in"],
        "permissions": r["permissions"],
        "createdAt": r["created_at"].isoformat(),
    }


@router.get("/admin/users")
async def list_users(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=500),
    status: str | None = Query(None, max_length=16),
    kind: str | None = Query(None, max_length=16),
    search: str | None = Query(None, max_length=100),
    ctx: AuthContext = Depends(require_action("user.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await directory_service.list_users(
        conn, limit=limit, after=decode_cursor(cursor), status=status, kind=kind, search=search
    )
    out = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    allowed = await row_actions.user_row_actions(
        conn, ctx.registry, actor=ctx.principal.user_id, actor_permissions=ctx.permissions, rows=out["items"]
    )
    out["items"] = [{**_user(r), "allowedActions": allowed[r["id"]]} for r in out["items"]]
    return out


@router.get("/admin/users/{user_id}")
async def get_user(
    user_id: UUID, ctx: AuthContext = Depends(require_action("user.read")), conn: AsyncConnection = Depends(get_conn)
):
    r = await directory_service.get_user(conn, user_id)
    allowed = await row_actions.user_row_actions(
        conn, ctx.registry, actor=ctx.principal.user_id, actor_permissions=ctx.permissions, rows=[r]
    )
    return {**_user(r), "identities": r["identities"], "allowedActions": allowed[r["id"]]}


@router.get("/admin/users/{user_id}/memberships")
async def user_memberships(
    user_id: UUID, _: AuthContext = Depends(require_action("user.read")), conn: AsyncConnection = Depends(get_conn)
):
    rows = await directory_service.user_memberships(conn, user_id)
    return {
        "items": [
            {
                "projectId": str(r["project_id"]),
                "projectName": r["name"],
                "projectStatus": r["project_status"],
                "status": r["status"],
                "roles": r["roles"],
                "addedAt": r["added_at"].isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/roles")
async def list_roles(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=500),
    scope: str | None = Query(None, max_length=8),
    search: str | None = Query(None, max_length=100),
    ctx: AuthContext = Depends(require_action("role.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await directory_service.list_roles(conn, limit=limit, after=decode_cursor(cursor), scope=scope, search=search)
    out = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    allowed = await row_actions.role_row_actions(
        conn,
        ctx.registry,
        actor_permissions=ctx.permissions,
        project_permissions=await rbac_service.project_permissions_anywhere(conn, ctx.principal.user_id),
        rows=out["items"],
    )
    out["items"] = [{**_role(r), "allowedActions": allowed[r["id"]]} for r in out["items"]]
    return out


@router.get("/roles/{role_id}/assignments")
async def role_assignments(
    role_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=500),
    project_id: UUID | None = Query(None, alias="projectId"),
    _: AuthContext = Depends(require_action("role.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await directory_service.role_assignments(
        conn, role_id, limit=limit, after=decode_cursor(cursor), project_id=project_id
    )
    out = page(rows, limit, lambda r: r["assigned_at"], lambda r: r["user_id"])
    out["items"] = [
        {
            "userId": str(r["user_id"]),
            "projectId": str(r["project_id"]) if r["project_id"] else None,
            "assignedAt": r["assigned_at"].isoformat(),
        }
        for r in out["items"]
    ]
    return out
