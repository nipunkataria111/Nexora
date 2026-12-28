"""LLM token usage: record one row per provider request, and aggregate for the usage APIs.

Every total (agent, model, workflow, run, project) is a SUM over `llm_call_usage` rows, so each provider request is counted
exactly once. Every query is filtered by project_id first (project isolation); callers pass the project from the authorised
route, never from the request body.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, column, distinct, func, select, table, text
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.core.errors import NotFoundError, ValidationFailedError
from nexus.domain.usage import CallCost, CallUsage, UsageTotals


@dataclass(frozen=True)
class CallRecord:
    run_id: UUID
    project_id: UUID
    workflow_id: UUID
    agent_id: UUID
    step_key: str | None
    run_attempt: int
    provider: str | None
    model: str
    status: str
    streamed: bool
    usage: CallUsage
    cost: CallCost | None
    error_code: str | None
    duration_ms: int
    started_at: datetime
    finished_at: datetime


_INSERT = text("""
    insert into llm_call_usage (run_id, project_id, workflow_id, agent_id, step_key, run_attempt, provider, model, status,
        streamed, input_tokens, output_tokens, total_tokens, cached_input_tokens, cache_write_tokens, reasoning_tokens,
        input_cost, output_cost, total_cost, cached_input_priced, error_code, duration_ms, started_at, finished_at)
    values (:run, :project, :workflow, :agent, :step, :attempt, :provider, :model, :status, :streamed,
        :inp, :out, :total, :cached, :cwrite, :reasoning, :icost, :ocost, :tcost, :cpriced, :err, :ms, :started, :finished)
    returning id""")


async def record_call(conn: AsyncConnection, r: CallRecord) -> UUID:
    u, c = r.usage, r.cost
    reported = u.reported  # the table stores input/output/total as a pair or not at all
    return (
        await conn.execute(
            _INSERT,
            {
                "run": r.run_id,
                "project": r.project_id,
                "workflow": r.workflow_id,
                "agent": r.agent_id,
                "step": r.step_key,
                "attempt": r.run_attempt,
                "provider": r.provider,
                "model": r.model,
                "status": r.status,
                "streamed": r.streamed,
                "inp": u.input_tokens if reported else None,
                "out": u.output_tokens if reported else None,
                "total": u.total_tokens,
                "cached": u.cached_input_tokens,
                "cwrite": u.cache_write_tokens,
                "reasoning": u.reasoning_tokens,
                "icost": c.input if c else None,
                "ocost": c.output if c else None,
                "tcost": c.total if c else None,
                "cpriced": bool(c and c.cached_input_priced),
                "err": r.error_code,
                "ms": max(0, r.duration_ms),
                "started": r.started_at,
                "finished": r.finished_at,
            },
        )
    ).scalar_one()


async def step_tokens(conn: AsyncConnection, run_id: UUID, step_key: str) -> dict[str, int] | None:
    """Tokens of every model call made for one step of a run, retries after a resume included (graphs are acyclic, so a
    step runs once per run). None when no call reported usage: "not reported" is never shown as zero."""
    r = (
        await conn.execute(
            text(
                "select sum(input_tokens), sum(output_tokens), sum(total_tokens) from llm_call_usage "
                "where run_id = :r and step_key = :k"
            ),
            {"r": run_id, "k": step_key},
        )
    ).one()
    if r[2] is None:
        return None
    return {"inputTokens": int(r[0]), "outputTokens": int(r[1]), "totalTokens": int(r[2])}


async def context_totals(conn: AsyncConnection, run_id: UUID) -> dict[str, Any]:
    """Whole-run consumption (all attempts) next to what context management did. `provider_reported` sums only calls whose
    provider reported usage (`calls_without_usage` says how many did not); `estimated` is characters / 4. Never added up."""
    u = (
        await conn.execute(
            text(
                "select count(*), count(*) filter (where input_tokens is null), sum(input_tokens), sum(output_tokens), "
                "sum(cached_input_tokens), count(distinct run_attempt) from llm_call_usage where run_id = :r"
            ),
            {"r": run_id},
        )
    ).one()
    e = await conn.execute(
        text("select type, data from run_events where run_id = :r and type in ('step.started', 'tool.started')"), {"r": run_id}
    )
    tool_calls, strategies, fallbacks = 0, {}, {}
    original = delivered = retrieved = 0
    for kind, data in e:
        if kind == "tool.started":
            tool_calls += 1
            continue
        for d in (data.get("context") or {}).get("dependencies", []):
            strategies[d["strategy"]] = strategies.get(d["strategy"], 0) + 1
            if d["fallback_reason"]:
                fallbacks[d["fallback_reason"]] = fallbacks.get(d["fallback_reason"], 0) + 1
            original += d["original_tokens"]
            delivered += d["final_tokens"]
            retrieved += d["retrieved_tokens"]
    return {
        "provider_reported": {
            "input_tokens": None if u[2] is None else int(u[2]),
            "output_tokens": None if u[3] is None else int(u[3]),
            "cached_input_tokens": None if u[4] is None else int(u[4]),
        },
        "model_calls": u[0],
        "calls_without_usage": u[1],
        "tool_calls": tool_calls,
        "attempts": u[5],
        "strategies": strategies,
        "fallbacks": fallbacks,
        "estimated": {"original_tokens": original, "delivered_tokens": delivered, "backend_retrieved_tokens": retrieved},
    }


# -- aggregation ------------------------------------------------------------------------------------------------------------
# Built with SQLAlchemy Core (no SQL string assembly): every value is a bound parameter, and one aggregate list is shared by
# every grouping so all endpoints compute totals identically.
_COLS = (
    "id", "run_id", "project_id", "workflow_id", "agent_id", "step_key", "run_attempt", "provider", "model", "status",
    "streamed", "input_tokens", "output_tokens", "total_tokens", "cached_input_tokens", "cache_write_tokens",
    "reasoning_tokens", "input_cost", "output_cost", "total_cost", "cached_input_priced", "error_code", "duration_ms",
    "started_at", "finished_at",
)  # fmt: skip
U = table("llm_call_usage", *(column(c) for c in _COLS))
AGENTS = table("agents", column("id"), column("project_id"), column("name"))
WORKFLOWS = table("workflows", column("id"), column("project_id"), column("name"))
RUNS = table(
    "runs", column("id"), column("project_id"), column("workflow_id"), column("status"), column("failure_code"),
    column("started_at"), column("finished_at"),
)  # fmt: skip


def _agg() -> list[Any]:
    c = U.c
    reported = c.input_tokens.isnot(None)
    zero = lambda e: func.coalesce(e, 0)  # noqa: E731
    return [
        func.count().label("llm_calls"),
        func.count().filter(c.status != "succeeded").label("failed_calls"),
        func.count().filter(c.input_tokens.is_(None)).label("calls_without_usage"),
        func.count().filter(c.total_cost.isnot(None)).label("calls_with_cost"),
        zero(func.sum(c.input_tokens)).label("input_tokens"),
        zero(func.sum(c.output_tokens)).label("output_tokens"),
        zero(func.sum(c.cached_input_tokens).filter(reported)).label("cached_input_tokens"),
        zero(func.sum(c.reasoning_tokens).filter(reported)).label("reasoning_tokens"),
        zero(func.sum(c.input_cost)).label("input_cost"),
        zero(func.sum(c.output_cost)).label("output_cost"),
        zero(func.sum(c.total_cost)).label("total_cost"),
    ]


def _where(project_id: UUID, *, run_id: UUID | None = None, agent_id: UUID | None = None,
           frm: datetime | None = None, to: datetime | None = None) -> Any:  # fmt: skip
    conds = [U.c.project_id == project_id]  # ALWAYS first: project isolation
    if run_id is not None:
        conds.append(U.c.run_id == run_id)
    if agent_id is not None:
        conds.append(U.c.agent_id == agent_id)
    if frm is not None:
        conds.append(U.c.started_at >= frm)
    if to is not None:
        conds.append(U.c.started_at < to)
    return and_(*conds)


def _totals(row: Any) -> UsageTotals:
    m = row._mapping
    return UsageTotals(
        input_tokens=int(m["input_tokens"]),
        output_tokens=int(m["output_tokens"]),
        cached_input_tokens=int(m["cached_input_tokens"]),
        reasoning_tokens=int(m["reasoning_tokens"]),
        llm_calls=int(m["llm_calls"]),
        failed_calls=int(m["failed_calls"]),
        calls_without_usage=int(m["calls_without_usage"]),
        calls_with_cost=int(m["calls_with_cost"]),
        input_cost=Decimal(m["input_cost"]),
        output_cost=Decimal(m["output_cost"]),
        total_cost=Decimal(m["total_cost"]),
    )


def _block(t: UsageTotals) -> dict[str, Any]:
    return {"usage": t.as_dict(), "cost": t.cost_dict()}


def _check_window(frm: datetime | None, to: datetime | None) -> None:
    if frm is not None and to is not None and frm >= to:
        raise ValidationFailedError("'from' must be earlier than 'to'")


async def _total(conn: AsyncConnection, where: Any) -> UsageTotals:
    return _totals((await conn.execute(select(*_agg()).select_from(U).where(where))).one())


async def _models(conn: AsyncConnection, where: Any) -> list[dict[str, Any]]:
    q = (
        select(U.c.provider, U.c.model, *_agg())
        .where(where)
        .group_by(U.c.provider, U.c.model)
        .order_by(U.c.provider.nulls_last(), U.c.model)
    )
    return [{"provider": r.provider, "model": r.model, **_block(_totals(r))} for r in (await conn.execute(q)).all()]


async def _agents(conn: AsyncConnection, where: Any) -> list[dict[str, Any]]:
    j = U.outerjoin(AGENTS, and_(AGENTS.c.id == U.c.agent_id, AGENTS.c.project_id == U.c.project_id))
    models = func.array_agg(aggregate_order_by(distinct(U.c.model), U.c.model)).label("models")
    q = (
        select(U.c.agent_id, AGENTS.c.name.label("agent_name"), models, *_agg())
        .select_from(j)
        .where(where)
        .group_by(U.c.agent_id, AGENTS.c.name)
        .order_by(AGENTS.c.name.nulls_last(), U.c.agent_id)
    )
    return [
        {"agentId": str(r.agent_id), "agentName": r.agent_name, "models": list(r.models), **_block(_totals(r))}
        for r in (await conn.execute(q)).all()
    ]


async def run_usage(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> dict[str, Any]:
    j = RUNS.outerjoin(WORKFLOWS, and_(WORKFLOWS.c.id == RUNS.c.workflow_id, WORKFLOWS.c.project_id == RUNS.c.project_id))
    run = (
        await conn.execute(
            select(RUNS, WORKFLOWS.c.name.label("workflow_name"))
            .select_from(j)
            .where(RUNS.c.id == run_id, RUNS.c.project_id == project_id)
        )
    ).first()
    if run is None:
        raise NotFoundError("run not found")
    where = _where(project_id, run_id=run_id)
    agents = await _agents(conn, where)
    duration = (run.finished_at - run.started_at).total_seconds() if run.started_at and run.finished_at else None
    return {
        "runId": str(run.id),
        "projectId": str(project_id),
        "workflowId": str(run.workflow_id),
        "workflowName": run.workflow_name,
        "status": run.status,
        "failureCode": run.failure_code,
        "startedAt": run.started_at.isoformat() if run.started_at else None,
        "finishedAt": run.finished_at.isoformat() if run.finished_at else None,
        "durationSeconds": duration,
        **_block(await _total(conn, where)),
        "agentsExecuted": len(agents),
        "agents": agents,
        "models": await _models(conn, where),
    }


async def run_calls(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> list[dict[str, Any]]:
    """Individual provider requests of one run, oldest first (for drill-down)."""
    rows = (
        await conn.execute(
            text("""select u.id, u.agent_id, u.step_key, u.run_attempt, u.provider, u.model, u.status, u.streamed, u.input_tokens,
                           u.output_tokens, u.total_tokens, u.cached_input_tokens, u.cache_write_tokens, u.reasoning_tokens,
                           u.input_cost, u.output_cost, u.total_cost, u.cached_input_priced, u.error_code, u.duration_ms,
                           u.started_at
                    from llm_call_usage u where u.project_id = :p and u.run_id = :r order by u.started_at, u.id"""),
            {"p": project_id, "r": run_id},
        )
    ).all()
    money = lambda v: None if v is None else str(v)  # noqa: E731
    return [
        {
            "callId": str(r.id),
            "agentId": str(r.agent_id),
            "stepKey": r.step_key,
            "runAttempt": r.run_attempt,
            "provider": r.provider,
            "model": r.model,
            "status": r.status,
            "streamed": r.streamed,
            "usageReported": r.input_tokens is not None,
            "inputTokens": r.input_tokens,
            "outputTokens": r.output_tokens,
            "totalTokens": r.total_tokens,
            "cachedInputTokens": r.cached_input_tokens,
            "cacheWriteTokens": r.cache_write_tokens,
            "reasoningTokens": r.reasoning_tokens,
            "cost": {
                "input": money(r.input_cost),
                "output": money(r.output_cost),
                "total": money(r.total_cost),
                "cachedInputPriced": r.cached_input_priced,
            },
            "errorCode": r.error_code,
            "durationMs": r.duration_ms,
            "startedAt": r.started_at.isoformat(),
        }
        for r in rows
    ]


async def agent_usage(
    conn: AsyncConnection, project_id: UUID, agent_id: UUID, frm: datetime | None, to: datetime | None, limit: int
) -> dict[str, Any]:
    _check_window(frm, to)
    name = (await conn.execute(select(AGENTS.c.name).where(AGENTS.c.id == agent_id, AGENTS.c.project_id == project_id))).scalar()
    if name is None:
        raise NotFoundError("agent not found")
    where = _where(project_id, agent_id=agent_id, frm=frm, to=to)
    first_call = func.min(U.c.started_at).label("first_call_at")
    q = (
        select(U.c.run_id, RUNS.c.workflow_id, RUNS.c.status, first_call, *_agg())
        .select_from(U.join(RUNS, and_(RUNS.c.id == U.c.run_id, RUNS.c.project_id == U.c.project_id)))
        .where(where)
        .group_by(U.c.run_id, RUNS.c.workflow_id, RUNS.c.status)
        .order_by(first_call.desc())
        .limit(limit)
    )
    runs = (await conn.execute(q)).all()
    return {
        "agentId": str(agent_id),
        "agentName": name,
        "projectId": str(project_id),
        "from": frm.isoformat() if frm else None,
        "to": to.isoformat() if to else None,
        **_block(await _total(conn, where)),
        "models": await _models(conn, where),
        "runs": [
            {
                "runId": str(r.run_id),
                "workflowId": str(r.workflow_id),
                "status": r.status,
                "firstCallAt": r.first_call_at.isoformat(),
                **_block(_totals(r)),
            }
            for r in runs
        ],
    }


async def project_usage(conn: AsyncConnection, project_id: UUID, frm: datetime | None, to: datetime | None) -> dict[str, Any]:
    _check_window(frm, to)
    where = _where(project_id, frm=frm, to=to)
    j = U.outerjoin(WORKFLOWS, and_(WORKFLOWS.c.id == U.c.workflow_id, WORKFLOWS.c.project_id == U.c.project_id))
    runs_col = func.count(distinct(U.c.run_id)).label("runs")
    wf = (
        await conn.execute(
            select(U.c.workflow_id, WORKFLOWS.c.name.label("workflow_name"), runs_col, *_agg())
            .select_from(j)
            .where(where)
            .group_by(U.c.workflow_id, WORKFLOWS.c.name)
            .order_by(WORKFLOWS.c.name.nulls_last(), U.c.workflow_id)
        )
    ).all()
    runs = (await conn.execute(select(func.count(distinct(U.c.run_id))).where(where))).scalar_one()
    return {
        "projectId": str(project_id),
        "from": frm.isoformat() if frm else None,
        "to": to.isoformat() if to else None,
        "runs": int(runs),
        **_block(await _total(conn, where)),
        "workflows": [
            {"workflowId": str(r.workflow_id), "workflowName": r.workflow_name, "runs": int(r.runs), **_block(_totals(r))}
            for r in wf
        ],
        "agents": await _agents(conn, where),
        "models": await _models(conn, where),
    }
