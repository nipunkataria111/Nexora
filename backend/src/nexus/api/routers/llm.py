from datetime import datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authenticated_only, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import config_service, llm_service, model_discovery_service
from nexus.core.errors import PreconditionFailedError
from nexus.domain.agent_defaults import default_limits
from nexus.domain.llm_providers import REGISTRY

router = APIRouter(prefix="/admin/llm-configurations", tags=["llm-configurations"])
# Read-only, secret-free views for people who build agents (project permission, not the system llm_configuration:read).
project_router = APIRouter(prefix="/projects/{project_id}/llm-options", tags=["llm-configurations"])
providers_router = APIRouter(prefix="/llm-providers", tags=["llm-configurations"])


class LlmConfigIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    provider: str
    base_url: str = Field(max_length=2048)
    models_path: str | None = None
    api_key_header: str | None = Field(default=None, max_length=64)
    api_key_prefix: str | None = Field(default=None, max_length=32)
    additional_headers: dict[str, str] = Field(default_factory=dict, max_length=20)
    # write-only: encrypted into the database, never returned. Required unless the provider's auth is optional (Ollama).
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    request_timeout_seconds: int | None = Field(default=None, ge=1, le=3600)


class LlmConfigPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=2048)
    models_path: str | None = None
    api_key_header: str | None = Field(default=None, max_length=64)
    api_key_prefix: str | None = Field(default=None, max_length=32)
    additional_headers: dict[str, str] | None = Field(default=None, max_length=20)
    # supplying it replaces the key; an explicit null REMOVES it (only for providers whose auth is optional)
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    request_timeout_seconds: int | None = Field(default=None, ge=1, le=3600)


class LlmConfigOut(ApiModel):
    id: UUID
    name: str
    provider: str
    provider_display_name: str | None = None
    auth_mode: str | None = None
    request_timeout_seconds: int | None = None
    base_url: str | None  # nullable column: one row without it must not fail the whole list
    models_path: str | None
    api_key_header: str | None
    api_key_prefix: str | None
    additional_headers: dict[str, str]
    revision: int
    secret_configured: bool
    api_key_hint: str | None = Field(
        default=None, description="Last 4 characters of the stored key (keys of 20+ characters only); never the key itself"
    )
    api_key_updated_at: datetime | None = None
    used_by_agents: int
    created_at: datetime
    updated_at: datetime


class TestOut(ApiModel):
    ok: bool
    latency_ms: int
    status_class: str
    # unreachable | dns_failure | timeout | auth_failed | not_found | rate_limited | rejected | upstream_error |
    # bad_response | egress_denied:<reason>. Never upstream text or an address.
    reason: str | None = None
    model_count: int | None = None


class ModelOut(ApiModel):
    model_id: str
    display_name: str | None = None
    context_tokens: int | None = Field(default=None, description="null: not reported by the provider's listing")


class AgentDefaultsOut(ApiModel):
    """The limits a new agent gets when it leaves them out. The context budget is the model's capacity."""

    max_output_tokens: int
    max_tokens: int
    max_cost: Decimal
    max_turns: int
    max_tool_calls: int
    temperature: Decimal
    top_p: float | None = None


class ModelContextOut(ApiModel):
    context_tokens: int | None = Field(description="null: the capacity could not be discovered")
    max_output_tokens: int = Field(description="default output limit that fits this model's capacity")


class ProviderOut(ApiModel):
    key: str
    display_name: str
    hosting: str
    auth: str
    default_base_url: str | None
    allow_http: bool
    requires_models_path: bool
    discovery: str
    generation_options: list[str]
    requires_context_budget: bool


class AgentLlmOptionOut(ApiModel):
    id: UUID
    name: str
    provider: str
    provider_display_name: str
    endpoint_host: str
    requires_context_budget: bool


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _version(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


def _out(d: dict) -> LlmConfigOut:
    return LlmConfigOut.model_validate({k: v for k, v in d.items() if k != "row_version"})


@router.get("")
async def list_configs(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    _: AuthContext = Depends(require_action("llm_configuration.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await llm_service.list_configs(conn, limit + 1, decode_cursor(cursor))
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [_out(r).model_dump(by_alias=True, mode="json") for r in p["items"]]
    return p


@router.post("", status_code=201, response_model=LlmConfigOut)
async def create(
    body: LlmConfigIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("llm_configuration.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state
    cfg_id = await llm_service.create_config(
        conn,
        s.cipher,
        s.egress,
        actor=ctx.principal.user_id,
        name=body.name,
        provider=body.provider,
        base_url=body.base_url,
        models_path=body.models_path,
        api_key_header=body.api_key_header,
        api_key_prefix=body.api_key_prefix,
        additional_headers=body.additional_headers,
        api_key=body.api_key.get_secret_value() if body.api_key is not None else None,
        request_timeout_seconds=body.request_timeout_seconds,
        request_id=_rid(request),
    )
    d = await llm_service.get_config(conn, cfg_id)
    response.headers["ETag"] = f'"{d["row_version"]}"'
    response.headers["Location"] = f"/api/v1/admin/llm-configurations/{cfg_id}"
    return _out(d)


@router.get("/{config_id}", response_model=LlmConfigOut)
async def get_one(
    config_id: UUID,
    response: Response,
    _: AuthContext = Depends(require_action("llm_configuration.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    d = await llm_service.get_config(conn, config_id)
    response.headers["ETag"] = f'"{d["row_version"]}"'
    return _out(d)


@router.patch("/{config_id}", response_model=LlmConfigOut)
async def patch(
    config_id: UUID,
    body: LlmConfigPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("llm_configuration.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    version = _version(if_match)
    s = request.app.state
    fields = {k: v for k, v in body.model_dump(exclude={"api_key"}, exclude_unset=True).items()}
    await llm_service.update_config(
        conn,
        s.cipher,
        s.egress,
        actor=ctx.principal.user_id,
        cfg_id=config_id,
        expected_version=version,
        fields=fields,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        remove_api_key="api_key" in body.model_fields_set and body.api_key is None,
        request_id=_rid(request),
    )
    d = await llm_service.get_config(conn, config_id)
    response.headers["ETag"] = f'"{d["row_version"]}"'
    return _out(d)


@router.delete("/{config_id}", status_code=204)
async def delete(
    config_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("llm_configuration.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await llm_service.delete_config(conn, actor=ctx.principal.user_id, cfg_id=config_id, request_id=_rid(request))
    return Response(status_code=204)


@router.post("/{config_id}/test", response_model=TestOut)
async def test(
    config_id: UUID,
    request: Request,
    _: AuthContext = Depends(require_action("llm_configuration.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state
    return TestOut.model_validate(await llm_service.test_connection(conn, s.cipher, s.egress, config_id))


# -- provider registry (any signed-in user: static, secret-free) ---------------------------------------------------------
@providers_router.get("", response_model=list[ProviderOut])
async def providers(_: Principal = Depends(authenticated_only)):
    return [
        ProviderOut(
            key=d.key,
            display_name=d.display_name,
            hosting=d.hosting,
            auth=d.auth,
            default_base_url=d.default_base_url,
            allow_http=d.allow_http,
            requires_models_path=d.models_path is None,
            discovery=d.discovery,
            generation_options=sorted(d.generation_options),
            requires_context_budget=d.requires_agent_context_budget,
        )
        for d in REGISTRY.values()
    ]


# -- agent authors: what an agent editor needs, inside a project (agent:read); no credentials or admin fields -------------
@project_router.get("", response_model=list[AgentLlmOptionOut])
async def agent_llm_options(_: AuthContext = Depends(require_action("agent.read")), conn: AsyncConnection = Depends(get_conn)):
    return [AgentLlmOptionOut.model_validate(o) for o in await model_discovery_service.agent_options(conn)]


async def _defaults(request: Request, conn: AsyncConnection, project_id: UUID, context_budget: int | None = None) -> dict:
    ceilings = await config_service.load_ceilings(conn)
    project = await config_service.load_project_layer(conn, project_id)
    return default_limits(request.app.state.settings.agent_default_limits, ceilings, project, context_budget)


@project_router.get("/agent-defaults", response_model=AgentDefaultsOut)
async def agent_defaults(
    request: Request, ctx: AuthContext = Depends(require_action("agent.read")), conn: AsyncConnection = Depends(get_conn)
):
    return AgentDefaultsOut.model_validate(await _defaults(request, conn, ctx.project_id))


@project_router.get("/{config_id}/models", response_model=list[ModelOut])
async def agent_llm_models(
    config_id: UUID,
    request: Request,
    _: AuthContext = Depends(require_action("agent.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state
    return [ModelOut.model_validate(m) for m in await model_discovery_service.list_models(conn, s.cipher, s.egress, config_id)]


@project_router.get("/{config_id}/model-context", response_model=ModelContextOut)
async def model_context(
    config_id: UUID,
    request: Request,
    model_id: str = Query(alias="modelId", min_length=1, max_length=200),
    ctx: AuthContext = Depends(require_action("agent.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state
    capacity = await model_discovery_service.context_capacity(conn, s.cipher, s.egress, config_id, model_id)
    defaults = await _defaults(request, conn, ctx.project_id, capacity)
    return ModelContextOut(context_tokens=capacity, max_output_tokens=defaults["max_output_tokens"])
