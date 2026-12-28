"""Append-only audit trail (DB trigger rejects UPDATE/DELETE). Written in the SAME transaction as the change."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

_INSERT = text("""
    insert into audit_logs (actor_user_id, actor_kind, project_id, action, target_type, target_id, outcome, request_id, details)
    values (:actor, :kind, :project, :action, :ttype, :tid, :outcome, :rid, cast(:details as jsonb))""")


async def record(
    conn: AsyncConnection,
    *,
    actor: UUID | None,
    action: str,
    target_type: str,
    target_id: str | None,
    project_id: UUID | None = None,
    outcome: str = "success",
    actor_kind: str = "user",
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    await conn.execute(
        _INSERT,
        {
            "actor": actor,
            "kind": actor_kind if actor else "system",
            "project": project_id,
            "action": action,
            "ttype": target_type,
            "tid": target_id,
            "outcome": outcome,
            "rid": request_id,
            "details": json.dumps(details or {}, default=str),
        },
    )


DENIAL_DEDUPE_SECONDS = 60
_DENIED_RECENT = text("""
    select 1 from audit_logs where action = 'authz.denied' and actor_user_id = :actor and project_id is not distinct from :project
    and details->>'permission' = :perm and occurred_at > now() - make_interval(secs => :s) limit 1""")


async def record_denied(
    engine: AsyncEngine,
    *,
    actor: UUID,
    project_id: UUID | None,
    permission: str,
    method: str,
    route: str,
    request_id: str | None,
    action: str | None = None,
) -> None:
    """A member was refused for a missing permission. Own transaction (the request's is being rolled back). Best effort: a
    failure here must never change the 403. Repeats of the same (user, project, permission) inside a minute are collapsed, so a
    client hammering a forbidden endpoint cannot flood the audit trail. Non-member 404s are NOT recorded (no project row to
    attach to, and unbounded by design)."""
    try:
        async with engine.begin() as c:
            seen = (
                await c.execute(
                    _DENIED_RECENT, {"actor": actor, "project": project_id, "perm": permission, "s": DENIAL_DEDUPE_SECONDS}
                )
            ).first()
            if seen is None:
                await record(
                    c,
                    actor=actor,
                    action="authz.denied",
                    target_type="route",
                    target_id=route,
                    project_id=project_id,
                    outcome="denied",
                    request_id=request_id,
                    details={"permission": permission, "method": method, **({"action": action} if action else {})},
                )
    except Exception:  # noqa: BLE001 - audit is best effort here; never mask the authorization decision
        import logging

        logging.getLogger("nexus.audit").exception("could not record denied attempt")
