"""Project API keys. The token is returned exactly once, by POST; nothing returns it again and nothing returns its hash."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import api_key_service

router = APIRouter(prefix="/projects/{project_id}/api-keys", tags=["api-keys"])


class KeyIn(ApiModel):
    name: str = Field(max_length=200)
    scopes: list[str] = Field(max_length=100)
    expires_in_days: int = Field(strict=True)


def _key(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "name": r["name"],
        "prefix": r["prefix"],
        "scopes": list(r["scopes"]),
        "status": api_key_service.status_of(r),
        "createdBy": str(r["created_by"]),
        "createdAt": r["created_at"].isoformat(),
        "expiresAt": r["expires_at"].isoformat(),
        "lastUsedAt": r["last_used_at"].isoformat() if r["last_used_at"] else None,
        "revokedAt": r["revoked_at"].isoformat() if r["revoked_at"] else None,
    }


@router.get("")
async def list_keys(ctx: AuthContext = Depends(require_action("api_key.manage")), conn: AsyncConnection = Depends(get_conn)):
    return {"items": [_key(r) for r in await api_key_service.list_keys(conn, ctx.project_id)]}  # type: ignore[arg-type]


@router.post("", status_code=201)
async def create_key(
    body: KeyIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("api_key.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state
    row = await api_key_service.create(
        conn,
        s.secrets,
        s.settings.api_key_pepper_secret_name,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        actor_permissions=ctx.permissions,
        name=body.name,
        scopes=body.scopes,
        days=body.expires_in_days,
        request_id=getattr(request.state, "request_id", None),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/api-keys/{row['id']}"
    return {**_key(row), "token": row["token"]}  # the ONLY time the secret is ever visible


@router.delete("/{key_id}", status_code=204)
async def revoke_key(
    key_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("api_key.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await api_key_service.revoke(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,  # type: ignore[arg-type]
        key_id=key_id,
        request_id=getattr(request.state, "request_id", None),
    )
    return Response(status_code=204)
