"""The written summary of a finished run: scheduling, claiming, gathering the run's facts, storing and reading.

Every statement is scoped to one run. Nothing here changes a run's own state, its journal or its outputs: a summary is a
separate row (`run_summaries`) and a separate background job (`run.summarize`), so a failure in either never touches the run."""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import run_service
from nexus.domain.run_summary import (
    SUMMARISED_STATUSES,
    SUMMARY_FAILED,
    SUMMARY_GENERATING,
    SUMMARY_PENDING,
    SUMMARY_SUCCEEDED,
    RunFacts,
    StepFacts,
)

JOB_KIND = "run.summarize"
MAX_TURNS_SHOWN = 40  # an orchestration's latest agent turns; earlier ones are dropped, not squeezed
MAX_ROLE_CHARS = 240


async def schedule(
    conn: AsyncConnection,
    run_id: UUID,
    project_id: UUID,
    run_status: str,
    source_seq: int,
    *,
    queue: str,
    max_attempts: int,
) -> None:
    """Called in the transaction that ends the run: the summary row and its job commit with the ending, or not at all.
    A row for the same ending (or a later one) is left alone; a run resumed and ended again replaces the earlier summary."""
    if run_status not in SUMMARISED_STATUSES:
        return
    scheduled = (
        await conn.execute(
            text(
                "insert into run_summaries (run_id, project_id, status, source_seq, run_status) "
                "values (:r, :p, 'pending', :s, :t) on conflict (run_id) do update set status = 'pending', "
                "source_seq = excluded.source_seq, run_status = excluded.run_status, summary = null, error_code = null, "
                "claimed_job_id = null, attempts = 0, input_tokens = null, cached_input_tokens = null, output_tokens = null, "
                "generated_at = null, updated_at = now() where run_summaries.source_seq < excluded.source_seq returning 1"
            ),
            {"r": run_id, "p": project_id, "s": source_seq, "t": run_status},
        )
    ).first()
    if scheduled is not None:
        await run_service.enqueue(conn, run_id, JOB_KIND, queue, max_attempts)


@dataclass(frozen=True)
class Claim:
    run_id: UUID
    project_id: UUID
    source_seq: int
    run_status: str


async def claim(engine: AsyncEngine, run_id: UUID, job_id: UUID, *, stale_seconds: float) -> Claim | None:
    """None: nothing to do (already written, or being written by another worker). The job that holds the claim may take it
    again when the job is re-delivered; any other job only after the claim has gone stale."""
    async with engine.begin() as c:
        row = (
            await c.execute(
                text(
                    "update run_summaries set status = 'generating', claimed_job_id = :j, attempts = attempts + 1, "
                    "updated_at = now() where run_id = :r and (status = 'pending' or (status = 'generating' and "
                    "(claimed_job_id = :j or updated_at < now() - make_interval(secs => :stale)))) "
                    "returning project_id, source_seq, run_status"
                ),
                {"r": run_id, "j": job_id, "stale": stale_seconds},
            )
        ).first()
    return None if row is None else Claim(run_id, row[0], row[1], row[2])


async def store_success(
    engine: AsyncEngine, c: Claim, summary: str, *, provider: str | None, model: str, usage: dict[str, int | None]
) -> bool:
    """False: the run ended again meanwhile (a newer ending owns the row), so this summary is not the current one."""
    async with engine.begin() as conn:
        return (
            await conn.execute(
                text(
                    "update run_summaries set status = 'succeeded', summary = :s, error_code = null, provider = :pv, "
                    "model = :m, input_tokens = :i, cached_input_tokens = :ci, output_tokens = :o, generated_at = now(), "
                    "updated_at = now() where run_id = :r and source_seq = :q and status = 'generating' returning 1"
                ),
                {
                    "r": c.run_id,
                    "q": c.source_seq,
                    "s": summary,
                    "pv": provider,
                    "m": model,
                    "i": usage.get("input"),
                    "ci": usage.get("cached"),
                    "o": usage.get("output"),
                },
            )
        ).first() is not None


async def store_failure(engine: AsyncEngine, c: Claim, code: str) -> None:
    """Only a code is kept: what the provider or the model said is never stored."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "update run_summaries set status = 'failed', summary = null, error_code = :e, updated_at = now() "
                "where run_id = :r and source_seq = :q and status = 'generating'"
            ),
            {"r": c.run_id, "q": c.source_seq, "e": code},
        )


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


async def read(conn: AsyncConnection, project_id: UUID, run_id: UUID, *, stale_seconds: float) -> dict[str, Any] | None:
    """The summary as the API shows it, or None when the run has none (it ended before summaries existed, or it has not ended).
    `status`: `pending` (being written), `succeeded` or `failed` (unavailable). A summary that has been "being written" for too
    long is reported as failed, so a lost job never leaves a screen waiting."""
    r = (
        (
            await conn.execute(
                text(
                    "select status, summary, error_code, run_status, model, input_tokens, cached_input_tokens, output_tokens, "
                    "generated_at, extract(epoch from now() - updated_at) as age from run_summaries "
                    "where run_id = :r and project_id = :p"
                ),
                {"r": run_id, "p": project_id},
            )
        )
        .mappings()
        .first()
    )
    if r is None:
        return None
    status, code = r["status"], r["error_code"]
    if status in (SUMMARY_PENDING, SUMMARY_GENERATING) and (r["age"] or 0) > stale_seconds:
        status, code = SUMMARY_FAILED, "summary.timed_out"
    out: dict[str, Any] = {
        "status": "pending" if status in (SUMMARY_PENDING, SUMMARY_GENERATING) else status,
        "runStatus": r["run_status"],
        "summary": r["summary"] if status == SUMMARY_SUCCEEDED else None,
        "errorCode": code if status == SUMMARY_FAILED else None,
        "model": r["model"],
        "generatedAt": _iso(r["generated_at"]),
    }
    if status == SUMMARY_SUCCEEDED:
        out["usage"] = {
            "inputTokens": r["input_tokens"],
            "cachedInputTokens": r["cached_input_tokens"],
            "outputTokens": r["output_tokens"],
        }
    return out


# -- the run's facts ------------------------------------------------------------------------------------------------------


def _step_name(step: dict[str, Any]) -> str:
    return str(step.get("name") or step.get("title") or step.get("label") or step.get("key") or "step")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str, ensure_ascii=False, indent=1)


async def collect_facts(engine: AsyncEngine, c: Claim) -> RunFacts:
    """What the run did, from its own record: the journal's step outcomes, the orchestration's agent turns, the final output and
    the failure. Raw tool results are not read at all (only which tools were called, and how often)."""
    async with engine.connect() as conn:
        run = (
            (
                await conn.execute(
                    text(
                        "select r.instruction, r.status, r.failure_code, r.config_snapshot, w.name, w.description, "
                        "v.definition from runs r left join workflows w on w.id = r.workflow_id and w.project_id = r.project_id "
                        "left join workflow_versions v on v.id = r.workflow_version_id where r.id = :r and r.project_id = :p"
                    ),
                    {"r": c.run_id, "p": c.project_id},
                )
            )
            .mappings()
            .first()
        )
        if run is None:
            raise LookupError("run")
        # the latest outcome of each step (a step run again after a resume or on a loop keeps only its last pass)
        outcomes = (
            (
                await conn.execute(
                    text(
                        "select distinct on (step_key, type) step_key, type, data from run_events where run_id = :r and "
                        "step_key is not null and type in ('step.completed', 'step.failed') order by step_key, type, seq desc"
                    ),
                    {"r": c.run_id},
                )
            )
            .mappings()
            .all()
        )
        ended = (
            (
                await conn.execute(
                    text(
                        "select type, data from run_events where run_id = :r and seq = :q and "
                        "type in ('run.completed', 'run.failed', 'run.cancelled')"
                    ),
                    {"r": c.run_id, "q": c.source_seq},
                )
            )
            .mappings()
            .first()
        )
        turns = (
            (
                await conn.execute(
                    text(
                        "select * from (select seq, step_key, agent_id, data from run_events where run_id = :r and "
                        "type = 'agent.turn.completed' order by seq desc limit :n) t order by seq"
                    ),
                    {"r": c.run_id, "n": MAX_TURNS_SHOWN},
                )
            )
            .mappings()
            .all()
        )
        tools = (
            await conn.execute(
                text(
                    "select data->>'tool', count(*) from run_events where run_id = :r and type = 'tool.completed' "
                    "and data->>'tool' is not null group by 1"
                ),
                {"r": c.run_id},
            )
        ).all()

    snapshot_agents: dict[str, Any] = (run["config_snapshot"] or {}).get("agents") or {}

    def agent_of(agent_id: Any) -> tuple[str | None, str | None]:
        a = snapshot_agents.get(str(agent_id)) if agent_id else None
        return (a.get("name"), (a.get("instructions") or "")[:MAX_ROLE_CHARS]) if a else (None, None)

    done = {o["step_key"]: o["data"] or {} for o in outcomes if o["type"] == "step.completed"}
    failed = {o["step_key"]: o["data"] or {} for o in outcomes if o["type"] == "step.failed"}
    steps: list[StepFacts] = []
    for s in (run["definition"] or {}).get("steps", []):
        key = s.get("key")
        if key is None or s.get("type") == "terminal":
            continue
        agent_ids = [a for a in [s.get("agentId"), *(s.get("parallelAgentIds") or [])] if a]
        names = [n for n, _ in (agent_of(a) for a in agent_ids) if n]
        role = next((r for _, r in (agent_of(a) for a in agent_ids) if r), None)
        if key in failed and key not in done:
            status, error = "failed", _text(failed[key].get("code") or failed[key].get("detail") or "")
        elif key in done:
            status, error = "completed", None
        else:
            status, error = "did not run", None
        steps.append(
            StepFacts(
                key=key,
                name=_step_name(s),
                agent=", ".join(names) or None,
                role=role,
                status=status,
                output=_text((done.get(key) or {}).get("output")),
                error=error or None,
            )
        )
    if turns:  # an orchestration: its own turns say who did what, which its one "step" does not
        orchestration = {t["step_key"] for t in turns}
        steps = [s for s in steps if s.key not in orchestration]
        for t in turns:
            name, role = agent_of(t["agent_id"])
            steps.append(
                StepFacts(
                    key=f"turn-{t['seq']}",
                    name=f"turn by {name or (t['data'] or {}).get('agent') or 'an agent'}",
                    agent=name,
                    role=role,
                    status="completed",
                    output=_text((t["data"] or {}).get("output")),
                )
            )
    data = (ended["data"] or {}) if ended else {}
    output = data.get("output")
    if isinstance(output, dict) and output.get("truncated"):  # the journal kept only the start of a very long output
        output = output.get("preview")
    final = _text(output) if c.run_status == "completed" else ""
    return RunFacts(
        workflow_name=run["name"] or "workflow",
        workflow_description=run["description"] or "",
        request=run["instruction"] or "",
        run_status=c.run_status,
        failure_code=run["failure_code"] if c.run_status != "completed" else None,
        failure_message=data.get("message") if isinstance(data.get("message"), str) else None,
        steps=steps,
        final_output=final,
        tool_calls={name: int(n) for name, n in tools},
    )


async def chosen_agent(engine: AsyncEngine, run_id: UUID, snapshot_agents: dict[str, Any]) -> str | None:
    """The agent whose model writes the summary: the one that made the run's latest successful model call (a model that is
    known to work for this run), else the first agent of the run's snapshot."""
    async with engine.connect() as conn:
        recent = (
            await conn.execute(
                text(
                    "select agent_id from llm_call_usage where run_id = :r and status = 'succeeded' "
                    "order by started_at desc limit 20"
                ),
                {"r": run_id},
            )
        ).all()
    for (agent_id,) in recent:
        if str(agent_id) in snapshot_agents:
            return str(agent_id)
    return next(iter(snapshot_agents), None)
