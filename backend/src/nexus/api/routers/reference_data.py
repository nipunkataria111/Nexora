"""Domains and tenants. Any signed-in, approved caller can list them (the project forms need them); adding or deleting one
needs the system permission `reference_data:manage`."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authenticated_only, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import reference_data_service
from nexus.application.reference_data_service import MAX_NAME, ReferenceKind

router = APIRouter(tags=["reference data"])


class ReferenceOut(ApiModel):
    id: UUID
    name: str


class ReferenceIn(ApiModel):
    name: str = Field(max_length=MAX_NAME)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@router.get("/domains", response_model=list[ReferenceOut])
async def list_domains(_: Principal = Depends(authenticated_only), conn: AsyncConnection = Depends(get_conn)):
    return await reference_data_service.list_all(conn, ReferenceKind.DOMAIN)


@router.post("/domains", status_code=201, response_model=ReferenceOut)
async def create_domain(
    body: ReferenceIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("reference_data.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await reference_data_service.create(
        conn, actor=ctx.principal.user_id, kind=ReferenceKind.DOMAIN, name=body.name, request_id=_rid(request)
    )


@router.delete("/domains/{domain_id}", status_code=204)
async def delete_domain(
    domain_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("reference_data.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await reference_data_service.delete(
        conn, actor=ctx.principal.user_id, kind=ReferenceKind.DOMAIN, item_id=domain_id, request_id=_rid(request)
    )
    return Response(status_code=204)


@router.get("/tenants", response_model=list[ReferenceOut])
async def list_tenants(_: Principal = Depends(authenticated_only), conn: AsyncConnection = Depends(get_conn)):
    return await reference_data_service.list_all(conn, ReferenceKind.TENANT)


@router.post("/tenants", status_code=201, response_model=ReferenceOut)
async def create_tenant(
    body: ReferenceIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("reference_data.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    return await reference_data_service.create(
        conn, actor=ctx.principal.user_id, kind=ReferenceKind.TENANT, name=body.name, request_id=_rid(request)
    )


@router.delete("/tenants/{tenant_id}", status_code=204)
async def delete_tenant(
    tenant_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("reference_data.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await reference_data_service.delete(
        conn, actor=ctx.principal.user_id, kind=ReferenceKind.TENANT, item_id=tenant_id, request_id=_rid(request)
    )
    return Response(status_code=204)
