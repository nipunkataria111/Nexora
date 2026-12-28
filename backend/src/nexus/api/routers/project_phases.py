"""A project's phases. Reading needs `project.read`, changing needs `project.update`; every change answers with the whole plan,
because one change can move, rewire or unblock other phases."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import phase_service
from nexus.core.errors import NotFoundError, PreconditionFailedError

router = APIRouter(prefix="/projects/{project_id}/phases", tags=["project phases"])


class PhaseIn(ApiModel):
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    position: int | None = None
    follows_previous: bool | None = None
    depends_on: list[UUID] | None = None
    # project roles that see the workflows of this phase; at least one is required to create a phase
    role_ids: list[UUID] | None = Field(default=None, max_length=100)


class PhasePatch(ApiModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    follows_previous: bool | None = None
    depends_on: list[UUID] | None = None
    role_ids: list[UUID] | None = Field(default=None, max_length=100)  # replaces the roles; never empty


class OrderIn(ApiModel):
    phase_ids: list[UUID]


class PhaseWorkflowsIn(ApiModel):
    workflow_ids: list[UUID]


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _version(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


async def _plan(ctx: AuthContext, conn: AsyncConnection) -> dict:
    """The plan as THIS caller may see it: workflows of phases for other roles left out, and no buttons for a reader."""
    view = await phase_service.list_phases(conn, ctx.project_id, ctx.workflow_viewer)  # type: ignore[arg-type]
    if not ctx.can("project.update"):  # tell a reader there is nothing for them to do, rather than offer refused buttons
        view = {"editable": False, "phases": [{**p, "canDelete": False} for p in view["phases"]]}
    return view


@router.get("")
async def list_phases(ctx: AuthContext = Depends(require_action("project.read")), conn: AsyncConnection = Depends(get_conn)):
    return await _plan(ctx, conn)


@router.get("/{phase_id}")
async def get_phase(
    phase_id: UUID,
    response: Response,
    ctx: AuthContext = Depends(require_action("project.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    view = await _plan(ctx, conn)
    phase = next((p for p in view["phases"] if p["id"] == str(phase_id)), None)
    if phase is None:
        raise NotFoundError("not found")
    response.headers["ETag"] = f'"{phase["rowVersion"]}"'
    return phase


@router.post("", status_code=201)
async def create_phase(
    body: PhaseIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    phase_id, _ = await phase_service.create(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        fields=body.model_dump(exclude_unset=True),
        request_id=_rid(request),
    )
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/phases/{phase_id}"
    return await _plan(ctx, conn)


@router.put("/order")
async def reorder_phases(
    body: OrderIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    await phase_service.reorder(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        order=body.phase_ids,
        request_id=_rid(request),
    )
    return await _plan(ctx, conn)


@router.patch("/{phase_id}")
async def patch_phase(
    phase_id: UUID,
    body: PhasePatch,
    request: Request,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    await phase_service.update(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        phase_id=phase_id,
        expected_version=_version(if_match),
        fields=body.model_dump(exclude_unset=True),
        viewer=ctx.workflow_viewer,
        request_id=_rid(request),
    )
    return await _plan(ctx, conn)


@router.delete("/{phase_id}")
async def delete_phase(
    phase_id: UUID,
    request: Request,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    await phase_service.delete(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        phase_id=phase_id,
        expected_version=_version(if_match),
        request_id=_rid(request),
    )
    return await _plan(ctx, conn)


@router.put("/{phase_id}/workflows")
async def set_phase_workflows(
    phase_id: UUID,
    body: PhaseWorkflowsIn,
    request: Request,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("project.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    """The phase's workflows, in order (replaces the list)."""
    await phase_service.set_workflows(
        conn,
        actor=ctx.principal.user_id,
        viewer=ctx.workflow_viewer,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        phase_id=phase_id,
        expected_version=_version(if_match),
        workflows=body.workflow_ids,
        request_id=_rid(request),
    )
    return await _plan(ctx, conn)
