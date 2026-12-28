"""Project lifecycle gate (decision N-27). ONE place decides what a project status forbids; every mutating service calls it.

  active    everything allowed
  inactive  READ-ONLY for the project itself, its members and runs: no metadata edits, no member/role changes, no run submission,
            no run start/resume/approval/answer. Content (agents, tools, workflows, skills, secrets) may still be prepared.
  archived  read-only historical record: everything above AND every content change is refused. Cancelling a run stays allowed.

`EXECUTE` operations are refused in inactive AND archived; `CONTENT` operations only in archived. The gate takes a row-level SHARE
lock on the project, held to the end of the caller's transaction, so a concurrent status change (which needs the row exclusively)
and a state-changing request cannot interleave: either the request commits first, or it sees the new status. Callers that already
hold the project row (`for update`) or the per-project run lock call this AFTER taking it, so lock order never inverts.
"""

from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.core.errors import ConflictError, NotFoundError

EXECUTE: Literal["execute"] = "execute"
CONTENT: Literal["content"] = "content"
Level = Literal["execute", "content"]


def verdict(status: str, level: Level) -> str | None:
    """Pure: the refusal code for a (status, level) pair, or None when the operation is allowed."""
    if status == "archived":
        return "project.archived"
    if status == "inactive" and level == EXECUTE:
        return "project.inactive"
    return None


async def assert_writable(conn: AsyncConnection, project_id: UUID, level: Level) -> None:
    status = (
        await conn.execute(text("select status from projects where id = :p and deleted_at is null for share"), {"p": project_id})
    ).scalar()
    if status is None:
        raise NotFoundError("not found")
    code = verdict(status, level)
    if code == "project.archived":
        raise ConflictError(f"the project is archived and read-only ({code})")
    if code == "project.inactive":
        raise ConflictError(f"the project is inactive; reactivate it first ({code})")
