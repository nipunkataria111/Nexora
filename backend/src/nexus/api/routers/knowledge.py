"""Knowledge: documents a person approved from the final output of a completed run.

Not project-scoped in the path, so every route finds the project from the body, the query (required when listing) or the
stored row and applies the same membership and permission check as `require`: a non-member gets 404, a member without the
permission 403. Reading needs `artifact:read`; saving and deleting `artifact:write` (saving also `run:read` on the run), and
renaming or deleting someone
else's document `project:update`.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authorize_action, declares_actions, get_conn, get_principal, throttle
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import knowledge_service, workflow_access
from nexus.core.errors import PermissionRequiredError

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class ApproveIn(ApiModel):
    project_id: UUID
    workflow_run_id: UUID
    # Optional rename. The content is never accepted from the client: it is read from the run on the server.
    title: str | None = Field(default=None, max_length=1000)


class RenameIn(ApiModel):
    title: str = Field(max_length=1000)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


async def _require_visible_document(conn: AsyncConnection, ctx: AuthContext, document_id: UUID) -> None:
    workflow_id = await knowledge_service.workflow_of_document(conn, document_id)
    await workflow_access.require_workflow(conn, ctx.project_id, workflow_id, ctx.workflow_viewer)


async def _authorize_change(
    conn: AsyncConnection, request: Request, principal: Principal, document_id: UUID, verb: str
) -> AuthContext:
    project_id = await knowledge_service.project_of_document(conn, document_id)
    ctx = await authorize_action(request, principal, conn, "knowledge.delete", project_id)
    await _require_visible_document(conn, ctx, document_id)
    owner = await knowledge_service.approved_by(conn, document_id)
    if owner != principal.user_id and not ctx.can("knowledge.delete", owned=False):
        raise PermissionRequiredError(f"only the person who approved a document, or a project manager, may {verb} it")
    return ctx


@router.post("/approve", status_code=201, dependencies=[declares_actions("knowledge.approve")])
async def approve(
    body: ApproveIn,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    ctx = await authorize_action(request, principal, conn, "knowledge.approve", body.project_id)
    await workflow_access.require_run(conn, body.project_id, body.workflow_run_id, ctx.workflow_viewer)
    throttle(request, principal.user_id, "submit")
    doc, created = await knowledge_service.approve(
        conn,
        actor=principal.user_id,
        project_id=body.project_id,
        run_id=body.workflow_run_id,
        title=body.title,
        request_id=_rid(request),
    )
    if not created:
        response.status_code = 200
        response.headers["Idempotency-Replayed"] = "true"
    return {**doc, "alreadySaved": not created}


@router.get("", dependencies=[declares_actions("artifact.read")])
async def list_(
    request: Request,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    project_id: UUID = Query(..., alias="projectId"),
    workflow_id: UUID | None = Query(None, alias="workflowId"),
    q: str | None = Query(None, max_length=200),
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    ctx = await authorize_action(request, principal, conn, "artifact.read", project_id)
    rows: list[dict[str, Any]] = await knowledge_service.list_documents(
        conn,
        project_id=project_id,
        workflow_id=workflow_id,
        q=q,
        limit=limit + 1,
        cursor=decode_cursor(cursor),
        viewer=ctx.workflow_viewer,
    )
    return page(rows, limit, lambda r: datetime.fromisoformat(r["approvedAt"]), lambda r: UUID(r["id"]))


@router.get("/workflow-runs/{workflow_run_id}", dependencies=[declares_actions("artifact.read")])
async def for_run(
    workflow_run_id: UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    project_id = await knowledge_service.project_of_run(conn, workflow_run_id)
    ctx = await authorize_action(request, principal, conn, "artifact.read", project_id)
    await workflow_access.require_run(conn, project_id, workflow_run_id, ctx.workflow_viewer)
    return {"items": await knowledge_service.for_run(conn, project_id, workflow_run_id)}


# Declared before "/{document_id}", which would otherwise take "title-check" as an id.
@router.get("/title-check", dependencies=[declares_actions("knowledge.approve")])
async def title_check(
    request: Request,
    project_id: UUID = Query(..., alias="projectId"),
    title: str | None = Query(None, max_length=1000),
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    await authorize_action(request, principal, conn, "knowledge.approve", project_id)
    return await knowledge_service.check_title(conn, project_id, title)


@router.get("/{document_id}", dependencies=[declares_actions("artifact.read")])
async def get_one(
    document_id: UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    project_id = await knowledge_service.project_of_document(conn, document_id)
    ctx = await authorize_action(request, principal, conn, "artifact.read", project_id)
    await _require_visible_document(conn, ctx, document_id)
    return await knowledge_service.get(conn, document_id)


@router.patch("/{document_id}", dependencies=[declares_actions("knowledge.delete")])
async def rename(
    document_id: UUID,
    body: RenameIn,
    request: Request,
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    # Who may rename a document is who may delete it: the person who approved it, or a project manager.
    await _authorize_change(conn, request, principal, document_id, "rename")
    return await knowledge_service.rename(
        conn, actor=principal.user_id, document_id=document_id, title=body.title, request_id=_rid(request)
    )


@router.delete("/{document_id}", status_code=204, dependencies=[declares_actions("knowledge.delete")])
async def delete(
    document_id: UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    conn: AsyncConnection = Depends(get_conn),
):
    await _authorize_change(conn, request, principal, document_id, "delete")
    await knowledge_service.delete(conn, actor=principal.user_id, document_id=document_id, request_id=_rid(request))
    return Response(status_code=204)
