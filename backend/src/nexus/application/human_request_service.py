"""Pending human decisions on a run (tool approvals). The run is PAUSED, not running: no task or lease is held while waiting, and
the request itself lives in the last checkpoint, so a restart cannot lose it. The last decision re-queues the run exactly once.

A run that can act with its starter's own account (an integration the starter connected) keeps those steps to the starter: only
they may approve a call made with that account, or answer the run's questions, whose text steers what is done with it. Anyone
who may decide can still reject."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import audit_service, mcp_store, project_guard, run_service
from nexus.core.errors import ConflictError, NotFoundError, StarterOnlyError, ValidationFailedError
from nexus.domain.hitl import answer_rules, approve_all_policy, auto_approves, check_answer

COLS = (
    "id, run_id, maf_request_id, kind, status, agent_id, step_key, tool_name, arguments, question, options, expires_at, "
    "requested_at, decided_by, decided_at, decision, decided_via"
)
DECISIONS = {"approve": "approved", "reject": "rejected"}


async def list_requests(
    conn: AsyncConnection, project_id: UUID, run_id: UUID, status: str | None, viewer: UUID
) -> list[dict[str, Any]]:
    """`starter_only`: the viewer may not approve (or answer) this request, because it is the starter's alone."""
    run = await run_service.get_run(conn, project_id, run_id)  # 404 for unknown / other-project runs
    rows = (
        (
            await conn.execute(
                text(
                    f"select {COLS} from human_requests where run_id = :r and project_id = :p "  # noqa: S608
                    "and (cast(:s as text) is null or status = :s) "
                    # the questions of one call share their time: `position` keeps them in the order they were asked
                    "order by requested_at, case when kind = 'input' then (arguments->>'position')::int end, id"
                ),
                {"r": run_id, "p": project_id, "s": status},
            )
        )
        .mappings()
        .all()
    )
    approvals: frozenset[str] = frozenset()
    questions = False
    if run["initiated_by"] != viewer and any(r["status"] == "pending" for r in rows):
        names = [r["tool_name"] for r in rows if r["kind"] == "approval"]
        approvals = await mcp_store.personal_tool_names(conn, project_id, names)
        questions = await mcp_store.run_uses_personal_account(conn, project_id, run_id)
    return [
        dict(r)
        | {"starter_only": r["status"] == "pending" and (r["tool_name"] in approvals if r["kind"] == "approval" else questions)}
        for r in rows
    ]


async def tool_effect(conn: AsyncConnection, project_id: UUID, tool_name: str | None) -> str | None:
    """The effect of the project's live tool of that name; None when it is missing or renamed."""
    return (
        await conn.execute(
            text("select effect from tools where project_id = :p and lower(name) = lower(:n) and deleted_at is null"),
            {"p": project_id, "n": tool_name},
        )
    ).scalar()


async def _approve_rest_of_run(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    run_id: UUID,
    run: Any,
    request_id_header: str | None,
) -> list[UUID]:
    """Gives the run the `approve_all` policy, which the worker applies to every later tool call, and approves the tool calls
    already waiting that this policy covers. Questions, and calls it never covers (destructive or unknown tools, and calls with
    the starter's own account unless the starter grants it), stay pending. The caller holds the run row lock. Returns the
    requests approved here."""
    policy = approve_all_policy(run.approval_policy, actor=str(actor), by_starter=actor == run.initiated_by)
    await conn.execute(
        text("update runs set approval_policy = cast(:ap as jsonb), row_version = row_version + 1 where id = :r"),
        {"ap": json.dumps(policy), "r": run_id},
    )
    waiting = (
        await conn.execute(
            text(
                "select id, tool_name from human_requests where run_id = :r and kind = 'approval' and status = 'pending' "
                "and (expires_at is null or expires_at > now()) order by requested_at, id"
            ),
            {"r": run_id},
        )
    ).all()
    personal = await mcp_store.personal_tool_names(conn, project_id, [tool for _, tool in waiting])
    approved: list[UUID] = []
    for request_id, tool in waiting:
        if not auto_approves(policy, await tool_effect(conn, project_id, tool), starters_account=tool in personal):
            continue
        await conn.execute(
            text("""update human_requests set status = 'approved', decided_by = :u, decided_at = now(),
            decided_via = 'approve_all', decision = cast(:d as jsonb) where id = :i"""),
            {"u": actor, "i": request_id, "d": json.dumps({"decision": "approve", "reason": "run approval policy"})},
        )
        await run_service.append_event(conn, run_id, project_id, "approval.approved", {"requestId": str(request_id)})
        await audit_service.record(
            conn,
            actor=actor,
            action="run.approval_approve",
            target_type="run",
            target_id=str(run_id),
            project_id=project_id,
            request_id=request_id_header,
            details={"human_request_id": str(request_id), "tool": tool, "decided_via": "approve_all"},
        )
        approved.append(request_id)
    return approved


async def decide(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    run_id: UUID,
    request_id: UUID,
    decision: str,
    reason: str | None,
    queue: str,
    max_attempts: int,
    request_id_header: str | None = None,
    approve_all_for_run: bool = False,
) -> dict[str, Any]:
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    if decision not in DECISIONS:
        raise ValidationFailedError("decision must be 'approve' or 'reject'")
    if approve_all_for_run and decision != "approve":
        raise ValidationFailedError("approveAllForRun can only be used with the decision 'approve'")
    if reason is not None and len(reason) > 1000:
        raise ValidationFailedError("reason is limited to 1000 characters")
    run = (
        await conn.execute(
            text("select status, initiated_by, approval_policy from runs where id = :r and project_id = :p for update"),
            {"r": run_id, "p": project_id},
        )
    ).first()  # serialises concurrent deciders of one run
    if run is None:
        raise NotFoundError("not found")
    req = (
        await conn.execute(
            text(
                "select status, tool_name, (expires_at is not null and expires_at <= now()) from human_requests "
                "where id = :i and run_id = :r and project_id = :p and kind = 'approval'"
            ),
            {"i": request_id, "r": run_id, "p": project_id},
        )
    ).first()
    if req is None:
        raise NotFoundError("not found")
    if req[0] != "pending" or run[0] != "awaiting_approval":
        raise ConflictError(f"this request is no longer pending (request is {req[0]}, run is {run[0]}) (request.not_pending)")
    if req[2]:  # past its deadline: refused even if the sweeper has not marked it yet, so an expired approval can NEVER be used
        raise ConflictError("this request has expired and can no longer be decided (request.expired)")
    if decision == "approve" and actor != run.initiated_by:
        if await mcp_store.personal_tool_names(conn, project_id, [req[1]]):
            raise StarterOnlyError(
                "only the person who started this run can approve this call: it acts with their own connected account"
            )
    await conn.execute(
        text("""update human_requests set status = :s, decided_by = :u, decided_at = now(), decided_via = 'user',
        decision = cast(:d as jsonb) where id = :i"""),
        {"s": DECISIONS[decision], "u": actor, "i": request_id, "d": json.dumps({"decision": decision, "reason": reason})},
    )
    await run_service.append_event(conn, run_id, project_id, f"approval.{DECISIONS[decision]}", {"requestId": str(request_id)})
    approved_too: list[UUID] = []
    if approve_all_for_run:
        approved_too = await _approve_rest_of_run(
            conn, actor=actor, project_id=project_id, run_id=run_id, run=run, request_id_header=request_id_header
        )
    remaining = (
        await conn.execute(text("select count(*) from human_requests where run_id = :r and status = 'pending'"), {"r": run_id})
    ).scalar_one()
    resumed = remaining == 0
    if resumed:  # the LAST decision queues the resume job (run row is locked: exactly once)
        await conn.execute(text("update runs set status = 'queued', row_version = row_version + 1 where id = :r"), {"r": run_id})
        await run_service.enqueue(conn, run_id, "run.resume", queue, max_attempts)
    await audit_service.record(
        conn,
        actor=actor,
        action=f"run.approval_{decision}",
        target_type="run",
        target_id=str(run_id),
        project_id=project_id,
        request_id=request_id_header,
        details={
            "human_request_id": str(request_id),
            "tool": req[1],
            "reason": reason,
            "run_resumed": resumed,
            **({"approve_all_for_run": True} if approve_all_for_run else {}),
        },
    )
    await conn.commit()
    result: dict[str, Any] = {"status": DECISIONS[decision], "runResumed": resumed}
    if approve_all_for_run:
        result["approvedRequestIds"] = [str(i) for i in (request_id, *approved_too)]
    return result


async def provide_input(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    run_id: UUID,
    request_id: UUID,
    selected_options: list[str],
    response: str | None,
    queue: str,
    max_attempts: int,
    request_id_header: str | None = None,
) -> dict[str, Any]:
    """Answer a question (a workflow step's or an agent's). Same single-decision and last-decision-resumes rules as
    approvals. The answer is never written to events or audit (it may be sensitive); it is stored on the request and handed
    to the step or agent that asked."""
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    run = (
        await conn.execute(
            text("select status, initiated_by from runs where id = :r and project_id = :p for update"),
            {"r": run_id, "p": project_id},
        )
    ).first()
    if run is None:
        raise NotFoundError("not found")
    req = (
        await conn.execute(
            text(
                "select status, kind, options, step_key, (expires_at is not null and expires_at <= now()), tool_name, "
                "arguments from human_requests where id = :i and run_id = :r and project_id = :p"
            ),
            {"i": request_id, "r": run_id, "p": project_id},
        )
    ).first()
    if req is None or req[1] != "input":
        raise NotFoundError("not found")
    if req[0] != "pending" or run[0] != "awaiting_approval":
        raise ConflictError(f"this request is no longer pending (request is {req[0]}, run is {run[0]}) (request.not_pending)")
    if req[4]:
        raise ConflictError("this request has expired and can no longer be answered (request.expired)")
    if actor != run.initiated_by and await mcp_store.run_uses_personal_account(conn, project_id, run_id):
        raise StarterOnlyError(
            "only the person who started this run can answer its questions: the run acts with their own connected accounts"
        )
    try:
        answer = check_answer(answer_rules(req[5], req[2], req[6]), selected_options, response)
    except ValueError as e:
        raise ValidationFailedError(str(e)) from None
    await conn.execute(
        text("""update human_requests set status = 'provided', decided_by = :u, decided_at = now(), decided_via = 'user',
        decision = cast(:d as jsonb) where id = :i"""),
        {"u": actor, "i": request_id, "d": json.dumps(answer)},
    )
    await run_service.append_event(conn, run_id, project_id, "input.provided", {"requestId": str(request_id)}, step_key=req[3])
    remaining = (
        await conn.execute(text("select count(*) from human_requests where run_id = :r and status = 'pending'"), {"r": run_id})
    ).scalar_one()
    resumed = remaining == 0
    if resumed:
        await conn.execute(text("update runs set status = 'queued', row_version = row_version + 1 where id = :r"), {"r": run_id})
        await run_service.enqueue(conn, run_id, "run.resume", queue, max_attempts)
    await audit_service.record(
        conn,
        actor=actor,
        action="run.input_provided",
        target_type="run",
        target_id=str(run_id),
        project_id=project_id,
        request_id=request_id_header,
        details={"human_request_id": str(request_id), "step": req[3], "run_resumed": resumed},
    )
    await conn.commit()
    return {"status": "provided", "runResumed": resumed}


async def expire_due(engine: AsyncEngine, *, queue: str, max_attempts: int, batch: int = 50) -> int:
    """N-22. Resolve every pending approval / agent question whose deadline has passed as an AUTOMATIC REJECTION: it becomes
    `expired` (decided_via `expiry`), the tool is never executed (the model is told the call was rejected when the run resumes),
    and when it was the last open request the run is queued to resume exactly once. One transaction per run; the run row is locked
    FIRST, the same order `decide` uses, so a person's decision and the sweeper can never deadlock or both win. Returns the number
    of requests expired."""
    async with engine.connect() as c:
        runs = [
            r[0]
            for r in (
                await c.execute(
                    text(
                        "select distinct run_id from human_requests where status = 'pending' and expires_at is not null "
                        "and expires_at <= now() limit :n"
                    ),
                    {"n": batch},
                )
            ).all()
        ]
    expired = 0
    for run_id in runs:
        async with engine.begin() as c:
            run = (await c.execute(text("select project_id, status from runs where id = :r for update"), {"r": run_id})).first()
            if run is None:
                continue
            due = (
                await c.execute(
                    text(
                        "select id, kind, tool_name, step_key, agent_id from human_requests "
                        "where run_id = :r and status = 'pending' "
                        "and expires_at is not null and expires_at <= now() order by requested_at, id"
                    ),
                    {"r": run_id},
                )
            ).all()
            for rid, kind, tool, step, agent in due:
                await c.execute(
                    text(
                        """update human_requests set status = 'expired', decided_at = now(), decided_via = 'expiry',
                        decision = cast(:d as jsonb) where id = :i"""
                    ),
                    {"i": rid, "d": json.dumps({"decision": "reject", "reason": "expired"})},
                )
                await run_service.append_event(
                    c,
                    run_id,
                    run[0],
                    "approval.expired" if kind == "approval" else "input.expired",
                    {"requestId": str(rid)},
                    step_key=step,
                    agent_id=agent,
                )
                await audit_service.record(
                    c,
                    actor=None,
                    action="run.request_expired",
                    target_type="run",
                    target_id=str(run_id),
                    project_id=run[0],
                    actor_kind="system",
                    details={"human_request_id": str(rid), "kind": kind, "tool": tool},
                )
                expired += 1
            if due and run[1] == "awaiting_approval":
                still = (
                    await c.execute(
                        text("select count(*) from human_requests where run_id = :r and status = 'pending'"), {"r": run_id}
                    )
                ).scalar_one()
                if still == 0:  # the last open request: queue the resume exactly once (the run row is locked)
                    await c.execute(
                        text("update runs set status = 'queued', row_version = row_version + 1 where id = :r"), {"r": run_id}
                    )
                    await run_service.enqueue(c, run_id, "run.resume", queue, max_attempts)
    return expired
