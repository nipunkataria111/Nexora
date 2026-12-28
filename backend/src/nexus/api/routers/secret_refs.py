from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import secret_service

router = APIRouter(prefix="/projects/{project_id}/secret-refs", tags=["secret-refs"])


class SecretRefIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)
    value: SecretStr  # write-only


class SecretValueIn(ApiModel):
    value: SecretStr  # write-only


class SecretRefOut(ApiModel):
    id: UUID
    name: str
    created_at: datetime


@router.post("", status_code=201, response_model=SecretRefOut)
async def create(
    body: SecretRefIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("secret.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    ref_id = await secret_service.create_ref(
        conn,
        request.app.state.cipher,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        name=body.name,
        value=body.value.get_secret_value(),
        request_id=getattr(request.state, "request_id", None),
    )
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/secret-refs/{ref_id}"
    row = next(r for r in await secret_service.list_refs(conn, ctx.project_id) if r["id"] == ref_id)
    return SecretRefOut.model_validate(row)


@router.get("", response_model=list[SecretRefOut])
async def list_(ctx: AuthContext = Depends(require_action("secret.use")), conn: AsyncConnection = Depends(get_conn)):
    return [SecretRefOut.model_validate(r) for r in await secret_service.list_refs(conn, ctx.project_id)]


@router.put("/{ref_id}", status_code=204)
async def set_value(
    ref_id: UUID,
    body: SecretValueIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("secret.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await secret_service.set_value(
        conn,
        request.app.state.cipher,
        request.app.state.secrets,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        ref_id=ref_id,
        value=body.value.get_secret_value(),
        request_id=getattr(request.state, "request_id", None),
    )
    return Response(status_code=204)


@router.delete("/{ref_id}", status_code=204)
async def delete(
    ref_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("secret.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await secret_service.delete_ref(
        conn,
        request.app.state.secrets,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        ref_id=ref_id,
        request_id=getattr(request.state, "request_id", None),
    )
    return Response(status_code=204)
