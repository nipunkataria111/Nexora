import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, declares_actions, get_conn, require_action, throttle
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.application import human_request_service, run_service, run_summary_service, workflow_access
from nexus.core.config import get_settings
from nexus.core.errors import PermissionRequiredError, TooManyRequestsError
from nexus.domain.hitl import MAX_ANSWER_CHARS, MAX_OPTIONS, answer_rules
from nexus.domain.runs import TERMINAL_STATUSES

router = APIRouter(prefix="/projects/{project_id}/runs", tags=["runs"])


class RunIn(ApiModel):
    workflow_id: UUID
    instruction: str = Field(max_length=20_000)
    inputs: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] | None = None
    approval_policy: dict[str, Any] | None = None


class DecisionIn(ApiModel):
    decision: str
    reason: str | None = Field(default=None, max_length=1000)
    # With "approve": also approve the run's other waiting tool calls and every later one (never destructive tools).
    approve_all_for_run: bool = False


class InputIn(ApiModel):
    """The picked options, the person's own text, or both; which of these a question takes is checked against it."""

    selected_options: list[str] = Field(default_factory=list, max_length=MAX_OPTIONS)
    response: str | None = Field(default=None, max_length=MAX_ANSWER_CHARS)


class ResumeIn(ApiModel):
    acknowledge_side_effects: bool = False


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


async def _out(conn: AsyncConnection, r: dict[str, Any], *, with_output: bool = False) -> dict[str, Any]:
    snap = r["config_snapshot"] or {}
    out = {
        "id": str(r["id"]),
        "workflowId": str(r["workflow_id"]),
        "workflowVersion": (snap.get("workflow") or {}).get("version"),
        "status": r["status"],
        "currentStep": r["current_step_key"],
        "instruction": r["instruction"],
        "inputs": r["inputs"],
        "budget": r["budget"],
        "failureCode": r["failure_code"],
        "initiatedBy": str(r["initiated_by"]),
        "usage": await run_service.usage(conn, r["id"]),
        "cancelRequestedAt": _iso(r["cancel_requested_at"]),
        "createdAt": _iso(r["created_at"]),
        "startedAt": _iso(r["started_at"]),
        "finishedAt": _iso(r["finished_at"]),
    }
    if with_output and r["status"] == "completed":
        row = (
            await conn.execute(
                text("select data from run_events where run_id = :r and type = 'run.completed' order by seq desc limit 1"),
                {"r": r["id"]},
            )
        ).first()
        out["output"] = (row[0] or {}).get("output") if row else None
    return out


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


@router.post("", status_code=202, dependencies=[declares_actions("run.approve")])
async def submit(
    body: RunIn,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("run.start")),
    conn: AsyncConnection = Depends(get_conn),
):
    throttle(request, ctx.principal.user_id, "submit")
    if body.approval_policy and body.approval_policy.get("mode") == "approve_all" and not ctx.can("run.approve"):
        raise PermissionRequiredError("permission 'run:approve' is required to start a run that auto-approves tool calls")
    # before the service: a replayed idempotency key must not return a run of a workflow that is no longer this caller's
    await workflow_access.require_workflow(conn, ctx.project_id, body.workflow_id, ctx.workflow_viewer)
    s = request.app.state.settings
    row, created = await run_service.submit(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        workflow_id=body.workflow_id,
        instruction=body.instruction,
        inputs=body.inputs,
        requested_budget=body.budget,
        idempotency_key=idempotency_key,
        approval_policy=body.approval_policy,
        queue=s.worker_queue,
        max_attempts=s.worker_job_max_attempts,
        request_id=_rid(request),
    )
    response.headers["Location"] = f"/api/v1/projects/{ctx.project_id}/runs/{row['id']}"
    if not created:
        response.status_code = 200
        response.headers["Idempotency-Replayed"] = "true"
    return await _out(conn, row)


@router.get("")
async def list_(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    status: str | None = None,
    workflow_id: UUID | None = Query(None, alias="workflowId"),
    created_after: datetime | None = Query(None, alias="createdAfter"),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await run_service.list_runs(
        conn, ctx.project_id, limit + 1, decode_cursor(cursor), status, workflow_id, created_after, ctx.workflow_viewer
    )
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [await _out(conn, r) for r in p["items"]]
    return p


@router.get("/{run_id}")
async def get_one(
    run_id: UUID, ctx: AuthContext = Depends(require_action("run.read")), conn: AsyncConnection = Depends(get_conn)
):
    return await _out(conn, await run_service.get_run(conn, ctx.project_id, run_id), with_output=True)


@router.get("/{run_id}/summary")
async def get_summary(
    run_id: UUID, ctx: AuthContext = Depends(require_action("run.read")), conn: AsyncConnection = Depends(get_conn)
):
    """The written summary of a finished run: `pending` while it is being written, `succeeded` with its text, `failed` when it
    could not be written (the run itself is unaffected), `none` for a run that has no summary (it ended before they existed)."""
    await run_service.get_run(conn, ctx.project_id, run_id)  # 404 for a run of another project
    found = await run_summary_service.read(conn, ctx.project_id, run_id, stale_seconds=get_settings().run_summary_stale_seconds)
    return found or {"status": "none", "summary": None}


@router.post("/{run_id}/cancel", status_code=202)
async def cancel(
    run_id: UUID,
    request: Request,
    ctx: AuthContext = Depends(require_action("run.cancel")),
    conn: AsyncConnection = Depends(get_conn),
):
    status = await run_service.cancel(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        run_id=run_id,
        can_cancel_any=ctx.can("run.cancel", owned=False),
        request_id=_rid(request),
    )
    return {"status": status}


@router.post("/{run_id}/resume", status_code=202)
async def resume(
    run_id: UUID,
    request: Request,
    body: ResumeIn | None = None,
    ctx: AuthContext = Depends(require_action("run.resume")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state.settings
    await run_service.request_resume(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        run_id=run_id,
        acknowledge_side_effects=bool(body and body.acknowledge_side_effects),
        can_resume_any=ctx.can("run.resume", owned=False),  # someone else's run needs the foreign-resource permission
        queue=s.worker_queue,
        max_attempts=s.worker_job_max_attempts,
        request_id=_rid(request),
    )
    return {"status": "queued"}


@router.get("/{run_id}/events")
async def events(
    run_id: UUID,
    after_seq: int = Query(0, ge=0, alias="afterSeq"),
    limit: int = Query(100, ge=1, le=500),
    types: str | None = Query(None, max_length=500),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    wanted = [t for t in (types or "").split(",") if t] or None
    rows = await run_service.list_events(conn, ctx.project_id, run_id, after_seq, limit, wanted)
    return {
        "items": [
            {
                "seq": r["seq"],
                "type": r["type"],
                "occurredAt": r["occurred_at"].isoformat(),
                "stepKey": r["step_key"],
                "agentId": str(r["agent_id"]) if r["agent_id"] else None,
                "data": r["data"],
            }
            for r in rows
        ],
        "nextAfterSeq": rows[-1]["seq"] if rows else after_seq,
    }


def _sse(seq: int, r: dict[str, Any]) -> str:
    body = {
        "seq": seq,
        "type": r["type"],
        "occurredAt": r["occurred_at"].isoformat(),
        "stepKey": r["step_key"],
        "agentId": str(r["agent_id"]) if r["agent_id"] else None,
        "data": r["data"],
    }
    return f"id: {seq}\nevent: {r['type']}\ndata: {json.dumps(body, default=str)}\n\n"


@router.get("/{run_id}/events/stream")
async def stream_events(
    run_id: UUID,
    request: Request,
    after_seq: int = Query(0, ge=0, alias="afterSeq"),
    last_event_id: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """Server-sent events of one run. Authorised ONCE at connect (404 for non-members); the stream is bounded in time and in
    number per process, so a revoked permission takes effect at the next reconnect. Resume with Last-Event-ID (or afterSeq)."""
    s = request.app.state.settings
    await run_service.get_run(conn, ctx.project_id, run_id)
    await conn.close()  # never hold a pooled connection for the life of the stream
    cursor = after_seq
    if last_event_id and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))
    state = request.app.state
    if getattr(state, "sse_open", 0) >= s.sse_max_streams:
        raise TooManyRequestsError("too many open event streams; retry shortly")
    project_id, engine = ctx.project_id, state.engine

    async def gen() -> AsyncIterator[str]:
        nonlocal cursor
        deadline = time.monotonic() + s.sse_max_seconds
        state.sse_open = getattr(state, "sse_open", 0) + 1
        try:
            yield "retry: 3000\n\n"
            while True:
                async with engine.connect() as c:
                    # status FIRST: if it is terminal, every event was committed before it, so the read below is complete
                    status = (await run_service.get_run(c, project_id, run_id))["status"]
                    rows = await run_service.list_events(c, project_id, run_id, cursor, 200, None)
                for r in rows:
                    cursor = r["seq"]
                    yield _sse(cursor, r)
                if status in TERMINAL_STATUSES and not rows:
                    yield "event: end\ndata: {}\n\n"
                    return
                if rows:
                    continue  # drain before sleeping
                if time.monotonic() >= deadline or await request.is_disconnected():
                    return
                yield ": keep-alive\n\n"
                await asyncio.sleep(s.sse_poll_seconds)
        finally:
            state.sse_open -= 1

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


def _question_fields(r: dict[str, Any]) -> dict[str, Any]:
    """How a question may be answered, and the answer once given. All null for a tool approval."""
    fields = dict.fromkeys(("context", "allowMultiple", "maxSelections", "allowText", "selectedOptions", "response"))
    if r["kind"] != "input":
        return fields
    rules = answer_rules(r["tool_name"], r["options"], r["arguments"])
    answer = (r["decision"] or {}) if r["status"] == "provided" else {}
    return {
        **fields,
        "context": (r["arguments"] or {}).get("context"),
        "allowMultiple": rules.allow_multiple,
        "maxSelections": rules.max_selections,
        "allowText": rules.allow_text,
        "selectedOptions": answer.get("selectedOptions"),
        "response": answer.get("response"),
    }


@router.get("/{run_id}/human-requests")
async def human_requests(
    run_id: UUID,
    status: str | None = Query(None, max_length=20),
    ctx: AuthContext = Depends(require_action("run.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await human_request_service.list_requests(conn, ctx.project_id, run_id, status, ctx.principal.user_id)
    return {
        "items": [
            {
                "id": str(r["id"]),
                "kind": r["kind"],
                "status": r["status"],
                "tool": r["tool_name"],
                "stepKey": r["step_key"],
                "agentId": str(r["agent_id"]) if r["agent_id"] else None,
                "arguments": r["arguments"],
                "question": r["question"],
                "options": r["options"],
                **_question_fields(r),
                "expiresAt": _iso(r["expires_at"]),
                "requestedAt": _iso(r["requested_at"]),
                "decidedAt": _iso(r["decided_at"]),
                "decidedBy": str(r["decided_by"]) if r["decided_by"] else None,
                "decidedVia": r["decided_via"],
                "decision": (r["decision"] or {}).get("decision"),
                "starterOnly": r["starter_only"],  # the caller may reject it, but only the run's starter may approve or answer
            }
            for r in rows
        ]
    }


@router.post("/{run_id}/approvals/{request_id}", status_code=200)
async def decide(
    run_id: UUID,
    request_id: UUID,
    body: DecisionIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("run.approve")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state.settings
    return await human_request_service.decide(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        run_id=run_id,
        request_id=request_id,
        decision=body.decision,
        reason=body.reason,
        approve_all_for_run=body.approve_all_for_run,
        queue=s.worker_queue,
        max_attempts=s.worker_job_max_attempts,
        request_id_header=_rid(request),
    )


@router.post("/{run_id}/inputs/{request_id}", status_code=200)
async def provide_input(
    run_id: UUID,
    request_id: UUID,
    body: InputIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("run.provide_input")),
    conn: AsyncConnection = Depends(get_conn),
):
    s = request.app.state.settings
    return await human_request_service.provide_input(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        run_id=run_id,
        request_id=request_id,
        selected_options=body.selected_options,
        response=body.response,
        queue=s.worker_queue,
        max_attempts=s.worker_job_max_attempts,
        request_id_header=_rid(request),
    )
