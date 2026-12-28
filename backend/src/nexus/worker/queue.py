"""Postgres job queue: claim with FOR UPDATE SKIP LOCKED, leases, heartbeats, reaper. Delivery is at-least-once; run execution
is made safe to repeat by checkpoints and the tool-invocation ledger."""

import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application.run_service import append_event


@dataclass(frozen=True)
class Job:
    id: UUID
    kind: str
    run_id: UUID | None
    attempts: int
    max_attempts: int
    payload: dict[str, Any] = field(default_factory=dict)  # execution context recorded at enqueue time


# One job per run at a time: a queued job waits while another job of the same run holds a live lease. Work on runs comes
# before writing summaries, so a summary never delays a run.
_CLAIM = text("""
    with next_job as (
        select b.id from background_jobs b where b.queue = :q and b.status = 'queued' and b.available_at <= now()
            and not exists (select 1 from background_jobs o where o.run_id = b.run_id and o.status = 'running'
                            and o.lease_expires_at >= now())
        order by (b.kind = 'run.summarize'), b.available_at, b.created_at limit 1 for update skip locked)
    update background_jobs j set status = 'running', attempts = j.attempts + 1, lease_owner = :o,
        lease_expires_at = now() + make_interval(secs => :l)
    from next_job where j.id = next_job.id
    returning j.id, j.kind, j.run_id, j.attempts, j.max_attempts, j.payload""")


async def claim(engine: AsyncEngine, queue: str, owner: str, lease_seconds: float) -> Job | None:
    async with engine.begin() as c:
        row = (await c.execute(_CLAIM, {"q": queue, "o": owner, "l": lease_seconds})).first()
    return Job(*row) if row else None


async def heartbeat(engine: AsyncEngine, job_id: UUID, owner: str, lease_seconds: float) -> bool:
    """False = the lease is gone (reaped and possibly re-claimed): the caller must stop without finalising anything."""
    async with engine.begin() as c:
        res = await c.execute(
            text(
                "update background_jobs set lease_expires_at = now() + make_interval(secs => :l) "
                "where id = :i and lease_owner = :o and status = 'running' returning 1"
            ),
            {"i": job_id, "o": owner, "l": lease_seconds},
        )
        return res.first() is not None


async def finish(engine: AsyncEngine, job_id: UUID, owner: str, *, ok: bool, error: str | None = None) -> None:
    async with engine.begin() as c:
        await c.execute(
            text(
                "update background_jobs set status = :s, last_error = :e, lease_owner = null, lease_expires_at = null "
                "where id = :i and lease_owner = :o and status = 'running'"
            ),
            {"i": job_id, "o": owner, "s": "succeeded" if ok else "failed", "e": error},
        )


async def release(engine: AsyncEngine, job_id: UUID, owner: str) -> None:
    """Graceful shutdown: hand the job back without charging an attempt."""
    async with engine.begin() as c:
        await c.execute(
            text(
                "update background_jobs set status = 'queued', attempts = greatest(attempts - 1, 0), lease_owner = null, "
                "lease_expires_at = null where id = :i and lease_owner = :o and status = 'running'"
            ),
            {"i": job_id, "o": owner},
        )


async def defer(conn: AsyncConnection, job_id: UUID, owner: str, delay_seconds: float, error: str) -> None:
    """This worker cannot do the job but another may: back on the queue after a delay. The attempt stays charged."""
    await conn.execute(
        text(
            "update background_jobs set status = 'queued', lease_owner = null, lease_expires_at = null, last_error = :e, "
            "available_at = now() + make_interval(secs => :d) where id = :i and lease_owner = :o and status = 'running'"
        ),
        {"i": job_id, "o": owner, "d": delay_seconds, "e": error},
    )


async def reap(engine: AsyncEngine, queue: str) -> tuple[int, int]:
    """Expired leases: re-queue while attempts remain, else mark dead and fail the run (`worker.lost`).
    Returns (requeued, dead)."""
    requeued = dead = 0
    async with engine.begin() as c:
        rows = (
            await c.execute(
                text(
                    "select id, run_id, attempts, max_attempts from background_jobs where queue = :q and "
                    "status = 'running' and lease_expires_at < now() for update skip locked"
                ),
                {"q": queue},
            )
        ).all()
        for job_id, run_id, attempts, max_attempts in rows:
            if attempts < max_attempts:
                await c.execute(
                    text(
                        "update background_jobs set status = 'queued', lease_owner = null, lease_expires_at = null, "
                        "last_error = 'lease expired' where id = :i"
                    ),
                    {"i": job_id},
                )
                requeued += 1
                continue
            await c.execute(
                text(
                    "update background_jobs set status = 'dead', lease_owner = null, lease_expires_at = null, "
                    "last_error = 'lease expired; attempts exhausted' where id = :i"
                ),
                {"i": job_id},
            )
            dead += 1
            if run_id is not None:
                r = (
                    await c.execute(
                        text(
                            "update runs set status = 'failed', failure_code = 'worker.lost', finished_at = now(), "
                            "lease_owner = null, row_version = row_version + 1 where id = :r and status in "
                            "('queued', 'running', 'cancelling') and not exists (select 1 from background_jobs o where "
                            "o.run_id = :r and o.status in ('queued', 'running')) returning project_id"
                        ),
                        {"r": run_id},
                    )
                ).first()
                if r is not None:
                    await append_event(c, run_id, r[0], "run.failed", {"code": "worker.lost"})
                    await c.execute(
                        text(
                            "insert into outbox_events (aggregate_type, aggregate_id, event_type, payload) values "
                            "('run', :i, 'run.failed', cast(:p as jsonb))"
                        ),
                        {"i": str(run_id), "p": json.dumps({"code": "worker.lost"})},
                    )
    return requeued, dead
