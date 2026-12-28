"""Worker loop: reap expired leases, claim a job, execute it, acknowledge. Run as many processes as needed."""

import asyncio
import contextlib

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application.human_request_service import expire_due
from nexus.core.config import Settings
from nexus.worker import queue as q
from nexus.worker.executor import JobDeferredError, LeaseLostError, RunExecutor

log = structlog.get_logger()
RUN_KINDS = frozenset({"run.execute", "run.resume"})
SUMMARY_KIND = "run.summarize"  # writes the summary of a run that has ended; it never changes the run


class WorkerService:
    def __init__(self, engine: AsyncEngine, settings: Settings, executor: RunExecutor) -> None:
        self._e, self._s, self._x = engine, settings, executor

    async def run_once(self, *, housekeeping: bool = True) -> bool:
        """Process at most one job. Returns True if a job was claimed."""
        if housekeeping:
            await q.reap(self._e, self._s.worker_queue)
            await expire_due(self._e, queue=self._s.worker_queue, max_attempts=self._s.worker_job_max_attempts)  # N-22
        job = await q.claim(self._e, self._s.worker_queue, self._x.owner, self._s.worker_lease_seconds)
        if job is None:
            return False
        log.info(
            "job_claimed",
            worker_id=self._x.owner,
            job_id=str(job.id),
            run_id=str(job.run_id),
            kind=job.kind,
            attempt=job.attempts,
            max_attempts=job.max_attempts,
        )
        if job.kind == SUMMARY_KIND and job.run_id is not None:
            if await self._summarize(job):
                await q.finish(self._e, job.id, self._x.owner, ok=True)
            return True
        if job.kind not in RUN_KINDS or job.run_id is None:
            await q.finish(self._e, job.id, self._x.owner, ok=False, error="unknown job kind")
            return True
        try:
            await self._x.execute(job)
        except LeaseLostError:
            log.warning("lease_lost", worker_id=self._x.owner, job_id=str(job.id))
            return True
        except JobDeferredError:
            return True  # already back on the queue
        except asyncio.CancelledError:
            await asyncio.shield(q.release(self._e, job.id, self._x.owner))  # graceful shutdown: hand the job back
            raise
        await q.finish(self._e, job.id, self._x.owner, ok=True)
        return True

    async def _summarize(self, job: q.Job) -> bool:
        """Runs the summary job under a lease heartbeat. False: the lease was lost (another worker owns the job now)."""
        task = asyncio.create_task(self._x.summarize(job))
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self._s.worker_heartbeat_seconds)
                if done:
                    break
                if not await q.heartbeat(self._e, job.id, self._x.owner, self._s.worker_lease_seconds):
                    task.cancel()
                    log.warning("lease_lost", worker_id=self._x.owner, job_id=str(job.id))
                    return False
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.shield(q.release(self._e, job.id, self._x.owner))  # graceful shutdown: hand the job back
            raise
        try:
            task.result()
        except Exception as e:  # noqa: BLE001 - the summary's row already holds the outcome; it is never retried here
            log.error("summary_job_failed", job_id=str(job.id), error_type=type(e).__name__)
        return True

    async def run_forever(self, stop: asyncio.Event) -> None:
        """WORKER_CONCURRENCY independent loops. Each claims atomically, so loops and processes are interchangeable."""
        # one slot does the housekeeping, so idle database load does not grow with the number of slots
        slots = [asyncio.create_task(self._loop(stop, housekeeping=n == 0)) for n in range(self._s.worker_concurrency)]
        try:
            await asyncio.gather(*slots)
        finally:  # shutdown: every slot hands its job back before the process exits
            for slot in slots:
                slot.cancel()
            await asyncio.gather(*slots, return_exceptions=True)

    async def _loop(self, stop: asyncio.Event, *, housekeeping: bool) -> None:
        while not stop.is_set():
            try:
                busy = await self.run_once(housekeeping=housekeeping)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the loop must survive transient DB/network errors
                log.error("worker_iteration_failed", error_type=type(e).__name__)
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self._s.worker_poll_seconds)
