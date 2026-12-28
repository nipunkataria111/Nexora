from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import agent_service, model_discovery_service
from nexus.core.errors import PreconditionFailedError

router = APIRouter(prefix="/projects/{project_id}/agents", tags=["agents"])


class AgentIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    instructions: str = Field(default="", max_length=50_000)
    llm_configuration_id: UUID | None = None
    model_id: str | None = Field(default=None, max_length=200)
    status: str = "active"
    temperature: Decimal | None = None
    max_output_tokens: int | None = None
    max_tokens: int | None = None
    max_cost: Decimal | None = None
    max_turns: int | None = None
    max_tool_calls: int | None = None
    # The agent's context budget (<= the model's context capacity); null = the model's capacity. Required for Ollama.
    context_tokens: int | None = Field(default=None, gt=0)
    generation_options: dict[str, Any] = Field(default_factory=dict)


class AgentPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, max_length=50_000)
    llm_configuration_id: UUID | None = None
    model_id: str | None = Field(default=None, max_length=200)
    status: str | None = None
    temperature: Decimal | None = None
    max_output_tokens: int | None = None
    max_tokens: int | None = None
    max_cost: Decimal | None = None
    max_turns: int | None = None
    max_tool_calls: int | None = None
    context_tokens: int | None = Field(default=None, gt=0)
    generation_options: dict[str, Any] | None = None


class RuntimeOut(ApiModel):
    """What a run of the agent uses (before project/system ceilings), separate from the model's own limits."""

    context_tokens: int | None
    context_tokens_source: str | None = Field(description='"agent" (its own budget) or "model" (the model capacity)')
    max_output_tokens: int | None
    temperature: Decimal | None
    top_p: float | None
    model_context_tokens: int | None
    provider: str | None


class AgentOut(ApiModel):
    id: UUID
    name: str
    description: str
    instructions: str
    llm_configuration_id: UUID | None
    model_id: str | None
    status: str
    temperature: Decimal | None
    max_output_tokens: int | None
    max_tokens: int | None
    max_cost: Decimal | None
    max_turns: int | None
    max_tool_calls: int | None
    context_tokens: int | None = None
    generation_options: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    runtime: RuntimeOut | None = None  # single-agent responses only (create / read / update)
    warnings: list[str] = Field(default_factory=list)


def _out(row: dict, view: dict | None = None) -> AgentOut:
    return AgentOut.model_validate({**{k: v for k, v in row.items() if k in AgentOut.model_fields}, **(view or {})})


def _discover(request: Request, conn: AsyncConnection) -> agent_service.Discover:
    s = request.app.state
    return lambda cfg_id, model_id: model_discovery_service.context_capacity(conn, s.cipher, s.egress, cfg_id, model_id)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _etag(response: Response, row: dict) -> None:
    response.headers["ETag"] = f'"{row["row_version"]}"'


@router.post("", status_code=201, response_model=AgentOut)
async def create(
    body: AgentIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("agent.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    agent_id = await agent_service.create_agent(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        fields=body.model_dump(),
        discover=_discover(request, conn),
        defaults=request.app.state.settings.agent_default_limits,
        request_id=_rid(request),
    )
    row = await agent_service.get_agent(conn, ctx.project_id, agent_id)
    _etag(response, row)
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/agents/{agent_id}"
    return _out(row, await agent_service.runtime_view(conn, row))


@router.get("")
async def list_(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    status: str | None = None,
    ctx: AuthContext = Depends(require_action("agent.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await agent_service.list_agents(conn, ctx.project_id, limit + 1, decode_cursor(cursor), status)
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [_out(r).model_dump(by_alias=True, mode="json") for r in p["items"]]
    return p


@router.get("/{agent_id}", response_model=AgentOut)
async def get_one(
    agent_id: UUID,
    response: Response,
    ctx: AuthContext = Depends(require_action("agent.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    row = await agent_service.get_agent(conn, ctx.project_id, agent_id)
    _etag(response, row)
    return _out(row, await agent_service.runtime_view(conn, row))


@router.patch("/{agent_id}", response_model=AgentOut)
async def patch(
    agent_id: UUID,
    body: AgentPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        expected = int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None
    await agent_service.update_agent(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        agent_id=agent_id,
        expected_version=expected,
        changes=body.model_dump(exclude_unset=True),
        discover=_discover(request, conn),
        request_id=_rid(request),
    )
    row = await agent_service.get_agent(conn, ctx.project_id, agent_id)
    _etag(response, row)
    return _out(row, await agent_service.runtime_view(conn, row))


@router.delete("/{agent_id}", status_code=204)
async def delete(
    agent_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.delete")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await agent_service.delete_agent(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, agent_id=agent_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.get("/{agent_id}/tools")
async def list_tools(
    agent_id: UUID, ctx: AuthContext = Depends(require_action("agent.read")), conn: AsyncConnection = Depends(get_conn)
):
    return {"toolIds": [str(t) for t in await agent_service.list_agent_tools(conn, ctx.project_id, agent_id)]}


@router.put("/{agent_id}/tools/{tool_id}", status_code=204)
async def add_tool(
    agent_id: UUID,
    tool_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await agent_service.add_tool(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, agent_id=agent_id, tool_id=tool_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.delete("/{agent_id}/tools/{tool_id}", status_code=204)
async def remove_tool(
    agent_id: UUID,
    tool_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await agent_service.remove_tool(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, agent_id=agent_id, tool_id=tool_id, request_id=_rid(request)
    )
    return Response(status_code=204)
