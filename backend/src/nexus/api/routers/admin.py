"""Admin APIs: user lifecycle, system roles, role CRUD, project member roles."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import identity_service, member_service, rbac_service
from nexus.core.errors import NotFoundError, PreconditionFailedError

router = APIRouter(tags=["admin"])


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


class UserOut(ApiModel):
    id: UUID
    status: str


class ReasonIn(ApiModel):
    reason: str | None = None


async def _transition(request, conn, ctx, user_id: UUID, action: str, reason: str | None) -> UserOut:
    status = await identity_service.transition_user(
        conn, actor=ctx.principal.user_id, target=user_id, action=action, reason=reason, request_id=_rid(request)
    )
    return UserOut(id=user_id, status=status)


@router.post("/admin/users/{user_id}/approve", response_model=UserOut)
async def approve(
    user_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("user.approve")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _transition(request, conn, ctx, user_id, "approve", None)


@router.post("/admin/users/{user_id}/reject", response_model=UserOut)
async def reject(
    user_id: UUID,
    request: Request,
    body: ReasonIn | None = None,
    ctx: AuthContext = Depends(require_action("user.reject")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _transition(request, conn, ctx, user_id, "reject", body.reason if body else None)


@router.post("/admin/users/{user_id}/disable", response_model=UserOut)
async def disable(
    user_id: UUID,
    request: Request,
    body: ReasonIn | None = None,
    ctx: AuthContext = Depends(require_action("user.disable")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _transition(request, conn, ctx, user_id, "disable", body.reason if body else None)


@router.post("/admin/users/{user_id}/enable", response_model=UserOut)
async def enable(
    user_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("user.enable")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _transition(request, conn, ctx, user_id, "enable", None)


class UserProjectIn(ApiModel):
    role_ids: list[UUID] = Field(max_length=20)


@router.put("/admin/users/{user_id}/projects/{project_id}", status_code=204)
async def assign_user_to_project(
    user_id: UUID,
    project_id: UUID,
    body: UserProjectIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("platform.administer")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    """Onboarding: a system administrator adds a pending, rejected (N-59) or approved user to ANY project with roles, then
    approves the account. Additive; the administrator does not need to be a member of the project. Needs the built-in
    system_admin role."""
    await member_service.admin_assign_member(
        conn,
        actor=ctx.principal.user_id,
        project_id=project_id,
        user_id=user_id,
        role_ids=body.role_ids,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.delete("/admin/users/{user_id}/projects/{project_id}", status_code=204)
async def remove_user_from_project(
    user_id: UUID,
    project_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("platform.administer")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    """Counterpart of the onboarding call: a system administrator removes a user from ANY project without being a member of it.
    The last-project-administrator rule still applies (promote someone else first)."""
    await member_service.remove_member(
        conn,
        actor=ctx.principal.user_id,
        project_id=project_id,
        actor_permissions=frozenset(),  # the grant-subset rule is satisfied by the administrator's role:assign_privileged
        user_id=user_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.delete("/admin/users/{user_id}/projects/{project_id}/roles/{role_id}", status_code=204)
async def remove_user_project_role(
    user_id: UUID,
    project_id: UUID,
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("platform.administer")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    """Take one role away from a user in ANY project. The last-project-administrator rule still applies."""
    await rbac_service.remove_project_role(
        conn,
        actor=ctx.principal.user_id,
        project_id=project_id,
        actor_permissions=frozenset(),  # a platform administrator holds the privileged-grant permission, which satisfies the rule
        target=user_id,
        role_id=role_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.put("/admin/users/{user_id}/system-roles/{role_id}", status_code=204)
async def put_system_role(
    user_id: UUID,
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("system_admin.grant")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await rbac_service.assign_system_role(
        conn, actor=ctx.principal.user_id, target=user_id, role_id=role_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.delete("/admin/users/{user_id}/system-roles/{role_id}", status_code=204)
async def delete_system_role(
    user_id: UUID,
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("system_admin.grant")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await rbac_service.remove_system_role(
        conn, actor=ctx.principal.user_id, target=user_id, role_id=role_id, request_id=_rid(request)
    )
    return Response(status_code=204)


RoleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
PermissionCode = Annotated[str, StringConstraints(max_length=100)]


class RoleIn(ApiModel):
    name: RoleName
    scope: Literal["system", "project"]
    description: str = Field(default="", max_length=1000)
    permissions: list[PermissionCode] = Field(max_length=200)


class RolePatch(ApiModel):
    description: str | None = Field(default=None, max_length=1000)
    permissions: list[PermissionCode] | None = Field(default=None, max_length=200)


class RoleOut(ApiModel):
    id: UUID
    name: str
    scope: str
    built_in: bool
    permissions: list[str]


async def _role_out(conn: AsyncConnection, role_id: UUID) -> tuple[RoleOut, int]:
    stmt = text("select id, name, scope, built_in, row_version from roles where id = :r")
    row = (await conn.execute(stmt, {"r": role_id})).first()
    if row is None:
        raise NotFoundError("role not found")
    perms = sorted(await rbac_service._role_permissions(conn, role_id))  # noqa: SLF001
    return RoleOut(id=row[0], name=row[1], scope=row[2], built_in=row[3], permissions=perms), row[4]


@router.post("/roles", status_code=201, response_model=RoleOut)
async def create_role(
    body: RoleIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("role.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    rid = await rbac_service.create_role(
        conn,
        actor=ctx.principal.user_id,
        name=body.name,
        scope=body.scope,
        description=body.description,
        permissions=body.permissions,
        request_id=_rid(request),
    )
    out, version = await _role_out(conn, rid)
    response.headers["ETag"] = f'"{version}"'
    response.headers["Location"] = f"/api/v1/roles/{rid}"
    return out


@router.get("/roles/{role_id}", response_model=RoleOut)
async def get_role(
    role_id: UUID,
    response: Response,
    _: AuthContext = Depends(require_action("role.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    out, version = await _role_out(conn, role_id)
    response.headers["ETag"] = f'"{version}"'
    return out


@router.patch("/roles/{role_id}", response_model=RoleOut)
async def patch_role(
    role_id: UUID,
    body: RolePatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("role.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        expected = int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None
    await rbac_service.update_role(
        conn,
        actor=ctx.principal.user_id,
        role_id=role_id,
        expected_version=expected,
        permissions=body.permissions,
        description=body.description,
        request_id=_rid(request),
    )
    out, version = await _role_out(conn, role_id)
    response.headers["ETag"] = f'"{version}"'
    return out


@router.delete("/roles/{role_id}", status_code=204)
async def delete_role(
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("role.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await rbac_service.delete_role(conn, actor=ctx.principal.user_id, role_id=role_id, request_id=_rid(request))
    return Response(status_code=204)


@router.put("/projects/{project_id}/members/{user_id}/roles/{role_id}", status_code=204)
async def put_member_role(
    user_id: UUID,
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("role.assign")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await rbac_service.assign_project_role(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        target=user_id,
        role_id=role_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.delete("/projects/{project_id}/members/{user_id}/roles/{role_id}", status_code=204)
async def delete_member_role(
    user_id: UUID,
    role_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("role.assign")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await rbac_service.remove_project_role(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        target=user_id,
        role_id=role_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)
