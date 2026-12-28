"""A project's MCP integrations. Permissions are the existing ones: tool:read to look, tool:create to add one and to approve a
tool, tool:update to change, test, synchronise, reject and (de)activate, tool:delete to delete, secret:manage to disconnect the
integration or to move one that holds other users' credentials. A credential is a user's own: tool:execute connects one's own
account, and no route names another user. It is write-only: no response carries it. What a response says about a credential,
and about what can be used, is about the caller."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, declares_actions, get_conn, public_marker, require_action, throttle
from nexus.api.schemas import ApiModel
from nexus.application import integration_service, mcp_oauth
from nexus.application.ports import McpGateway, McpUnavailableError
from nexus.core.errors import PermissionRequiredError, PreconditionFailedError, ValidationFailedError
from nexus.domain.integrations import (
    AUTH_ENTRA,
    AUTH_TYPES,
    MAX_AUTH_HEADERS,
    MAX_HEADER_VALUE_CHARS,
    MAX_OAUTH_SCOPES,
    MAX_USERNAME_CHARS,
)
from nexus.domain.mcp_lifecycle import ENABLED_CREDENTIAL_SCOPES, HARMLESS_EFFECTS, MAX_ALIAS_CHARS, auth_descriptors
from nexus.domain.tools import APPROVAL_REQUIRED_EFFECTS, EFFECTS, MAX_RETRY_DELAY_SECONDS, MAX_TOOL_RETRIES

router = APIRouter(prefix="/projects/{project_id}/integrations", tags=["integrations"])


class IntegrationIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=2048)
    auth_type: str = "none"
    # with "entra": what the Microsoft sign-in asks for, e.g. ["https://mcp.dev.azure.com/.default"]
    oauth_scopes: list[str] | None = Field(default=None, max_length=MAX_OAUTH_SCOPES)
    alias: str | None = Field(default=None, max_length=MAX_ALIAS_CHARS)  # immutable; empty = derived from the name
    timeout_seconds: int | None = Field(default=None, ge=1)  # per request; empty = the platform's request timeout
    enabled: bool = True


class IntegrationPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    auth_type: str | None = None
    oauth_scopes: list[str] | None = Field(default=None, max_length=MAX_OAUTH_SCOPES)
    timeout_seconds: int | None = Field(default=None, ge=1)
    enabled: bool | None = None


class SignInStartOut(ApiModel):
    authorization_url: str  # where the browser goes to sign in with Microsoft


class CredentialIn(ApiModel):
    """The caller's own, write-only. Which field applies follows the connection's authentication type (see /auth-types)."""

    token: SecretStr | None = Field(default=None, max_length=MAX_HEADER_VALUE_CHARS)
    headers: dict[str, SecretStr] | None = Field(default=None, max_length=MAX_AUTH_HEADERS)
    username: str | None = Field(default=None, max_length=MAX_USERNAME_CHARS)  # with "basic" only, e.g. an e-mail address


class DefinitionRef(ApiModel):
    definition_id: UUID  # the definition the reviewer saw


class ApprovalIn(DefinitionRef):
    """The reviewer's policy for one tool. Defaults are the cautious ones."""

    effect: str
    requires_approval: bool = True
    is_idempotent: bool = False
    max_retries: int = 0
    retry_base_delay_seconds: Decimal | None = None
    timeout_seconds: int | None = None


class AuthFieldOut(ApiModel):
    name: str
    label: str
    input: str
    max_length: int
    max_items: int | None


class AuthTypeOut(ApiModel):
    type: str
    label: str
    description: str
    fields: list[AuthFieldOut]


class ReviewRulesOut(ApiModel):
    """The choices and bounds of a tool review. The server enforces them whatever the client offers."""

    effects: list[str]
    approval_required_effects: list[str]
    effects_refused_for_destructive: list[str]
    max_retries: int
    max_retry_delay_seconds: float


class DescriptorOut(ApiModel):
    """What the connection and review forms offer, so that none of it is written into the client."""

    review: ReviewRulesOut
    auth_types: list[AuthTypeOut]
    credential_scopes: list[str]
    max_alias_length: int
    max_timeout_seconds: float  # of one request
    operation_timeout_seconds: float  # of one whole test or synchronisation


class CredentialOut(ApiModel):
    state: str
    updated_at: datetime


class IntegrationOut(ApiModel):
    id: UUID
    name: str
    alias: str
    url: str
    auth_type: str
    oauth_scopes: list[str] | None
    credential_scope: str
    enabled: bool
    timeout_seconds: int | None
    state: str
    problem: str | None  # why none of its tools can run now
    protocol_version: str | None
    last_error: str | None
    last_error_at: datetime | None
    last_tested_at: datetime | None
    last_synced_at: datetime | None
    credential: CredentialOut | None
    tool_counts: dict[str, int]
    version: int
    created_at: datetime
    updated_at: datetime


class DefinitionOut(ApiModel):
    id: UUID
    version: int
    fingerprint: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    annotations: dict[str, bool]
    review_state: str
    reviewed_at: datetime | None


class PolicyOut(ApiModel):
    effect: str
    requires_approval: bool
    is_idempotent: bool
    max_retries: int | None
    retry_base_delay_seconds: float | None
    timeout_seconds: int | None


class CatalogToolOut(ApiModel):
    id: UUID
    remote_name: str
    status: str
    present: bool
    last_seen_at: datetime | None
    rejection_reason: str | None
    unavailable_reason: str | None
    tool_id: UUID | None
    tool_name: str | None
    assigned_agents: int
    policy: PolicyOut | None
    current: DefinitionOut | None  # what the server lists now
    approved: DefinitionOut | None  # what the executable tool uses
    changed_fields: list[str]


class TestResultOut(ApiModel):
    ok: bool
    error_code: str | None
    tool_count: int
    rejected_count: int
    protocol_version: str | None


class SyncResultOut(ApiModel):
    added: int
    changed: int
    returned: int
    missing: int
    invalid: int
    unchanged: int
    protocol_version: str | None


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _gateway(request: Request) -> McpGateway:
    gateway = request.app.state.mcp
    if gateway is None:
        raise McpUnavailableError("MCP connections are not available in this deployment")
    return gateway


def _settings(request: Request) -> integration_service.McpSettings:
    s = request.app.state.settings
    return integration_service.McpSettings(s.egress_total_timeout_seconds, s.mcp_operation_timeout_seconds)


def _offered_auth_types(request: Request) -> tuple[str, ...]:
    """A Microsoft sign-in is offered only where it is configured (ENTRA_INTEGRATION_CLIENT_ID)."""
    return tuple(t for t in AUTH_TYPES if t != AUTH_ENTRA or getattr(request.app.state, "entra_client", None) is not None)


def _check_offered(request: Request, auth_type: str | None) -> None:
    if auth_type == AUTH_ENTRA and AUTH_ENTRA not in _offered_auth_types(request):
        raise ValidationFailedError("Microsoft sign-in is not configured in this deployment (ENTRA_INTEGRATION_CLIENT_ID)")


def _integration(row: dict[str, Any]) -> IntegrationOut:
    data = {**row, "version": row["row_version"]}
    return IntegrationOut.model_validate({k: v for k, v in data.items() if k in IntegrationOut.model_fields})


async def _one(conn: AsyncConnection, ctx: AuthContext, server_id: UUID, response: Response) -> IntegrationOut:
    out = _integration(await integration_service.get_server(conn, ctx.project_id, server_id, ctx.principal.user_id))
    response.headers["ETag"] = f'"{out.version}"'
    return out


async def _tool(conn: AsyncConnection, ctx: AuthContext, server_id: UUID, catalog_tool_id: UUID) -> dict[str, Any]:
    return await integration_service.get_catalog_tool(conn, ctx.project_id, server_id, catalog_tool_id, ctx.principal.user_id)


def _expected_version(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


@router.get("/auth-types", response_model=DescriptorOut)
async def auth_types(request: Request, _: AuthContext = Depends(require_action("tool.read"))):
    return DescriptorOut.model_validate(
        {
            "auth_types": [
                AuthTypeOut.model_validate(d, from_attributes=True) for d in auth_descriptors(_offered_auth_types(request))
            ],
            "credential_scopes": list(ENABLED_CREDENTIAL_SCOPES),
            "max_alias_length": MAX_ALIAS_CHARS,
            "max_timeout_seconds": request.app.state.settings.egress_total_timeout_seconds,
            "operation_timeout_seconds": request.app.state.settings.mcp_operation_timeout_seconds,
            "review": {
                "effects": sorted(EFFECTS),
                "approval_required_effects": sorted(APPROVAL_REQUIRED_EFFECTS),
                "effects_refused_for_destructive": sorted(HARMLESS_EFFECTS),
                "max_retries": MAX_TOOL_RETRIES,
                "max_retry_delay_seconds": MAX_RETRY_DELAY_SECONDS,
            },
        }
    )


@router.get("", response_model=list[IntegrationOut])
async def list_(ctx: AuthContext = Depends(require_action("tool.read")), conn: AsyncConnection = Depends(get_conn)):
    return [_integration(r) for r in await integration_service.list_servers(conn, ctx.project_id, ctx.principal.user_id)]


@router.post("", status_code=201, response_model=IntegrationOut)
async def create(
    body: IntegrationIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("tool.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    _check_offered(request, body.auth_type)
    server_id = await integration_service.create_server(
        conn,
        request.app.state.tool_egress,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        fields=body.model_dump(),
        max_timeout=request.app.state.settings.egress_total_timeout_seconds,
        request_id=_rid(request),
    )
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/integrations/{server_id}"
    return await _one(conn, ctx, server_id, response)


@router.get("/{integration_id}", response_model=IntegrationOut)
async def get_one(
    integration_id: UUID,
    response: Response,
    ctx: AuthContext = Depends(require_action("tool.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _one(conn, ctx, integration_id, response)


@router.patch("/{integration_id}", response_model=IntegrationOut, dependencies=[declares_actions("secret.manage")])
async def patch(
    integration_id: UUID,
    body: IntegrationPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    _check_offered(request, body.auth_type)
    await integration_service.update_server(
        conn,
        request.app.state.tool_egress,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        expected_version=_expected_version(if_match),
        changes=body.model_dump(exclude_unset=True),
        max_timeout=request.app.state.settings.egress_total_timeout_seconds,
        may_manage_credentials=ctx.can("secret.manage"),
        request_id=_rid(request),
    )
    return await _one(conn, ctx, integration_id, response)


@router.delete("/{integration_id}", status_code=204)
async def delete(
    integration_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.delete")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await integration_service.delete_server(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, server_id=integration_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.put("/{integration_id}/my-credential", status_code=204)
async def set_my_credential(
    integration_id: UUID,
    body: CredentialIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.execute")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    if ctx.principal.kind == "service":  # a key's account would be one shared by everyone who holds the key
        raise PermissionRequiredError("only a person can connect an account, not an API key")
    await integration_service.set_my_credential(
        conn,
        request.app.state.cipher,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        token=None if body.token is None else body.token.get_secret_value(),
        headers=None if body.headers is None else {name: value.get_secret_value() for name, value in body.headers.items()},
        username=body.username,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@router.post("/{integration_id}/my-credential/microsoft-sign-in", response_model=SignInStartOut)
async def start_microsoft_sign_in(
    integration_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.execute")),
    conn: AsyncConnection = Depends(get_conn),
):
    """Starts connecting the caller's own Microsoft account: the browser goes to the returned address, signs in, and comes
    back through the callback below. Nothing is stored until it does."""
    if ctx.principal.kind == "service":
        raise PermissionRequiredError("only a person can connect an account, not an API key")
    client = getattr(request.app.state, "entra_client", None)
    if client is None:
        raise ValidationFailedError("Microsoft sign-in is not configured in this deployment (ENTRA_INTEGRATION_CLIENT_ID)")
    throttle(request, ctx.principal.user_id, "submit")
    url = await mcp_oauth.start_sign_in(
        conn,
        request.app.state.cipher,
        client,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        login_hint=ctx.principal.claims.login_name,
    )
    return SignInStartOut(authorization_url=url)


@router.delete("/{integration_id}/my-credential", status_code=204)
async def remove_my_credential(
    integration_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.read")),  # removing one's own only needs to see the integration
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await integration_service.remove_my_credential(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, server_id=integration_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.post("/{integration_id}/disconnect", response_model=IntegrationOut)
async def disconnect(
    integration_id: UUID,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("secret.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    await integration_service.disconnect(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, server_id=integration_id, request_id=_rid(request)
    )
    return await _one(conn, ctx, integration_id, response)


@router.post("/{integration_id}/test", response_model=TestResultOut)
async def test(
    integration_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    gateway = _gateway(request)
    throttle(request, ctx.principal.user_id, "submit")  # reaches out to another server
    return await integration_service.check_connection(
        conn,
        request.app.state.cipher,
        gateway,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        settings=_settings(request),
        request_id=_rid(request),
        tokens=getattr(request.app.state, "entra_tokens", None),
    )


@router.post("/{integration_id}/sync", response_model=SyncResultOut)
async def sync(
    integration_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    gateway = _gateway(request)
    throttle(request, ctx.principal.user_id, "submit")
    return await integration_service.sync_server(
        conn,
        request.app.state.cipher,
        gateway,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        settings=_settings(request),
        request_id=_rid(request),
        tokens=getattr(request.app.state, "entra_tokens", None),
    )


@router.get("/{integration_id}/tools", response_model=list[CatalogToolOut])
async def catalog(
    integration_id: UUID, ctx: AuthContext = Depends(require_action("tool.read")), conn: AsyncConnection = Depends(get_conn)
):
    return await integration_service.list_catalog(conn, ctx.project_id, integration_id, ctx.principal.user_id)


@router.post("/{integration_id}/tools/{catalog_tool_id}/approve", response_model=CatalogToolOut)
async def approve(
    integration_id: UUID,
    catalog_tool_id: UUID,
    body: ApprovalIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    await integration_service.approve_tool(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        catalog_id=catalog_tool_id,
        definition_id=body.definition_id,
        policy=body.model_dump(exclude={"definition_id"}),
        max_timeout=request.app.state.settings.egress_total_timeout_seconds,
        request_id=_rid(request),
    )
    return await _tool(conn, ctx, integration_id, catalog_tool_id)


@router.post("/{integration_id}/tools/{catalog_tool_id}/reject", response_model=CatalogToolOut)
async def reject(
    integration_id: UUID,
    catalog_tool_id: UUID,
    body: DefinitionRef,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    await integration_service.reject_tool(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        catalog_id=catalog_tool_id,
        definition_id=body.definition_id,
        request_id=_rid(request),
    )
    return await _tool(conn, ctx, integration_id, catalog_tool_id)


async def _set_active(
    request: Request, ctx: AuthContext, conn: AsyncConnection, integration_id: UUID, catalog_tool_id: UUID, active: bool
) -> dict[str, Any]:
    await integration_service.set_tool_active(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        server_id=integration_id,
        catalog_id=catalog_tool_id,
        active=active,
        request_id=_rid(request),
    )
    return await _tool(conn, ctx, integration_id, catalog_tool_id)


@router.post("/{integration_id}/tools/{catalog_tool_id}/activate", response_model=CatalogToolOut)
async def activate(
    integration_id: UUID,
    catalog_tool_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _set_active(request, ctx, conn, integration_id, catalog_tool_id, True)


@router.post("/{integration_id}/tools/{catalog_tool_id}/deactivate", response_model=CatalogToolOut)
async def deactivate(
    integration_id: UUID,
    catalog_tool_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await _set_active(request, ctx, conn, integration_id, catalog_tool_id, False)


# -- where Microsoft returns the browser ----------------------------------------------------------------------------------
# Reached by a browser redirect, so without a bearer token: what proves who it is for is the single-use `state` of a sign-in
# that an authenticated person started (see nexus.application.mcp_oauth). It only ever redirects to the web app.
oauth_router = APIRouter(prefix="/integrations/oauth", tags=["integrations"])

_SIGN_IN_PARAMS = ("code", "state", "error", "session_state", "client_info")


@oauth_router.get("/entra/callback", include_in_schema=False, dependencies=[Depends(public_marker)])
async def microsoft_sign_in_callback(request: Request, conn: AsyncConnection = Depends(get_conn)) -> RedirectResponse:
    client = getattr(request.app.state, "entra_client", None)
    web_app = f"{request.app.state.settings.frontend_base_url_effective}/integrations"
    host = request.client.host if request.client else "unknown"
    if request.app.state.limiters["api"].check(f"sign-in:{host}"):
        return RedirectResponse(f"{web_app}?oauth=error&code=rate_limited", status_code=303)
    if client is None:
        return RedirectResponse(f"{web_app}?oauth=error&code=not_configured", status_code=303)
    params = {k: v for k, v in request.query_params.items() if k in _SIGN_IN_PARAMS and len(v) <= 8192}
    outcome = await mcp_oauth.finish_sign_in(conn, request.app.state.cipher, client, params=params)
    query = {"oauth": "connected" if outcome.reason is None else "error"}
    if outcome.server_id is not None:
        query["integration"] = str(outcome.server_id)
    if outcome.project_id is not None:
        query["project"] = str(outcome.project_id)
    if outcome.reason is not None:
        query["code"] = outcome.reason
    return RedirectResponse(f"{web_app}?{urlencode(query)}", status_code=303)
