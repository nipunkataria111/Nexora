"""Auto mode of the AI Workspace: which of the project's workflows fits a request.

It chooses and nothing else. The client then starts the chosen workflow with `POST /runs`, so an auto-chosen run is validated,
audited and executed exactly like one a person chose. Whoever may start runs may ask; only workflows they can see are considered.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action, throttle
from nexus.api.schemas import ApiModel
from nexus.application import audit_service, workflow_routing_service
from nexus.core.logging import bind_context

router = APIRouter(prefix="/projects/{project_id}/workflow-routing", tags=["workflows"])


class RoutingIn(ApiModel):
    instruction: str = Field(min_length=1, max_length=20_000)
    # names only: they help the choice ("requirements.pdf"); the files themselves are not sent
    attachment_names: list[Annotated[str, StringConstraints(max_length=260)]] = Field(default_factory=list, max_length=50)
    previous_workflow_id: UUID | None = None
    phase_id: UUID | None = None  # choose only among this project phase's workflows


@router.post("")
async def choose(
    body: RoutingIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("run.start")),
    conn: AsyncConnection = Depends(get_conn),
):
    model = request.app.state.workflow_router
    if model is None:
        raise workflow_routing_service.RoutingUnavailableError("Auto mode is not available. Choose a workflow yourself.")
    throttle(request, ctx.principal.user_id, "route")  # each call reaches a model
    assert ctx.project_id is not None  # noqa: S101 - a project action always carries its project
    bind_context(project_id=str(ctx.project_id))
    prepared = await workflow_routing_service.prepare(
        conn, project_id=ctx.project_id, viewer=ctx.workflow_viewer, phase_id=body.phase_id
    )
    await conn.commit()  # releases the project's share lock
    await conn.close()  # never hold a pooled connection while a model answers
    result = await workflow_routing_service.decide(
        model,
        prepared,
        request=body.instruction,
        attachment_names=body.attachment_names,
        previous_workflow_id=body.previous_workflow_id,
    )
    async with request.app.state.engine.begin() as audit:
        await audit_service.record(
            audit,
            actor=ctx.principal.user_id,
            action="workflow.route",
            target_type="workflow",
            target_id=result.workflow_id,
            project_id=ctx.project_id,
            request_id=getattr(request.state, "request_id", None),
            details={  # never the request's text
                "outcome": result.outcome,
                "candidates": len(prepared.candidates),
                "model": result.model_id,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
            },
        )
    return {
        "outcome": result.outcome,
        "workflowId": result.workflow_id,
        "workflowName": result.workflow_name,
        "reason": result.reason,
    }
