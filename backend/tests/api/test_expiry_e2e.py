"""N-22: configurable expiry of pending tool approvals and agent questions. An expired request is an AUTOMATIC REJECTION: the tool never
runs, the model is told the call was rejected, the run resumes exactly once. Unset = never expires (no invented default)."""

import asyncio
import json  # noqa: F401
import uuid

import pytest
from sqlalchemy import text

from nexus.application.human_request_service import expire_due
from tests.api.test_ask_human_concurrent import parallel_asking, resume_jobs
from tests.api.test_ask_human_e2e import answer, asked, tool_results
from tests.api.test_hitl_e2e import decide, paused_run, requests_of
from tests.api.test_runs_api import RUNS, cfg  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import Rig, events, rig, run_row  # noqa: F401


@pytest.fixture
def xrig(engine):
    return Rig(engine, approval_expiry_seconds=3600.0, agent_question_expiry_seconds=1800.0)


async def make_overdue(engine, rid, only=None):
    async with engine.begin() as c:
        await c.execute(
            text(
                "update human_requests set expires_at = now() - interval '5 seconds' where run_id=:i and status='pending' "
                "and expires_at is not null and (cast(:q as text) is null or question = :q)"
            ),
            {"i": rid, "q": only},
        )


async def row(engine, rid, question=None):
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select status, decided_via, decision->>'reason', expires_at, decided_by from human_requests where run_id=:i "
                    "and (cast(:q as text) is null or question = :q) order by requested_at"
                ),
                {"i": rid, "q": question},
            )
        ).first()


# --------------------------------------------------------------------------------------------------------- the policy
async def test_with_nothing_configured_nothing_ever_expires(client, issuer, world, cfg, rig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]
    assert req["expiresAt"] is None
    assert (await row(engine, rid))[3] is None
    assert await expire_due(engine, queue="runs", max_attempts=3) == 0
    assert (await run_row(engine, rid))[0] == "awaiting_approval"


async def test_configured_deadlines_apply_per_kind_and_are_visible(client, issuer, world, cfg, xrig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, xrig)  # a tool approval
    rid2, *_ = await asked(client, issuer, world, cfg, xrig)  # an agent question
    async with engine.connect() as c:
        got = {
            k: v
            for k, v in (
                await c.execute(
                    text(
                        "select kind, extract(epoch from (expires_at - requested_at)) from human_requests where run_id = any(:r)"
                    ),
                    {"r": [uuid.UUID(rid), uuid.UUID(rid2)]},
                )
            ).all()
        }
    assert 3590 <= got["approval"] <= 3610 and 1790 <= got["input"] <= 1810  # 3600 s for approvals, 1800 s for questions
    assert (await requests_of(client, issuer, world, rid))[0]["expiresAt"] is not None


async def test_auto_approved_calls_and_workflow_question_steps_never_expire(client, issuer, world, cfg, xrig, engine):
    from tests.api.test_human_input_e2e import asked as step_question

    rid, *_ = await paused_run(client, issuer, world, cfg, xrig, approvalPolicy={"mode": "approve_all"}, calls=1)
    async with engine.connect() as c:
        assert (
            await c.execute(text("select expires_at from human_requests where run_id=:i"), {"i": rid})
        ).scalar_one() is None  # decided at once
    rid2, req = await step_question(client, issuer, world, xrig)  # a `human_input` workflow step
    assert (await row(engine, rid2))[3] is None
    await make_overdue(engine, rid2)
    assert await expire_due(engine, queue="runs", max_attempts=3) == 0  # nothing to expire: it has no deadline


@pytest.mark.parametrize("name", ["approval_expiry_seconds", "agent_question_expiry_seconds"])
def test_a_non_positive_period_is_a_configuration_error_and_a_positive_one_is_accepted(name):
    from pydantic import ValidationError

    from nexus.core.config import Settings
    from tests.api.conftest import settings

    base = settings().model_dump()
    assert getattr(Settings(**{**base, name: 60.0}), name) == 60.0  # POSITIVE CONTROL: the rebuild itself works
    assert getattr(Settings(**base), name) is None  # and the default is "never expires"
    for bad in (0, -1, -0.5):
        with pytest.raises(ValidationError) as e:
            Settings(**{**base, name: bad})
        assert name in str(e.value)  # rejected BECAUSE of this field


# -------------------------------------------------------------------------------------------- an expired approval never runs
async def test_an_expired_approval_is_rejected_the_tool_never_runs_and_the_run_continues(
    client, issuer, world, cfg, xrig, engine
):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, xrig)
    await make_overdue(engine, rid)
    await xrig.worker("w2").run_once()  # sweeps, then claims the queued resume job
    st, via, reason, *_ = await row(engine, rid)
    assert (st, via, reason) == ("expired", "expiry", "expired")
    assert (await run_row(engine, rid))[:2] == ("completed", None) and xrig.clients[
        aid
    ].calls == 2  # the model was told, and carried on
    assert xrig.tool_hits == []  # THE INVARIANT: the tool never executed
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one() == 0
        assert (
            await c.execute(
                text(
                    "select count(*) from audit_logs where action='run.request_expired' and target_id=:i and actor_user_id is null"
                ),
                {"i": rid},
            )
        ).scalar_one() == 1
    types = [t for t, _, _ in await events(engine, rid)]
    assert "approval.expired" in types and types.count("run.resumed") == 1 and types[-1] == "run.completed"
    assert any(
        "reject" in x.lower() or "denied" in x.lower() for x in tool_results(xrig.clients[aid])
    )  # the model saw a rejection


async def test_deciding_after_the_deadline_is_refused_even_before_the_sweeper_runs(client, issuer, world, cfg, xrig, engine):
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    await make_overdue(engine, rid)  # deadline passed; nobody has swept yet
    r = await decide(client, issuer, world, rid, req, "approve")
    assert r.status_code == 409 and "request.expired" in r.text
    assert (await row(engine, rid))[0] == "pending" and xrig.tool_hits == []  # the approval did NOT take effect
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    assert await expire_due(engine, queue="runs", max_attempts=3) == 1  # and the sweeper then resolves it
    assert (await decide(client, issuer, world, rid, req, "approve")).status_code == 409  # still refused afterwards
    await xrig.worker("w2").run_once()
    assert xrig.tool_hits == [] and (await run_row(engine, rid))[:2] == ("completed", None)


async def test_a_decision_made_in_time_is_not_overridden_by_a_later_deadline(client, issuer, world, cfg, xrig, engine):
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req, "approve")).status_code == 200  # approved in time
    async with engine.begin() as c:  # ...and the deadline passes before the worker resumes
        await c.execute(text("update human_requests set expires_at = now() - interval '1 minute' where run_id=:i"), {"i": rid})
    assert await expire_due(engine, queue="runs", max_attempts=3) == 0  # only PENDING requests expire
    await xrig.worker("w2").run_once()
    assert len(xrig.tool_hits) == 1 and (await row(engine, rid))[0] == "approved"  # it ran, because a person approved it in time


async def test_self_approval_is_allowed_for_run_approve_holders(client, issuer, world, cfg, xrig, engine):
    """N-22 decision: the initiator may approve their own run's request (quinn starts the run and holds run:approve)."""
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req, "approve", who="quinn")).status_code == 200
    await xrig.worker("w2").run_once()
    assert len(xrig.tool_hits) == 1


# ----------------------------------------------------------------------------------------------- an expired question
async def test_an_unanswered_agent_question_expires_into_a_rejected_call(client, issuer, world, cfg, xrig, engine):
    rid, aid = await asked(client, issuer, world, cfg, xrig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    await make_overdue(engine, rid)
    r = await answer(client, issuer, world, rid, req, "too late")
    assert r.status_code == 409 and "request.expired" in r.text  # answers are refused after the deadline
    await xrig.worker("w2").run_once()
    assert (await row(engine, rid))[:2] == ("expired", "expiry")
    assert (await run_row(engine, rid))[:2] == ("completed", None) and xrig.clients[aid].calls == 2
    assert not any("human_answer" in x for x in tool_results(xrig.clients[aid]))  # the model got NO answer
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one() == 0
    assert "input.expired" in [t for t, _, _ in await events(engine, rid)]


# -------------------------------------------------------------------------------------------- resume exactly once, races
async def test_several_expiring_requests_resume_the_run_exactly_once(client, issuer, world, cfg, xrig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, xrig, n=3)
    await make_overdue(engine, rid)
    assert await expire_due(engine, queue="runs", max_attempts=3) == 3
    assert await resume_jobs(engine, rid) == 1
    assert await expire_due(engine, queue="runs", max_attempts=3) == 0  # idempotent
    assert await resume_jobs(engine, rid) == 1


async def test_one_answered_one_expired_resumes_once_and_only_the_answered_tool_runs(client, issuer, world, cfg, xrig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, xrig)
    reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
    assert (await answer(client, issuer, world, rid, reqs["Question 0?"], "ANS-0")).json()["runResumed"] is False
    await make_overdue(engine, rid, only="Question 1?")
    await xrig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and await resume_jobs(engine, rid) == 1
    seen = {a: [x for x in tool_results(xrig.clients[a]) if "human_answer" in x] for a in agents}
    assert len(seen[agents[0]]) == 1 and "ANS-0" in seen[agents[0]][0] and seen[agents[1]] == []  # the expired one got no answer
    async with engine.connect() as c:
        assert [
            r[0] for r in (await c.execute(text("select agent_id from tool_invocations where run_id=:i"), {"i": rid})).all()
        ] == [uuid.UUID(agents[0])]


async def test_two_sweepers_and_a_person_racing_never_double_resolve(client, issuer, world, cfg, xrig, engine):
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    await make_overdue(engine, rid)
    barrier = asyncio.Barrier(3)

    async def sweep():
        await barrier.wait()
        return await expire_due(engine, queue="runs", max_attempts=3)

    async def person():
        await barrier.wait()
        return await decide(client, issuer, world, rid, req, "approve")

    a, b, p = await asyncio.gather(sweep(), sweep(), person())
    assert sorted([a, b]) == [0, 1] and p.status_code == 409  # exactly one sweeper won; the late approval lost
    assert await resume_jobs(engine, rid) == 1
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from run_events where run_id=:i and type='approval.expired'"), {"i": rid})
        ).scalar_one() == 1
    await xrig.worker("w2").run_once()
    assert xrig.tool_hits == []


async def test_a_cancelled_run_is_not_resurrected_by_the_sweeper(client, issuer, world, cfg, xrig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    await make_overdue(engine, rid)
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    assert await expire_due(engine, queue="runs", max_attempts=3) == 0  # cancel already closed the request
    assert (await run_row(engine, rid))[0] == "cancelled" and await resume_jobs(engine, rid) == 0


async def test_expiry_in_a_project_that_became_inactive_still_never_runs_the_tool(client, issuer, world, cfg, xrig, engine):
    from tests.api.test_project_lifecycle_api import set_status

    rid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    await set_status(client, issuer, world, "inactive")
    await make_overdue(engine, rid)
    await xrig.worker("w2").run_once()
    assert xrig.tool_hits == [] and (await row(engine, rid))[0] == "expired"
    assert (await run_row(engine, rid))[:2] == ("failed", "project.not_active")  # N-27 still wins: no execution while inactive


async def test_real_time_expiry_with_a_short_period(client, issuer, world, cfg, engine):
    short = Rig(engine, approval_expiry_seconds=0.4)
    rid, *_ = await paused_run(client, issuer, world, cfg, short)
    await asyncio.sleep(0.8)  # tolerant: well past the 0.4 s deadline
    await short.worker("w2").run_once()
    assert (await row(engine, rid))[0] == "expired" and short.tool_hits == []
    assert (await run_row(engine, rid))[:2] == ("completed", None)


# ============================== gaps found by mutation checks ================================================================
async def test_only_the_overdue_request_expires_and_the_run_keeps_waiting_for_the_other(client, issuer, world, cfg, xrig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, xrig)
    await make_overdue(engine, rid, only="Question 1?")
    assert await expire_due(engine, queue="runs", max_attempts=3) == 1
    assert (await row(engine, rid, "Question 1?"))[0] == "expired" and (await row(engine, rid, "Question 0?"))[0] == "pending"
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and await resume_jobs(
        engine, rid
    ) == 0  # NOT resumed: one is still open
    reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
    assert (await answer(client, issuer, world, rid, reqs["Question 0?"], "still welcome")).json()["runResumed"] is True


async def test_the_sweeper_never_resurrects_a_run_that_is_not_waiting(client, issuer, world, cfg, xrig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    async with engine.begin() as c:  # an inconsistent leftover: run already ended
        await c.execute(text("update runs set status='failed', failure_code='x', finished_at=now() where id=:i"), {"i": rid})
    await make_overdue(engine, rid)
    assert await expire_due(engine, queue="runs", max_attempts=3) == 1  # the stale request is closed...
    assert (await run_row(engine, rid))[:2] == ("failed", "x") and await resume_jobs(engine, rid) == 0  # ...but nothing is queued


async def test_the_sweeper_waits_for_whoever_holds_the_run_row(client, issuer, world, cfg, xrig, engine):
    """Same lock order as `decide` (run row first): while a decision/cancel transaction holds the run, the sweeper must wait."""
    rid, *_ = await paused_run(client, issuer, world, cfg, xrig)
    await make_overdue(engine, rid)
    holder = await engine.connect()
    await holder.execute(text("select 1 from runs where id=:i for update"), {"i": rid})
    task = asyncio.create_task(expire_due(engine, queue="runs", max_attempts=3))
    await asyncio.sleep(0.5)
    assert not task.done(), "the sweeper ran while another transaction held the run row"
    await holder.commit()
    assert await asyncio.wait_for(task, 5) == 1
    await holder.close()
