from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field, field_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, declares_actions, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import integration_service, tool_service
from nexus.core.errors import PermissionRequiredError, PreconditionFailedError, ValidationFailedError
from nexus.domain.mcp_lifecycle import KIND_MCP

router = APIRouter(prefix="/projects/{project_id}/tools", tags=["tools"])

MAX_UNPAGED_TOOLS = 1000
_REST_KIND_NAMES = ("", "http", "https")  # what the Tools form pre-fills or suggests for a REST tool


class _ToolText(ApiModel):
    """The Tools form takes these as free text, so letter case and surrounding spaces do not matter."""

    @field_validator("kind", "effect", "result_shaping", "shaping", mode="before", check_fields=False)
    @classmethod
    def _lowercase(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("kind", check_fields=False)
    @classmethod
    def _rest_aliases(cls, v: str) -> str:
        return "rest" if v in _REST_KIND_NAMES else v


class ToolIn(_ToolText):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    kind: str = "rest"
    target: str = Field(max_length=2048)
    parameters_schema: dict[str, Any]
    effect: str
    result_shaping: str = "default"
    shaping: str | None = None  # the same setting as resultShaping; empty = "default"
    enabled: bool = True
    timeout_seconds: float  # required: no hidden default
    max_retries: int  # required: no hidden default
    retry_base_delay_seconds: Decimal | None = None
    is_idempotent: bool = False
    requires_approval: bool = False
    secret_ref_id: UUID | None = None
    credential_key: str | None = Field(default=None, max_length=120)  # name of a project secret ref; empty = none


class ToolReplace(ToolIn):
    """PUT: the whole form. A field that is left out keeps its stored value."""

    id: UUID | None = None


class ToolPatch(_ToolText):  # kind is immutable
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    target: str | None = Field(default=None, max_length=2048)
    parameters_schema: dict[str, Any] | None = None
    effect: str | None = None
    result_shaping: str | None = None
    shaping: str | None = None
    enabled: bool | None = None
    timeout_seconds: float | None = None
    max_retries: int | None = None
    retry_base_delay_seconds: Decimal | None = None
    is_idempotent: bool | None = None
    requires_approval: bool | None = None
    secret_ref_id: UUID | None = None
    credential_key: str | None = Field(default=None, max_length=120)


class ToolIntegrationOut(ApiModel):
    """Only for a tool that comes from an integration."""

    id: UUID
    name: str
    catalog_tool_id: UUID
    status: str
    available: bool  # the caller could run it now
    unavailable_reason: str | None
    assignable: bool  # it can be given to an agent: that needs nobody's own credential


class ToolOut(ApiModel):
    id: UUID
    name: str
    description: str
    kind: str
    target: str | None
    parameters_schema: dict[str, Any]
    effect: str
    result_shaping: str
    shaping: str
    enabled: bool
    timeout_seconds: float | None
    max_retries: int | None
    retry_base_delay_seconds: float | None  # a JSON number, not a decimal string
    is_idempotent: bool
    requires_approval: bool
    secret_ref_id: UUID | None
    credential_key: str
    version: int
    created_at: datetime
    updated_at: datetime
    integration: ToolIntegrationOut | None = None


def _out(row: dict, integration: dict | None = None) -> ToolOut:
    data = {**row, "shaping": row["result_shaping"], "credential_key": row["credential_key"] or "", "integration": integration}
    return ToolOut.model_validate({k: v for k, v in data.items() if k in ToolOut.model_fields})


async def _outs(conn: AsyncConnection, ctx: AuthContext, rows: list[dict]) -> list[ToolOut]:
    ids = [r["id"] for r in rows if r["kind"] == KIND_MCP]
    found = await integration_service.tool_integrations(conn, ctx.project_id, ids, ctx.principal.user_id)
    return [_out(r, found.get(r["id"])) for r in rows]


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _need_secret_use(ctx: AuthContext, ref) -> None:
    if ref is not None and not ctx.can("secret.use"):
        raise PermissionRequiredError("permission 'secret:use' is required to attach a secret reference")


def _resolve_shaping(fields: dict) -> None:
    """Folds `shaping` into `result_shaping`."""
    value = fields.pop("shaping", None)
    if value is None:
        return
    value = value or "default"
    if fields.get("result_shaping") not in (None, value):
        raise ValidationFailedError("shaping and resultShaping disagree; send only one")
    fields["result_shaping"] = value


async def _resolve_credential_key(conn: AsyncConnection, ctx: AuthContext, fields: dict, current: dict | None = None) -> None:
    """Folds `credential_key` into `secret_ref_id`. None = not sent; "" = no secret."""
    key = fields.pop("credential_key", None)
    if key is None:
        return
    key = key.strip()
    if current is not None and key == (current["credential_key"] or ""):
        ref_id = current["secret_ref_id"]  # the form sends the stored value back: no change
    elif not key:
        ref_id = None
    else:
        _need_secret_use(ctx, key)  # before the lookup, so that it cannot be used to probe secret names
        ref_id = await tool_service.secret_ref_id_by_name(conn, ctx.project_id, key)
    if fields.get("secret_ref_id") not in (None, ref_id):
        raise ValidationFailedError("credentialKey and secretRefId disagree; send only one")
    fields["secret_ref_id"] = ref_id


def _need_secret_use_for_change(ctx: AuthContext, current: dict, changes: dict) -> None:
    """Attaching another secret, or moving the endpoint a secret is sent to. Without the second rule, anyone who may edit
    tools could point an existing tool at their own server and receive its secret."""
    ref = changes.get("secret_ref_id", current["secret_ref_id"])
    if ref != current["secret_ref_id"] or changes.get("target", current["target"]) != current["target"]:
        _need_secret_use(ctx, ref)


def _expected_version(if_match: str) -> int:
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


@router.post("", status_code=201, response_model=ToolOut, dependencies=[declares_actions("secret.use")])
async def create(
    body: ToolIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("tool.create")),
    conn: AsyncConnection = Depends(get_conn),
):
    _need_secret_use(ctx, body.secret_ref_id)
    fields = body.model_dump()
    if "result_shaping" not in body.model_fields_set:
        fields["result_shaping"] = None  # so that the model default does not disagree with `shaping`
    _resolve_shaping(fields)
    fields["result_shaping"] = fields["result_shaping"] or "default"
    await _resolve_credential_key(conn, ctx, fields)
    tool_id = await tool_service.create_tool(
        conn,
        request.app.state.tool_egress,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        fields=fields,
        max_timeout=request.app.state.settings.egress_total_timeout_seconds,
        request_id=_rid(request),
    )
    row = await tool_service.get_tool(conn, ctx.project_id, tool_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/tools/{tool_id}"
    return _out(row)


@router.get("")
async def list_(
    limit: int | None = Query(None, ge=1, le=200),
    cursor: str | None = None,
    kind: str | None = None,
    enabled: bool | None = None,
    ctx: AuthContext = Depends(require_action("tool.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """With `limit` or `cursor`: one page, `{items, page}`. With neither: a plain array (the Tools page)."""
    if limit is None and cursor is None:
        rows = await tool_service.list_tools(conn, ctx.project_id, MAX_UNPAGED_TOOLS, None, kind, enabled)
        return [o.model_dump(by_alias=True, mode="json") for o in await _outs(conn, ctx, rows)]
    limit = limit or 50
    rows = await tool_service.list_tools(conn, ctx.project_id, limit + 1, decode_cursor(cursor), kind, enabled)
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [o.model_dump(by_alias=True, mode="json") for o in await _outs(conn, ctx, p["items"])]
    return p


@router.get("/{tool_id}", response_model=ToolOut)
async def get_one(
    tool_id: UUID,
    response: Response,
    ctx: AuthContext = Depends(require_action("tool.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    row = await tool_service.get_tool(conn, ctx.project_id, tool_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    return (await _outs(conn, ctx, [row]))[0]


async def _update(
    conn: AsyncConnection,
    ctx: AuthContext,
    request: Request,
    response: Response,
    current: dict,
    changes: dict,
    expected_version: int,
) -> ToolOut:
    tool_id = current["id"]
    _resolve_shaping(changes)
    await _resolve_credential_key(conn, ctx, changes, current)
    _need_secret_use_for_change(ctx, current, changes)
    await tool_service.update_tool(
        conn,
        request.app.state.tool_egress,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        tool_id=tool_id,
        expected_version=expected_version,
        changes=changes,
        max_timeout=request.app.state.settings.egress_total_timeout_seconds,
        request_id=_rid(request),
    )
    row = await tool_service.get_tool(conn, ctx.project_id, tool_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    return _out(row)


@router.patch("/{tool_id}", response_model=ToolOut, dependencies=[declares_actions("secret.use")])
async def patch(
    tool_id: UUID,
    body: ToolPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    expected = _expected_version(if_match)
    current = await tool_service.get_tool(conn, ctx.project_id, tool_id)
    return await _update(conn, ctx, request, response, current, body.model_dump(exclude_unset=True), expected)


@router.put("/{tool_id}", response_model=ToolOut, dependencies=[declares_actions("secret.use")])
async def replace(
    tool_id: UUID,
    body: ToolReplace,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("tool.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    """The Tools page's save. `If-Match` is checked when it is sent; without it the last save wins."""
    current = await tool_service.get_tool(conn, ctx.project_id, tool_id)
    expected = current["row_version"] if if_match is None else _expected_version(if_match)
    changes = body.model_dump(exclude_unset=True)
    if changes.pop("id", None) not in (None, tool_id):
        raise ValidationFailedError("id does not match the tool being updated")
    if changes.pop("kind", current["kind"]) != current["kind"]:
        raise ValidationFailedError("kind cannot be changed")
    return await _update(conn, ctx, request, response, current, changes, expected)


@router.delete("/{tool_id}", status_code=204)
async def delete(
    tool_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("tool.delete")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await tool_service.delete_tool(
        conn, actor=ctx.principal.user_id, project_id=ctx.project_id, tool_id=tool_id, request_id=_rid(request)
    )
    return Response(status_code=204)
