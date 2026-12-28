"""Token usage APIs (read-only). Project-scoped like every other resource: membership + `run:read` ("View runs, events and
usage") in THAT project, otherwise 404/403. Data comes from llm_call_usage (provider-reported counts; cost is an estimate from
configured pricing and says so). Nothing here talks to Langfuse or exposes its configuration."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.application import usage_service, workflow_access
from nexus.core.errors import NotFoundError

router = APIRouter(prefix="/projects/{project_id}", tags=["usage"])


def _project(ctx: AuthContext) -> UUID:
    if ctx.project_id is None:  # require() always sets it for project routes; never fall back to "all projects"
        raise NotFoundError("not found")
    return ctx.project_id


@router.get("/usage")
async def project_usage(
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = Query(None),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """Project totals over provider requests started in [from, to), broken down by workflow, agent and model."""
    body = await usage_service.project_usage(conn, _project(ctx), frm, to)
    hidden = await workflow_access.hidden_workflows(conn, _project(ctx), ctx.workflow_viewer)
    body["workflows"] = [w for w in body["workflows"] if w["workflowId"] not in hidden]
    return body


@router.get("/runs/{run_id}/usage")
async def run_usage(
    run_id: UUID,
    include_calls: bool = Query(False, alias="includeCalls"),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """One workflow run (all attempts, including failed and partially completed ones): totals, per agent, per model, and
    optionally every individual provider request."""
    body = await usage_service.run_usage(conn, _project(ctx), run_id)
    if include_calls:
        body["calls"] = await usage_service.run_calls(conn, _project(ctx), run_id)
    return body


@router.get("/agents/{agent_id}/usage")
async def agent_usage(
    agent_id: UUID,
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """One agent's consumption over [from, to) with its most recent runs (newest first, at most `limit`)."""
    body = await usage_service.agent_usage(conn, _project(ctx), agent_id, frm, to, limit)
    hidden = await workflow_access.hidden_workflows(conn, _project(ctx), ctx.workflow_viewer)
    body["runs"] = [r for r in body["runs"] if r["workflowId"] not in hidden]
    return body
