from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authenticated_only, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import project_service, workflow_access
from nexus.core.errors import NotFoundError, PreconditionFailedError

router = APIRouter(tags=["projects"])


class ProjectOut(ApiModel):
    id: UUID
    name: str
    description: str
    status: str


class PermissionOut(ApiModel):
    code: str
    scope: str
    category: str
    description: str


@router.get("/projects/{project_id}", response_model=ProjectOut)
async def get_project(
    response: Response, ctx: AuthContext = Depends(require_action("project.read")), conn: AsyncConnection = Depends(get_conn)
):
    stmt = text("select id, name, description, status, row_version from projects where id = :p and deleted_at is null")
    row = (await conn.execute(stmt, {"p": ctx.project_id})).first()
    if row is None:
        raise NotFoundError("not found")
    response.headers["ETag"] = f'"{row[4]}"'
    return ProjectOut(id=row[0], name=row[1], description=row[2], status=row[3])


@router.get("/permissions", response_model=list[PermissionOut])
async def list_permissions(
    _: AuthContext = Depends(require_action("permission.read")), conn: AsyncConnection = Depends(get_conn)
):
    rows = (await conn.execute(text("select code, scope, category, description from permissions order by code"))).all()
    return [PermissionOut(code=r[0], scope=r[1], category=r[2], description=r[3]) for r in rows]


# -- projects CRUD ------------------------------------------------------------------------------------------------------
def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _version(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


def _optional_id(value: UUID | None) -> str | None:
    return str(value) if value else None


def _project(r: dict) -> dict:
    return {
        "tenantId": _optional_id(r["tenant_id"]),
        "tenantName": r["tenant_name"],
        "domainId": _optional_id(r["domain_id"]),
        "domainName": r["domain_name"],
        "projectManagerId": _optional_id(r["project_manager_id"]),
        "projectManagerName": r["project_manager_name"],
        "id": str(r["id"]),
        "name": r["name"],
        "description": r["description"],
        "phase": r["phase"],
        "status": r["status"],
        "startDate": r["start_date"].isoformat() if r["start_date"] else None,
        "createdAt": r["created_at"].isoformat(),
        "updatedAt": r["updated_at"].isoformat(),
    }


class InitialPhaseIn(ApiModel):
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    role_ids: list[UUID] | None = Field(default=None, max_length=100)  # at least one role per phase


class ProjectIn(ApiModel):
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    phase: str | None = Field(default=None, max_length=200)
    status: str | None = None
    start_date: datetime | None = None
    tenant_id: UUID | None = None
    domain_id: UUID | None = None
    project_manager_id: UUID | None = None
    phases: list[InitialPhaseIn] | None = None


class ProjectPatch(ApiModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    phase: str | None = Field(default=None, max_length=200)
    status: str | None = None
    start_date: datetime | None = None
    tenant_id: UUID | None = None
    domain_id: UUID | None = None
    project_manager_id: UUID | None = None


@router.get("/projects")
async def list_projects(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, max_length=500),
    status: str | None = Query(None, max_length=16),
    search: str | None = Query(None, max_length=100),
    principal: Principal = Depends(authenticated_only),
    conn: AsyncConnection = Depends(get_conn),
):
    """The projects the caller is an ACTIVE member of; a system administrator sees every live project (N-58)."""
    rows = await project_service.list_mine(
        conn,
        user=principal.user_id,
        limit=limit,
        after=decode_cursor(cursor),
        status=status,
        search=search,
        include_all=principal.is_platform_admin,
    )
    out = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    out["items"] = [_project(r) for r in out["items"]]
    return out


@router.get("/project-creation/role-options")
async def phase_role_options(
    _: AuthContext = Depends(require_action("project.create")), conn: AsyncConnection = Depends(get_conn)
):
    """The project roles a phase can be given, for someone creating a project (it has no project to ask yet)."""
    return {"items": await workflow_access.role_options(conn)}


@router.post("/projects", status_code=201)
async def create_project(
    body: ProjectIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("project.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    row = await project_service.create(
        conn, actor=ctx.principal.user_id, fields=body.model_dump(exclude_unset=True), request_id=_rid(request)
    )
    response.headers["ETag"] = f'"{row["row_version"]}"'
    response.headers["Location"] = f"/api/v1/projects/{row['id']}"
    return _project(row)


@router.patch("/projects/{project_id}")
async def patch_project(
    body: ProjectPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    expected = _version(if_match)
    row = await project_service.update(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        expected_version=expected,
        fields=body.model_dump(exclude_unset=True),
        request_id=_rid(request),
    )
    response.headers["ETag"] = f'"{row["row_version"]}"'
    return _project(row)


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(
    request: Request,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("project.delete")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await project_service.delete(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        expected_version=_version(if_match),
        request_id=_rid(request),
    )
    return Response(status_code=204)


class StatusIn(ApiModel):
    status: str


@router.put("/admin/projects/{project_id}/status")
async def set_project_status(
    project_id: UUID,
    body: StatusIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("platform.administer")),
    conn: AsyncConnection = Depends(get_conn),
):
    """System administrators only: move a project between active / inactive / archived, including reactivating an inactive
    project and restoring an archived one. Reveals and changes nothing but the status."""
    row = await project_service.change_status(
        conn, actor=ctx.principal.user_id, project_id=project_id, new_status=body.status, request_id=_rid(request)
    )
    return {"id": str(row["id"]), "status": row["status"]}
