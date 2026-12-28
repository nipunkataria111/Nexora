"""Several agents of ONE parallel step ask a person at the same time (spike S-5): every question is its own request, answers may
arrive in any order, the LAST answer resumes the run exactly once, and each answer reaches only the call that asked."""

import asyncio
import uuid

from sqlalchemy import text

from nexus.domain.hitl import ASK_HUMAN_NAME
from tests.api.conftest import phase_of
from tests.api.test_ask_human_e2e import answer, answers_seen
from tests.api.test_hitl_e2e import requests_of, start
from tests.api.test_runs_api import AG, RUNS, WF, cfg  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn


async def parallel_asking(client, issuer, world, cfg_id, rig, n=2, questions=None):
    h = H(issuer, world, "quinn")
    agents = []
    for i in range(n):
        a = (
            await client.post(
                AG(world),
                json={
                    "name": f"par{i}-{uuid.uuid4().hex[:5]}",
                    "instructions": "x",
                    "llmConfigurationId": cfg_id,
                    "modelId": "m1",
                    "temperature": "0.5",
                    "maxOutputTokens": 1000,
                    "maxTokens": 50000,
                    "maxCost": "5",
                    "maxTurns": 10,
                    "maxToolCalls": 10,
                },
                headers=h,
            )
        ).json()["id"]
        agents.append(a)
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "go",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {
                "key": "go",
                "type": "agent",
                "agentId": agents[0],
                "parallelAgentIds": agents,
                "reads": ["topic"],
                "writes": ["out"],
            },
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "go", "to": "end"}],
    }
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    qs = questions or [f"Question {i}?" for i in range(n)]
    for a, q in zip(agents, qs, strict=True):
        rig.script(a, Turn(tool_calls=[(ASK_HUMAN_NAME, {"question": q})]), Turn(text=f"done-{q}"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    return rid, agents


async def resume_jobs(engine, rid):
    async with engine.connect() as c:
        return (
            await c.execute(text("select count(*) from background_jobs where run_id=:i and kind='run.resume'"), {"i": rid})
        ).scalar_one()


def mine(fake):
    return [a["response"] for a in answers_seen(fake)]


async def test_each_agent_gets_its_own_request_and_its_own_answer_in_any_order(client, issuer, world, cfg, rig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, rig)
    assert [rig.clients[a].calls for a in agents] == [1, 1]
    # PRECONDITION that makes this test meaningful: the provider gave BOTH agents the very same call id
    async with engine.connect() as c:
        ids = {
            r[0]
            for r in (await c.execute(text("select arguments->>'callId' from human_requests where run_id=:i"), {"i": rid})).all()
        }
    assert len(ids) == 2, "the answer link must stay distinct per agent even though the provider's call ids collide"
    reqs = {r["question"]: r for r in await requests_of(client, issuer, world, rid)}
    assert (
        {r["status"] for r in reqs.values()} == {"pending"}
        and reqs["Question 0?"]["agentId"] == agents[0]
        and reqs["Question 1?"]["agentId"] == agents[1]
    )
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    # answer the SECOND question first
    first = await answer(client, issuer, world, rid, reqs["Question 1?"]["id"], "ANSWER-FOR-1")
    assert first.json() == {"status": "provided", "runResumed": False}  # one question is still open: stay paused
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and await resume_jobs(engine, rid) == 0
    await rig.worker("w2").run_once()  # nothing to do: no job was queued
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and [rig.clients[a].calls for a in agents] == [1, 1]
    last = await answer(client, issuer, world, rid, reqs["Question 0?"]["id"], "ANSWER-FOR-0")
    assert (
        last.json() == {"status": "provided", "runResumed": True} and await resume_jobs(engine, rid) == 1
    )  # the LAST answer queues ONE resume
    await rig.worker("w3").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert mine(rig.clients[agents[0]]) == ["ANSWER-FOR-0"] and mine(rig.clients[agents[1]]) == ["ANSWER-FOR-1"]  # no cross-over
    async with engine.connect() as c:
        inv = (
            await c.execute(text("select status, agent_id from tool_invocations where run_id=:i order by agent_id"), {"i": rid})
        ).all()
    assert sorted(str(a) for _, a in inv) == sorted(agents) and {s_ for s_, _ in inv} == {
        "succeeded"
    }  # one governed call per agent


async def test_three_agents_and_every_answer_order(client, issuer, world, cfg, rig, engine):
    import itertools

    for order in itertools.permutations(range(3)):
        rid, agents = await parallel_asking(client, issuer, world, cfg, rig, n=3)
        reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
        resumed = []
        for k in order:
            resumed.append((await answer(client, issuer, world, rid, reqs[f"Question {k}?"], f"A{k}")).json()["runResumed"])
        assert resumed == [False, False, True], order  # exactly the last answer resumes
        await rig.worker("w2").run_once()
        assert (await run_row(engine, rid))[:2] == ("completed", None), order
        assert [mine(rig.clients[a]) for a in agents] == [["A0"], ["A1"], ["A2"]], order


async def test_simultaneous_answers_resume_the_run_exactly_once(client, issuer, world, cfg, rig, engine):
    for _ in range(5):  # repeat: it is a race
        rid, agents = await parallel_asking(client, issuer, world, cfg, rig)
        reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
        barrier = asyncio.Barrier(2)

        async def go(q, v, rid=rid, reqs=reqs, barrier=barrier):
            await barrier.wait()
            return await answer(client, issuer, world, rid, reqs[q], v)

        a, b = await asyncio.gather(go("Question 0?", "X0"), go("Question 1?", "X1"))
        assert a.status_code == 200 and b.status_code == 200
        assert sorted([a.json()["runResumed"], b.json()["runResumed"]]) == [False, True]  # never both, never neither
        assert await resume_jobs(engine, rid) == 1
        await rig.worker("w2").run_once()
        assert (await run_row(engine, rid))[:2] == ("completed", None)
        assert [mine(rig.clients[x]) for x in agents] == [["X0"], ["X1"]]


async def test_an_answer_counts_once_and_only_for_its_own_run_and_request(client, issuer, world, cfg, rig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, rig)
    rid2, agents2 = await parallel_asking(client, issuer, world, cfg, rig)
    r1 = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
    r2 = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid2)}
    assert (await answer(client, issuer, world, rid, r2["Question 0?"], "cross-run")).status_code == 404  # request of ANOTHER run
    assert (await answer(client, issuer, world, rid2, r1["Question 0?"], "cross-run")).status_code == 404
    assert (await answer(client, issuer, world, rid, str(uuid.uuid4()), "ghost")).status_code == 404
    assert (await answer(client, issuer, world, rid, r1["Question 0?"], "first")).status_code == 200
    again = await answer(client, issuer, world, rid, r1["Question 0?"], "second")
    assert again.status_code == 409 and "request.not_pending" in again.text  # accepted ONCE
    other_project = await client.post(
        f"/api/v1/projects/{P(world, 'B')}/runs/{rid}/inputs/{r1['Question 1?']}",
        json={"response": "x"},
        headers=H(issuer, world, "bob"),
    )
    assert other_project.status_code in (403, 404)  # and never across projects
    for q in ("Question 0?", "Question 1?"):  # run 2 untouched by all of it
        assert [r["status"] for r in await requests_of(client, issuer, world, rid2) if r["question"] == q] == ["pending"]
    assert (await run_row(engine, rid2))[0] == "awaiting_approval"
    async with engine.connect() as c:
        stored = (
            await c.execute(text("select decision->>'response' from human_requests where id=:i"), {"i": r1["Question 0?"]})
        ).scalar_one()
    assert stored == "first"  # the refused second answer changed nothing


async def test_cancel_with_some_questions_answered_and_some_pending(client, issuer, world, cfg, rig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, rig)
    reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
    await answer(client, issuer, world, rid, reqs["Question 0?"], "kept")
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    assert (await run_row(engine, rid))[0] == "cancelled"
    st = {r["question"]: r["status"] for r in await requests_of(client, issuer, world, rid)}
    assert st == {"Question 0?": "provided", "Question 1?": "cancelled"}  # history is kept, the open one is closed
    assert (await answer(client, issuer, world, rid, reqs["Question 1?"], "late")).status_code == 409
    await rig.worker("w2").run_once()
    assert all(rig.clients[a].calls == 1 for a in agents)  # a cancelled run never continues


async def test_one_open_question_keeps_the_whole_step_waiting_even_after_a_restart(client, issuer, world, cfg, rig, engine):
    rid, agents = await parallel_asking(client, issuer, world, cfg, rig)
    reqs = {r["question"]: r["id"] for r in await requests_of(client, issuer, world, rid)}
    await answer(client, issuer, world, rid, reqs["Question 0?"], "one")
    async with engine.begin() as c:  # a stale/duplicate resume job
        await c.execute(text("update runs set status='queued' where id=:i"), {"i": rid})
        await c.execute(
            text(
                "insert into background_jobs (queue, kind, payload, run_id, max_attempts) values ('runs','run.resume','{}',:i,3)"
            ),
            {"i": rid},
        )
    await rig.worker("w9").run_once()  # a brand-new process
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and [rig.clients[a].calls for a in agents] == [1, 1]
    assert sorted(r["status"] for r in await requests_of(client, issuer, world, rid)) == ["pending", "provided"]
    await answer(client, issuer, world, rid, reqs["Question 1?"], "two")
    await rig.worker("w9").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
