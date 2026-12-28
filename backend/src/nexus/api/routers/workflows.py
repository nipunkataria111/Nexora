from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import workflow_access, workflow_service
from nexus.core.errors import PreconditionFailedError, ValidationFailedError
from nexus.domain.workflow_types import type_of
from nexus.domain.workflows import ORCHESTRATION_FIELDS

router = APIRouter(prefix="/projects/{project_id}/workflows", tags=["workflows"])


class StepIn(ApiModel):
    # An orchestration step's settings (participants, roles, limits, routes) are the fields the workflow-type registry
    # declares; any other unknown field is still refused. Their values are checked by the single validator.
    model_config = ConfigDict(**{**ApiModel.model_config, "extra": "allow"})

    key: str
    type: str
    agent_id: UUID | None = None
    tool_id: UUID | None = None
    parallel_agent_ids: list[UUID] = Field(default_factory=list, max_length=16)
    reads: list[str] = Field(default_factory=list, max_length=100)
    writes: list[str] = Field(default_factory=list, max_length=100)
    question: str | None = Field(default=None, max_length=2100)  # human_input only; the validator enforces the real rules
    options: list[str] | None = Field(default=None, max_length=30)
    # accepted only so the single validator can answer 422 `workflow.field_unsupported` (ADR-005) instead of ignoring them
    objective: Any = None
    tool_arguments: Any = None
    expected_output: Any = None
    step_budget: Any = None
    retry: Any = None

    @model_validator(mode="after")
    def _only_known_extras(self) -> "StepIn":
        unknown = sorted(set(self.model_extra or {}) - ORCHESTRATION_FIELDS)
        if unknown:
            raise ValueError(f"unknown step fields: {', '.join(unknown)}")
        return self


class EdgeIn(ApiModel):
    from_: str = Field(alias="from")
    to: str
    when: str | None = None
    default: bool = False
    max_iterations: int | None = None  # a router branch that loops back: how many times it may be taken


class WorkflowIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    workflow_type_id: UUID | None = None
    entry_step_key: str
    budget: dict[str, Any] | None = None
    input_definitions: dict[str, Any] = Field(default_factory=dict)
    steps: list[StepIn] = Field(max_length=200)
    edges: list[EdgeIn] = Field(max_length=600)
    handoff_policy: Any = None
    # the phase a new workflow is created in (required to create; its roles decide who sees the workflow). Ignored on replace.
    phase_id: UUID | None = None
    # only for a workflow that is in no phase (older workflows); a workflow in a phase takes the roles of the phase
    assigned_role_ids: list[UUID] | None = Field(default=None, max_length=100)


class PublishIn(ApiModel):
    notes: str | None = Field(default=None, max_length=2000)


class DuplicateIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    phase_id: UUID  # the phase the copy goes into


def _definition(body: WorkflowIn) -> dict[str, Any]:
    d = body.model_dump(
        by_alias=True,
        mode="json",
        exclude_unset=True,
        exclude={"name", "description", "workflow_type_id", "assigned_role_ids", "phase_id"},
    )
    d.setdefault("inputDefinitions", {})
    return d


def _phase(p: dict | None) -> dict[str, Any] | None:
    """The phase a workflow is in, with the roles that see it (the workflow's own assignment is only for older, unphased ones)."""
    return None if p is None else {"id": p["id"], "name": p["name"], "roleRestricted": p["role_restricted"], "roles": p["roles"]}


def _summary(r: dict) -> dict[str, Any]:
    return {
        "id": str(r["id"]),
        "name": r["name"],
        "description": r["description"],
        "status": r["status"],
        "workflowTypeId": str(r["workflow_type_id"]) if r["workflow_type_id"] else None,
        "draftRevision": r["draft_revision"],
        "hasPublishedVersion": r["published_version_id"] is not None,
        "assignedRoles": r["assigned_roles"],
        "phase": _phase(r.get("phase")),
        "createdAt": r["created_at"].isoformat(),
        "updatedAt": r["updated_at"].isoformat(),
    }


def _full(r: dict) -> dict[str, Any]:
    return {
        **_summary(r),
        "publishedVersion": r["published_version"],
        "workflowType": type_of(r["definition"]),  # derived from the definition (the registry's code)
        **r["definition"],
    }


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _etag(response: Response, row: dict) -> None:
    response.headers["ETag"] = f'"{row["row_version"]}"'


def _expected(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


# declared before "/{workflow_id}", which would otherwise claim the path
@router.get("/role-options")
async def role_options(_: AuthContext = Depends(require_action("workflow.read")), conn: AsyncConnection = Depends(get_conn)):
    return {"items": await workflow_access.role_options(conn)}


@router.post("", status_code=201)
async def create(
    body: WorkflowIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("workflow.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    if body.phase_id is None:
        raise ValidationFailedError("phaseId: choose the phase this workflow belongs to")
    if body.assigned_role_ids:
        raise ValidationFailedError("assignedRoleIds: a new workflow takes the roles of its phase; give the roles to the phase")
    wid = await workflow_service.create_workflow(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        name=body.name,
        description=body.description,
        workflow_type_id=body.workflow_type_id,
        definition=_definition(body),
        phase_id=body.phase_id,
        viewer=ctx.workflow_viewer,
        request_id=_rid(request),
    )
    row = await workflow_service.detail(conn, ctx.project_id, wid)
    _etag(response, row)
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/workflows/{wid}"
    return _full(row)


@router.get("")
async def list_(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    status: str | None = None,
    workflow_type_id: UUID | None = Query(None, alias="workflowTypeId"),
    search: str | None = Query(None, max_length=120),
    ctx: AuthContext = Depends(require_action("workflow.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await workflow_service.list_workflows(
        conn, ctx.project_id, limit + 1, decode_cursor(cursor), status, workflow_type_id, search, ctx.workflow_viewer
    )
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [_summary(r) for r in p["items"]]
    return p


@router.get("/{workflow_id}")
async def get_one(
    workflow_id: UUID,
    response: Response,
    ctx: AuthContext = Depends(require_action("workflow.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    row = await workflow_service.detail(conn, ctx.project_id, workflow_id)
    _etag(response, row)
    return _full(row)


@router.put("/{workflow_id}")
async def replace(
    workflow_id: UUID,
    body: WorkflowIn,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("workflow.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    await workflow_service.replace_workflow(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        workflow_id=workflow_id,
        expected_version=_expected(if_match),
        name=body.name,
        description=body.description,
        workflow_type_id=body.workflow_type_id,
        definition=_definition(body),
        role_ids=body.assigned_role_ids,
        viewer=ctx.workflow_viewer,
        request_id=_rid(request),
    )
    row = await workflow_service.detail(conn, ctx.project_id, workflow_id)
    _etag(response, row)
    return _full(row)


@router.delete("/{workflow_id}", status_code=204)
async def delete(
    workflow_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("workflow.delete")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await workflow_service.delete_workflow(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, workflow_id=workflow_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.post("/{workflow_id}/validate")
async def validate(
    workflow_id: UUID, ctx: AuthContext = Depends(require_action("workflow.read")), conn: AsyncConnection = Depends(get_conn)
):
    issues = await workflow_service.validate_stored(conn, ctx.project_id, workflow_id)
    return {"valid": not issues, "issues": [i.as_dict() for i in issues], "warnings": []}


@router.post("/{workflow_id}/publish", status_code=201)
async def publish(
    workflow_id: UUID,
    request: Request,
    body: PublishIn | None = None,
    ctx: AuthContext = Depends(require_action("workflow.publish")),
    conn: AsyncConnection = Depends(get_conn),
):
    version, sha = await workflow_service.publish(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        workflow_id=workflow_id,
        notes=body.notes if body else None,
        request_id=_rid(request),
    )
    return {"version": version, "definitionSha256": sha, "warnings": []}


@router.post("/{workflow_id}/activate")
async def activate(
    workflow_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("workflow.publish")),
    conn: AsyncConnection = Depends(get_conn),
):
    return {
        "status": await workflow_service.set_status(
            conn,
            actor=ctx.principal.user_id,
            project_id=ctx.project_id,
            workflow_id=workflow_id,
            action="activate",
            request_id=_rid(request),
        )
    }


@router.post("/{workflow_id}/pause")
async def pause(
    workflow_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("workflow.publish")),
    conn: AsyncConnection = Depends(get_conn),
):
    return {
        "status": await workflow_service.set_status(
            conn,
            actor=ctx.principal.user_id,
            project_id=ctx.project_id,
            workflow_id=workflow_id,
            action="pause",
            request_id=_rid(request),
        )
    }


@router.post("/{workflow_id}/duplicate", status_code=201)
async def duplicate(
    workflow_id: UUID,
    body: DuplicateIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("workflow.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    wid = await workflow_service.duplicate(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        workflow_id=workflow_id,
        name=body.name,
        phase_id=body.phase_id,
        viewer=ctx.workflow_viewer,
        request_id=_rid(request),
    )
    row = await workflow_service.detail(conn, ctx.project_id, wid)
    _etag(response, row)
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/workflows/{wid}"
    return _full(row)


@router.get("/{workflow_id}/stats")
async def stats(
    workflow_id: UUID,
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = Query(None),
    ctx: AuthContext = Depends(require_action("workflow.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await workflow_service.stats(conn, ctx.project_id, workflow_id, frm, to)  # type: ignore[arg-type]


@router.get("/{workflow_id}/versions")
async def versions(
    workflow_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    before: int | None = Query(None, ge=1),
    ctx: AuthContext = Depends(require_action("workflow.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await workflow_service.list_versions(conn, ctx.project_id, workflow_id, limit + 1, before)
    more = len(rows) > limit
    rows = rows[:limit]
    items = [
        {
            "version": r["version"],
            "definitionSha256": r["definition_sha256"],
            "publishedAt": r["published_at"].isoformat(),
            "notes": r["notes"],
        }
        for r in rows
    ]
    return {"items": items, "page": {"limit": limit, "nextBefore": rows[-1]["version"] if more and rows else None}}


@router.get("/{workflow_id}/versions/{version}")
async def get_version(
    workflow_id: UUID,
    version: int,
    ctx: AuthContext = Depends(require_action("workflow.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    r = await workflow_service.get_version(conn, ctx.project_id, workflow_id, version)
    published: datetime = r["published_at"]
    return {
        "version": r["version"],
        "definitionSha256": r["definition_sha256"],
        "publishedAt": published.isoformat(),
        "notes": r["notes"],
        "definition": r["definition"],
    }
