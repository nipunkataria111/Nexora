"""Project membership APIs. Members are addressed by immutable user id (no e-mail lookup: N-26)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, declares_actions, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import member_service
from nexus.authz import engine as authz_engine
from nexus.authz import row_actions
from nexus.core.errors import PermissionRequiredError

router = APIRouter(prefix="/projects/{project_id}/members", tags=["members"])


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _member(r: dict) -> dict:
    return {
        "userId": str(r["user_id"]),
        "displayName": r["display_name"],
        "email": r["email"],
        "status": r["status"],
        "userStatus": r["user_status"],
        "roles": r["roles"],
        "addedAt": r["added_at"].isoformat(),
    }


class MemberAdd(ApiModel):
    user_id: UUID
    role_ids: list[UUID] = Field(default_factory=list, max_length=20)


class MemberPut(ApiModel):
    role_ids: list[UUID] = Field(max_length=20)
    status: str | None = None


@router.get("")
async def list_members(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=500),
    search: str | None = Query(None, max_length=100),
    ctx: AuthContext = Depends(require_action("member.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await member_service.list_members(
        conn,
        ctx.project_id,
        limit=limit,
        after=decode_cursor(cursor),
        search=search,  # type: ignore[arg-type]
    )
    out = page(rows, limit, lambda r: r["added_at"], lambda r: r["membership_id"])
    allowed = await row_actions.member_row_actions(
        conn,
        ctx.registry,
        actor_system_permissions=await authz_engine.system_permissions(conn, ctx.principal.user_id),
        actor_permissions=ctx.permissions,
        rows=out["items"],
    )
    out["items"] = [{**_member(r), "allowedActions": allowed[r["user_id"]]} for r in out["items"]]
    return out


@router.post("", status_code=201, dependencies=[declares_actions("role.assign")])
async def add_member(
    body: MemberAdd,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("member.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    if body.role_ids and not ctx.can("role.assign"):
        raise PermissionRequiredError("permission 'role:assign' is required to add a member with roles")
    row = await member_service.add_member(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        user_id=body.user_id,
        role_ids=body.role_ids,
        request_id=_rid(request),
    )
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/members/{body.user_id}"
    return _member(row)


@router.put("/{user_id}", dependencies=[declares_actions("role.assign")])
async def put_member(
    user_id: UUID,
    body: MemberPut,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("member.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    """Atomic upsert of the membership and its COMPLETE role set (a role not listed is removed)."""
    if not ctx.can("role.assign"):
        raise PermissionRequiredError("permission 'role:assign' is required to set a member's roles")
    row, created = await member_service.replace_member(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        user_id=user_id,
        role_ids=body.role_ids,
        status=body.status,
        request_id=_rid(request),
    )
    response.status_code = 201 if created else 200
    return _member(row)


@router.delete("/{user_id}", status_code=204)
async def remove_member(
    user_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("member.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await member_service.remove_member(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        user_id=user_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.get("/{user_id}/roles")
async def member_roles(
    user_id: UUID, ctx: AuthContext = Depends(require_action("member.read")), conn: AsyncConnection = Depends(get_conn)
):
    return {"items": await member_service.member_roles(conn, ctx.project_id, user_id)}  # type: ignore[arg-type]
