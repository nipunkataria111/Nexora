"""Run submission, reads, cancel and resume requests. The API only ENQUEUES: execution belongs to the worker.

Submission is one transaction: authorise (router) -> validate -> run(queued) + event seq 1 + background job + outbox + audit.
The run stores an immutable snapshot (resolved agent configs, instructions, budget, request fingerprint); the worker never
re-resolves live configuration.
"""

import hashlib
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import (
    audit_service,
    config_service,
    mcp_store,
    project_guard,
    skill_service,
    workflow_access,
    workflow_service,
)
from nexus.core.config import get_settings
from nexus.core.errors import ConflictError, NotFoundError, PermissionRequiredError, StarterOnlyError, ValidationFailedError
from nexus.domain import context_settings
from nexus.domain.config_resolution import ConfigResolutionError, Issue
from nexus.domain.hitl import validate_policy
from nexus.domain.runs import (
    ACTIVE_STATUSES,
    RESUMABLE_STATUSES,
    TERMINAL_STATUSES,
    request_fingerprint,
    run_budget,
    validate_inputs,
)
from nexus.domain.workflows import agent_ids_of

RUN_COLS = (
    "id, project_id, workflow_id, workflow_version_id, initiated_by, status, current_step_key, instruction, "
    "inputs, budget, failure_code, last_event_seq, cancel_requested_at, attempt, created_at, started_at, finished_at, "
    "config_snapshot"
)


async def append_event(
    conn: AsyncConnection,
    run_id: UUID,
    project_id: UUID,
    type_: str,
    data: dict[str, Any] | None = None,
    *,
    step_key: str | None = None,
    agent_id: UUID | None = None,
) -> int:
    """Gapless per-run sequence: the UPDATE row-locks the run, so concurrent writers serialise."""
    seq = (
        await conn.execute(
            text("update runs set last_event_seq = last_event_seq + 1 where id = :r returning last_event_seq"), {"r": run_id}
        )
    ).scalar_one()
    await conn.execute(
        text(
            "insert into run_events (run_id, seq, project_id, type, step_key, agent_id, data) "
            "values (:r, :s, :p, :t, :k, :a, cast(:d as jsonb))"
        ),
        {
            "r": run_id,
            "s": seq,
            "p": project_id,
            "t": type_,
            "k": step_key,
            "a": agent_id,
            "d": json.dumps(data or {}, default=str),
        },
    )
    return seq


async def _lock_project(conn: AsyncConnection, project_id: UUID) -> None:
    await conn.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"runs:{project_id}"})


async def _check_concurrency(conn: AsyncConnection, project_id: UUID) -> None:
    ceilings = await config_service.load_ceilings(conn)
    project = await config_service.load_project_layer(conn, project_id)
    limit = project.max_concurrent_runs
    if ceilings.max_concurrent_runs is None:
        raise ConfigResolutionError(
            [Issue("max_concurrent_runs", "config.ceiling_missing", "system limit not configured (fail closed)")]
        )
    if limit is None:
        limit = ceilings.max_concurrent_runs
    elif limit > ceilings.max_concurrent_runs:
        raise ConfigResolutionError(
            [Issue("max_concurrent_runs", "config.exceeds_system_ceiling", "project value above system limit")]
        )
    active = (
        await conn.execute(
            text("select count(*) from runs where project_id = :p and status = any(:s)"),
            {"p": project_id, "s": list(ACTIVE_STATUSES)},
        )
    ).scalar_one()
    if active >= limit:
        raise ConflictError(f"the project already has {active} active runs (run.concurrency_limit)")


async def enqueue(conn: AsyncConnection, run_id: UUID, kind: str, queue: str, max_attempts: int) -> None:
    """The job carries the run's execution context, copied from the run row itself. A run never has two QUEUED jobs of one purpose
    (executing it, or writing its summary: a waiting summary never stops a run from being resumed). Callers hold the run row
    lock (or have just inserted the run), which makes the check race free."""
    await conn.execute(
        text(
            """insert into background_jobs (queue, kind, payload, run_id, max_attempts)
            select cast(:q as text), cast(:k as text), jsonb_build_object('runId', r.id, 'projectId', r.project_id,
                'workflowId', r.workflow_id, 'userId', r.initiated_by), r.id, cast(:m as integer)
            from runs r where r.id = :r and not exists (
                select 1 from background_jobs j where j.run_id = r.id and j.queue = :q and j.status = 'queued'
                and (j.kind = 'run.summarize') = (cast(:k as text) = 'run.summarize'))"""
        ),
        {"q": queue, "k": kind, "r": run_id, "m": max_attempts},
    )


async def _agent_snapshot(conn: AsyncConnection, project_id: UUID, definition: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for aid in agent_ids_of(definition):
        resolved = await config_service.resolve_agent_config(conn, project_id, UUID(aid))
        a = (
            await conn.execute(
                text("select name, instructions, generation_options, status from agents where id = :a"), {"a": UUID(aid)}
            )
        ).first()
        if a is None or a[3] != "active":
            raise ValidationFailedError(f"agent {aid} is not active")
        out[aid] = {
            "name": a[0],
            "instructions": a[1],
            "generationOptions": a[2] or {},
            "config": resolved.to_snapshot(),
            "preloadedSkills": await skill_service.preload_snapshot(conn, UUID(aid)),
        }
    return out


def _context_snapshot(project_id: UUID, workflow_id: UUID, definition: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    try:
        overrides = context_settings.parse_overrides(settings.context_overrides)
    except ValueError as e:
        raise ValidationFailedError(str(e)) from None
    return context_settings.snapshot(
        context_settings.ContextSettings.from_settings(settings),
        overrides,
        project_id=str(project_id),
        workflow_id=str(workflow_id),
        definition=definition,
    )


async def submit(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    workflow_id: UUID,
    instruction: str,
    inputs: dict[str, Any],
    requested_budget: dict[str, Any] | None,
    idempotency_key: str | None,
    queue: str,
    approval_policy: dict[str, Any] | None = None,
    max_attempts: int,
    request_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Returns (run row, created). created=False means an identical earlier submission with the same Idempotency-Key."""
    if idempotency_key is not None and not 1 <= len(idempotency_key) <= 200:
        raise ValidationFailedError("Idempotency-Key must be 1-200 characters")
    await _lock_project(conn, project_id)
    if (
        await conn.execute(text("select 1 from projects where id = :p and deleted_at is null"), {"p": project_id})
    ).first() is None:
        raise NotFoundError("not found")  # deleted between authorisation and now (project delete takes the same lock)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)  # inactive / archived: no new runs (N-27)
    policy = validate_policy(approval_policy)
    extras = {"__approval": policy["mode"]}
    fp = request_fingerprint(str(workflow_id), instruction, inputs, {**(requested_budget or {}), **extras})
    if idempotency_key:
        prior = (
            (
                await conn.execute(
                    text(f"select {RUN_COLS} from runs where project_id = :p and idempotency_key = :k"),  # noqa: S608
                    {"p": project_id, "k": idempotency_key},
                )
            )
            .mappings()
            .first()
        )
        if prior is not None:
            if prior["config_snapshot"].get("requestSha256") != fp:
                raise ConflictError("Idempotency-Key was already used with a different request (idempotency.mismatch)")
            return dict(prior), False
    wf = await workflow_service.get_workflow(conn, project_id, workflow_id)
    if wf["status"] != "active" or wf["published_version_id"] is None:
        raise ConflictError("workflow is not active (workflow.not_active)")
    version_id = wf["published_version_id"]
    ver = (
        await conn.execute(
            text("select version, definition, definition_sha256 from workflow_versions where id = :v"), {"v": version_id}
        )
    ).first()
    definition = ver[1]
    validate_inputs(definition.get("inputDefinitions") or {}, inputs, instruction)
    budget = run_budget(definition.get("budget"), requested_budget, await config_service.load_ceilings(conn))
    await _check_concurrency(conn, project_id)
    snapshot = {
        "workflow": {"id": str(workflow_id), "version": ver[0], "definitionSha256": ver[2]},
        "budget": {k: str(v) for k, v in budget.items()},
        "agents": await _agent_snapshot(conn, project_id, definition),
        "requestSha256": fp,
        # fixed for the whole run, so a pause, retry or later environment change cannot alter what agents are given
        "context": _context_snapshot(project_id, workflow_id, definition),
    }
    snap_json = json.dumps(snapshot, sort_keys=True, default=str)
    try:
        run_id = (
            await conn.execute(
                text("""
            insert into runs (project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, status,
                              instruction, inputs, budget, config_snapshot, config_snapshot_sha256, idempotency_key,
                              approval_policy)
            values (:p, :w, :v, :u, 'user', 'queued', :i, cast(:in as jsonb), cast(:b as jsonb), cast(:s as jsonb), :h, :k,
                    cast(:ap as jsonb))
            returning id"""),
                {
                    "p": project_id,
                    "w": workflow_id,
                    "v": version_id,
                    "u": actor,
                    "i": instruction,
                    "in": json.dumps(inputs),
                    "b": json.dumps({k: str(v) for k, v in budget.items()}),
                    "s": snap_json,
                    "h": hashlib.sha256(snap_json.encode()).hexdigest(),
                    "k": idempotency_key,
                    "ap": json.dumps(policy),
                },
            )
        ).scalar_one()
    except IntegrityError:  # lost an idempotency race that the advisory lock should already prevent
        await conn.rollback()
        raise ConflictError("duplicate submission (idempotency.conflict)") from None
    await append_event(conn, run_id, project_id, "run.created", {"workflowVersion": ver[0]})
    await enqueue(conn, run_id, "run.execute", queue, max_attempts)
    await conn.execute(
        text(
            "insert into outbox_events (aggregate_type, aggregate_id, event_type, payload) "
            "values ('run', :i, 'run.created', cast(:p as jsonb))"
        ),
        {"i": str(run_id), "p": json.dumps({"projectId": str(project_id), "workflowId": str(workflow_id)})},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="run.create",
        target_type="run",
        target_id=str(run_id),
        project_id=project_id,
        request_id=request_id,
        details={"workflow_id": str(workflow_id), "version": ver[0]},
    )
    await conn.commit()
    return await get_run(conn, project_id, run_id), True


async def get_run(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> dict[str, Any]:
    r = (
        (
            await conn.execute(
                text(f"select {RUN_COLS} from runs where id = :i and project_id = :p"),  # noqa: S608
                {"i": run_id, "p": project_id},
            )
        )
        .mappings()
        .first()
    )
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def usage(conn: AsyncConnection, run_id: UUID) -> dict[str, Any]:
    r = (
        await conn.execute(
            text(
                "select tokens, cost, turns, tool_calls, usage_incomplete from budget_usage "
                "where run_id = :r and scope_key = 'run'"
            ),
            {"r": run_id},
        )
    ).first()
    if r is None:
        return {"tokens": 0, "cost": "0", "turns": 0, "toolCalls": 0, "usageIncomplete": False}
    return {"tokens": r[0], "cost": str(r[1]), "turns": r[2], "toolCalls": r[3], "usageIncomplete": r[4]}


async def list_runs(
    conn: AsyncConnection,
    project_id: UUID,
    limit: int,
    after,
    status: str | None,
    workflow_id: UUID | None,
    created_after: datetime | None,
    viewer: UUID | None,
) -> list[dict[str, Any]]:
    stmt = text(f"""select {RUN_COLS} from runs where project_id = :p
        and exists (select 1 from workflows w where w.id = runs.workflow_id and {workflow_access.visible_sql("w")})
        and (cast(:s as text) is null or status = :s) and (cast(:w as uuid) is null or workflow_id = :w)
        and (cast(:ca as timestamptz) is null or created_at >= :ca)
        and (cast(:ts as timestamptz) is null or (created_at, id) < (cast(:ts as timestamptz), cast(:id as uuid)))
        order by created_at desc, id desc limit :n""")  # noqa: S608
    rows = (
        (
            await conn.execute(
                stmt,
                {
                    "p": project_id,
                    "s": status,
                    "w": workflow_id,
                    "ca": created_after,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit,
                    "viewer": viewer,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def list_events(
    conn: AsyncConnection, project_id: UUID, run_id: UUID, after_seq: int, limit: int, types: list[str] | None
) -> list[dict[str, Any]]:
    await get_run(conn, project_id, run_id)  # 404 for unknown / other-project runs
    rows = (
        (
            await conn.execute(
                text("""select seq, type, occurred_at, step_key, agent_id, data from run_events
        where run_id = :r and project_id = :p and seq > :a and (cast(:t as text[]) is null or type = any(:t))
        order by seq limit :n"""),
                {"r": run_id, "p": project_id, "a": after_seq, "t": types, "n": limit},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def cancel(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, run_id: UUID, can_cancel_any: bool, request_id: str | None = None
) -> str:
    r = (
        await conn.execute(
            text("select status, initiated_by from runs where id = :i and project_id = :p for update"),
            {"i": run_id, "p": project_id},
        )
    ).first()
    if r is None:
        raise NotFoundError("not found")
    status, owner = r
    if owner != actor and not can_cancel_any:
        raise PermissionRequiredError("permission 'run:cancel_any' is required to cancel another user's run")
    if status in TERMINAL_STATUSES:
        raise ConflictError(f"run is already {status} (run.terminal)")
    if status == "cancelling":
        await conn.commit()
        return "cancelling"
    if status == "running":  # the worker holding the lease finalises it
        await conn.execute(
            text(
                "update runs set status = 'cancelling', cancel_requested_at = now(), row_version = row_version + 1 where id = :i"
            ),
            {"i": run_id},
        )
        await append_event(conn, run_id, project_id, "run.cancel_requested")
        await conn.execute(text("select pg_notify('run_cancel', :i)"), {"i": str(run_id)})
        new = "cancelling"
    else:  # not executing: finalise here
        await conn.execute(
            text(
                "update runs set status = 'cancelled', finished_at = now(), cancel_requested_at = now(), "
                "row_version = row_version + 1 where id = :i"
            ),
            {"i": run_id},
        )
        await conn.execute(
            text(
                "update background_jobs set status = 'failed', last_error = 'run.cancelled' "
                "where run_id = :i and status in ('queued', 'running')"
            ),
            {"i": run_id},
        )
        await conn.execute(
            text("update human_requests set status = 'cancelled' where run_id = :i and status = 'pending'"), {"i": run_id}
        )
        await append_event(conn, run_id, project_id, "run.cancelled")
        new = "cancelled"
    await audit_service.record(
        conn,
        actor=actor,
        action="run.cancel",
        target_type="run",
        target_id=str(run_id),
        project_id=project_id,
        request_id=request_id,
        details={"from": status, "to": new},
    )
    await conn.commit()
    return new


async def request_resume(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    run_id: UUID,
    acknowledge_side_effects: bool,
    can_resume_any: bool,
    queue: str,
    max_attempts: int,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    await _lock_project(conn, project_id)
    r = (
        await conn.execute(
            text("select status, initiated_by from runs where id = :i and project_id = :p for update"),
            {"i": run_id, "p": project_id},
        )
    ).first()
    if r is None:
        raise NotFoundError("not found")
    if r[1] != actor and not can_resume_any:
        raise PermissionRequiredError("permission 'run:cancel_any' is required to resume another user's run")
    if r[1] != actor and await mcp_store.run_uses_personal_account(conn, project_id, run_id):
        # resuming makes calls with the starter's account, and may accept the risk of repeating one: no permission covers that
        raise StarterOnlyError(
            "only the person who started this run can resume it: the run acts with their own connected accounts"
        )
    if r[0] not in RESUMABLE_STATUSES:
        raise ConflictError(f"only failed or interrupted runs can be resumed (run is {r[0]}) (run.not_resumable)")
    if (await conn.execute(text("select count(*) from run_checkpoints where run_id = :i"), {"i": run_id})).scalar_one() == 0:
        raise ConflictError("the run has no checkpoint to resume from (run.no_checkpoint)")
    risky = (
        await conn.execute(
            text("""select count(*) from tool_invocations ti join tools t on t.id = ti.tool_id
        where ti.run_id = :i and ti.status in ('indeterminate', 'started') and not t.is_idempotent"""),
            {"i": run_id},
        )
    ).scalar_one()
    if risky and not acknowledge_side_effects:
        raise ConflictError(
            "a non-idempotent tool call has an unknown outcome (run.side_effect_indeterminate); "
            "resume with acknowledgeSideEffects=true to accept the risk"
        )
    await _check_concurrency(conn, project_id)
    await conn.execute(
        text(
            "update runs set status = 'queued', failure_code = null, failure_detail = null, finished_at = null, "
            "cancel_requested_at = null, row_version = row_version + 1 where id = :i"
        ),
        {"i": run_id},
    )
    await append_event(conn, run_id, project_id, "run.resume_requested", {"acknowledgedSideEffects": bool(risky)})
    await enqueue(conn, run_id, "run.resume", queue, max_attempts)
    await audit_service.record(
        conn,
        actor=actor,
        action="run.resume",
        target_type="run",
        target_id=str(run_id),
        project_id=project_id,
        request_id=request_id,
        details={"acknowledged_side_effects": bool(risky and acknowledge_side_effects)},
    )
    await conn.commit()
