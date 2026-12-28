"""Read-only audit trail for holders of the audit-read action (BUG-14: the permission existed but nothing could use it)."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action

router = APIRouter(tags=["audit"])

_SQL = text("""
    select id, occurred_at, actor_user_id, actor_kind, project_id, action, target_type, target_id, outcome, request_id, details
    from audit_logs
    where (cast(:before as bigint) is null or id < :before)
      and (cast(:action as text) is null or action = :action)
      and (cast(:actor as uuid) is null or actor_user_id = :actor)
      and (cast(:project as uuid) is null or project_id = :project)
      and (cast(:since as timestamptz) is null or occurred_at >= :since)
    order by id desc limit :n""")


@router.get("/admin/audit-logs")
async def list_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = Query(None, alias="beforeId", ge=1),
    action: str | None = Query(None, max_length=100),
    actor_user_id: UUID | None = Query(None, alias="actorUserId"),
    project_id: UUID | None = Query(None, alias="projectId"),
    since: datetime | None = Query(None),
    _: AuthContext = Depends(require_action("audit_log.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = (
        await conn.execute(
            _SQL,
            {
                "before": before_id,
                "action": action,
                "actor": actor_user_id,
                "project": project_id,
                "since": since,
                "n": limit + 1,
            },
        )
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [
            {
                "id": r[0],
                "occurredAt": r[1].isoformat(),
                "actorUserId": str(r[2]) if r[2] else None,
                "actorKind": r[3],
                "projectId": str(r[4]) if r[4] else None,
                "action": r[5],
                "targetType": r[6],
                "targetId": r[7],
                "outcome": r[8],
                "requestId": r[9],
                "details": r[10],
            }
            for r in rows
        ],
        "page": {"limit": limit, "nextBeforeId": rows[-1][0] if more and rows else None},
    }
