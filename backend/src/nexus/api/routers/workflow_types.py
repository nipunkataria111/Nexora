"""The workflow types this backend implements (registry: nexus.domain.workflow_types). The screens build their choices and
forms from this list: nothing about a type is kept in the frontend."""

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.application import workflow_type_service

router = APIRouter(prefix="/projects/{project_id}/workflow-types", tags=["workflows"])


@router.get("")
async def list_types(
    request: Request, _: AuthContext = Depends(require_action("workflow.read")), conn: AsyncConnection = Depends(get_conn)
) -> list[dict[str, Any]]:
    return await workflow_type_service.list_types(conn, getattr(request.app.state, "workflow_builders", frozenset()))
