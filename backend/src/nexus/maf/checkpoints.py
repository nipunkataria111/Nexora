"""PostgreSQL-backed MAF CheckpointStorage with HMAC integrity.

Security notes (verified against agent-framework-core 1.26.0):
* MAF encodes some values as pickle+base64. A writable checkpoint table is therefore a code-execution surface, so the
  HMAC is verified (constant time) BEFORE any JSON parsing or unpickling. Keys: see checkpoint_keys.py.
* decode_checkpoint_value(allowed_types=None) means "no restriction"; we ALWAYS pass an explicit frozenset.
* Every read and write is scoped to the owning run AND its project, workflow and user.
* Checkpoint payloads are never returned by any API.
"""

import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from agent_framework import WorkflowCheckpoint
from agent_framework._workflows._checkpoint_encoding import decode_checkpoint_value, encode_checkpoint_value
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.core.errors import DomainError
from nexus.maf.checkpoint_keys import (
    LEGACY,
    CheckpointContext,
    CheckpointIntegrityError,
    CheckpointKeyring,
    CheckpointKeyUnavailableError,
)

__all__ = [
    "CheckpointAccessError",
    "CheckpointContext",
    "CheckpointIntegrityError",
    "CheckpointKeyUnavailableError",
    "CheckpointTooLargeError",
    "PostgresCheckpointStorage",
    "resign_checkpoints",
]

log = structlog.get_logger()

# The run row must still belong to the same project, workflow and user.
_OWNED = "r.id = :run and r.project_id = :project and r.workflow_id = :workflow and r.initiated_by = :user"
_RESIGN = text(
    "update run_checkpoints set payload_hmac = :new where run_id = :run and checkpoint_id = :id and payload_hmac = :old"
)


class CheckpointAccessError(DomainError):
    """The run does not belong to this context, or the writing worker no longer holds the job."""

    code = "checkpoint.access_denied"
    status_hint = 500


class CheckpointTooLargeError(DomainError):
    code = "checkpoint.too_large"
    status_hint = 500


def _ts(cp: WorkflowCheckpoint) -> datetime:
    return datetime.fromisoformat(cp.timestamp)


class PostgresCheckpointStorage:
    """One instance per run: every query is scoped by the run and its owner."""

    def __init__(
        self,
        engine: AsyncEngine,
        context: CheckpointContext,
        keys: CheckpointKeyring,
        *,
        max_bytes: int,
        allowed_types: Iterable[str] = (),
        worker_id: str | None = None,
        job_id: UUID | None = None,
    ) -> None:
        """With `job_id`, writes are fenced: only the worker that currently holds that job may save."""
        self._engine, self._ctx, self._keys, self._max = engine, context, keys, max_bytes
        self._worker, self._job = worker_id, job_id
        self._allowed = frozenset(allowed_types)  # never None (None disables the restriction)

    def _scope(self) -> dict[str, UUID]:
        c = self._ctx
        return {"run": c.run_id, "project": c.project_id, "workflow": c.workflow_id, "user": c.user_id}

    def _log_fields(self) -> dict[str, str | None]:
        fields: dict[str, str | None] = {f"{k}_id": str(v) for k, v in self._scope().items()}
        return {**fields, "worker_id": self._worker}

    async def save(self, checkpoint: WorkflowCheckpoint) -> str:
        encoded = encode_checkpoint_value(checkpoint.to_dict())
        decode_checkpoint_value(encoded, allowed_types=self._allowed)  # refuse what we could not restore
        payload = json.dumps(encoded, separators=(",", ":"), sort_keys=True).encode()
        if len(payload) > self._max:
            raise CheckpointTooLargeError(f"checkpoint {len(payload)} bytes exceeds configured limit")
        mac = self._keys.sign(self._ctx, checkpoint.checkpoint_id, checkpoint.workflow_name, payload)
        fence = (
            " and exists (select 1 from background_jobs j where j.id = :job and j.run_id = r.id "
            "and j.lease_owner = :owner and j.status = 'running')"
            if self._job
            else ""
        )
        async with self._engine.begin() as c:
            res = await c.execute(
                text(f"""
                insert into run_checkpoints (checkpoint_id, run_id, workflow_name, graph_signature_hash,
                    previous_checkpoint_id, iteration_count, has_pending_requests, payload, payload_hmac, size_bytes)
                select cast(:id as text), r.id, cast(:wf as text), cast(:sig as text), cast(:prev as text),
                    cast(:it as integer), cast(:pend as boolean), cast(:p as bytea), cast(:m as bytea), cast(:sz as integer)
                from runs r where {_OWNED}{fence}
                on conflict (checkpoint_id) do update set payload = excluded.payload,
                    payload_hmac = excluded.payload_hmac, size_bytes = excluded.size_bytes
                where run_checkpoints.run_id = excluded.run_id
                returning 1"""),  # noqa: S608 - fixed fragments only; every value is a bound parameter
                {
                    **self._scope(),
                    **({"job": self._job, "owner": self._worker} if self._job else {}),
                    "id": checkpoint.checkpoint_id,
                    "wf": checkpoint.workflow_name,
                    "sig": checkpoint.graph_signature_hash,
                    "prev": checkpoint.previous_checkpoint_id,
                    "it": checkpoint.iteration_count,
                    "pend": bool(checkpoint.pending_request_info_events),
                    "p": payload,
                    "m": mac,
                    "sz": len(payload),
                },
            )
            if res.first() is None:
                log.error("checkpoint_write_refused", checkpoint_id=checkpoint.checkpoint_id, **self._log_fields())
                raise CheckpointAccessError("this worker may not write checkpoints for the run")
        log.info(
            "checkpoint_signed",
            checkpoint_id=checkpoint.checkpoint_id,
            key_id=self._keys.active_key_id,
            iteration=checkpoint.iteration_count,
            size_bytes=len(payload),
            **self._log_fields(),
        )
        return checkpoint.checkpoint_id

    async def _verified(self, rows: Sequence[Any]) -> list[WorkflowCheckpoint]:
        """Verify EVERY row before decoding ANY. A checkpoint verified with the older key is re-signed with the shared key,
        so every other worker can verify it from then on."""
        used: list[str] = []
        for checkpoint_id, workflow_name, payload, mac in rows:
            try:
                used.append(self._keys.verify(self._ctx, checkpoint_id, workflow_name, bytes(payload), bytes(mac)))
            except (CheckpointIntegrityError, CheckpointKeyUnavailableError) as e:
                log.error(
                    "checkpoint_verification_failed",
                    code=e.code,
                    reason=str(e),
                    checkpoint_id=checkpoint_id,
                    **self._keys.describe(),
                    **self._log_fields(),
                )
                raise
        out: list[WorkflowCheckpoint] = []
        for (checkpoint_id, workflow_name, payload, mac), key_id in zip(rows, used, strict=True):
            data: dict[str, Any] = decode_checkpoint_value(json.loads(bytes(payload)), allowed_types=self._allowed)
            out.append(WorkflowCheckpoint.from_dict(data))
            if key_id == LEGACY:
                new = self._keys.sign(self._ctx, checkpoint_id, workflow_name, bytes(payload))
                async with self._engine.begin() as c:
                    await c.execute(_RESIGN, {"new": new, "old": bytes(mac), "run": self._ctx.run_id, "id": checkpoint_id})
        if used:
            log.info("checkpoint_verified", count=len(used), key_ids=sorted(set(used)), **self._log_fields())
        return out

    async def _rows(self, *, checkpoint_id: str | None = None, workflow_name: str | None = None):
        """Fixed parameterised statements only (no user input in SQL text)."""
        base = (
            "select cp.checkpoint_id, cp.workflow_name, cp.payload, cp.payload_hmac from run_checkpoints cp "  # noqa: S608 - fixed fragments, bound values
            f"join runs r on r.id = cp.run_id where {_OWNED} and "
        )
        column = "cp.checkpoint_id" if checkpoint_id is not None else "cp.workflow_name"
        value = checkpoint_id if checkpoint_id is not None else workflow_name
        async with self._engine.connect() as c:
            return (await c.execute(text(base + column + " = :v"), {**self._scope(), "v": value})).all()

    async def load(self, checkpoint_id: str) -> WorkflowCheckpoint:
        from agent_framework._workflows._checkpoint import WorkflowCheckpointException

        rows = await self._rows(checkpoint_id=checkpoint_id)
        if not rows:
            raise WorkflowCheckpointException(f"No checkpoint found with ID {checkpoint_id}")
        return (await self._verified(rows[:1]))[0]

    async def list_checkpoints(self, *, workflow_name: str) -> list[WorkflowCheckpoint]:
        return await self._verified(await self._rows(workflow_name=workflow_name))

    async def list_checkpoint_ids(self, *, workflow_name: str) -> list[str]:
        return [r[0] for r in await self._rows(workflow_name=workflow_name)]

    async def get_latest(self, *, workflow_name: str) -> WorkflowCheckpoint | None:
        cps = await self.list_checkpoints(workflow_name=workflow_name)
        if not cps:
            return None
        newest = max(_ts(c) for c in cps)
        tied = [c for c in cps if _ts(c) == newest]
        superseded = {c.previous_checkpoint_id for c in tied}
        leaves = [c for c in tied if c.checkpoint_id not in superseded] or tied
        return max(leaves, key=lambda c: c.checkpoint_id)

    async def delete(self, checkpoint_id: str) -> bool:
        async with self._engine.begin() as c:
            res = await c.execute(
                text(
                    "delete from run_checkpoints cp using runs r where r.id = cp.run_id and cp.checkpoint_id = :id and " + _OWNED  # noqa: S608 - fixed fragments, bound values
                ),
                {**self._scope(), "id": checkpoint_id},
            )
        return res.rowcount > 0

    async def prune(self, *, keep_latest: int) -> int:
        """Keep the newest N checkpoints plus every one holding pending requests."""
        async with self._engine.begin() as c:
            res = await c.execute(
                text(f"""
                delete from run_checkpoints where run_id = :run and not has_pending_requests and checkpoint_id not in (
                    select checkpoint_id from run_checkpoints where run_id = :run
                    order by created_at desc limit :n)
                    and exists (select 1 from runs r where {_OWNED})"""),  # noqa: S608 - fixed fragment, bound values
                {**self._scope(), "n": keep_latest},
            )
        return res.rowcount


async def resign_checkpoints(engine: AsyncEngine, keys: CheckpointKeyring, *, batch: int = 100) -> dict[str, int]:
    """Re-sign every checkpoint this node can VERIFY under the active key. One it cannot verify is left untouched. Run after
    adding a new key (before removing the old one). Returns counts only."""
    counts = {"resigned": 0, "current": 0, "unverifiable": 0}
    after = ""
    stmt = text(
        "select cp.checkpoint_id, cp.workflow_name, cp.payload, cp.payload_hmac, r.id, r.project_id, r.workflow_id, "
        "r.initiated_by from run_checkpoints cp join runs r on r.id = cp.run_id where cp.checkpoint_id > :after "
        "order by cp.checkpoint_id limit :n"
    )
    while True:
        async with engine.begin() as c:
            rows = (await c.execute(stmt, {"after": after, "n": batch})).all()
            for checkpoint_id, name, payload, mac, *owner in rows:
                ctx = CheckpointContext(*owner)
                try:
                    key_id = keys.verify(ctx, checkpoint_id, name, bytes(payload), bytes(mac))
                except (CheckpointIntegrityError, CheckpointKeyUnavailableError):
                    counts["unverifiable"] += 1
                    continue
                if key_id == keys.active_key_id:
                    counts["current"] += 1
                    continue
                new = keys.sign(ctx, checkpoint_id, name, bytes(payload))
                await c.execute(_RESIGN, {"new": new, "old": bytes(mac), "run": ctx.run_id, "id": checkpoint_id})
                counts["resigned"] += 1
        if not rows:
            return counts
        after = rows[-1][0]
