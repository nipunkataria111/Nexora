"""API submit -> worker executes (fake model + fake tool upstream) -> API reads. Real DB, real checkpoints, real queue."""

import asyncio
import uuid

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from nexus.worker import queue as q
from nexus.worker.executor import RunExecutor
from nexus.worker.service import WorkerService
from tests.api.conftest import TOOL_HOST, phase_of, settings
from tests.api.test_runs_api import AG, RUNS, WF, active_workflow, cfg, submit  # noqa: F401  (cfg is an autouse fixture)
from tests.api.test_tools_api import H, P
from tests.fakes.chat_client import FakeChatClient, Turn


class Rig:
    def __init__(self, engine, **overrides):
        self.engine = engine
        self.settings = settings().model_copy(update={"worker_heartbeat_seconds": 0.1, "worker_lease_seconds": 5.0, **overrides})
        self.secrets = InMemorySecretStore()
        self.secrets.values["checkpoint-hmac"] = "k" * 40
        self.clients: dict[str, FakeChatClient] = {}
        self.tool_status = 200
        self.tool_hits: list[httpx.Request] = []

    def egress(self):
        def handle(req):
            self.tool_hits.append(req)
            return httpx.Response(self.tool_status, text="tool-says-hi")

        async def public(h, p):
            return ["93.184.216.34"]

        return EgressPolicy(
            allowed_hosts=[TOOL_HOST],
            resolver=public,
            max_response_bytes=10_000,
            connect_timeout=1,
            total_timeout=3,
            transport=httpx.MockTransport(handle),
        )

    def worker(self, owner="w1", with_clients=True) -> WorkerService:
        rig = self

        class FakeProvider:
            async def prepare(self, specs, state):
                return lambda spec: rig.clients[str(spec.agent_id)]

        ex = RunExecutor(self.engine, self.settings, self.secrets, self.egress(), FakeProvider() if with_clients else None, owner)
        return WorkerService(self.engine, self.settings, ex)

    def script(self, agent_id, *turns):
        self.clients[agent_id] = FakeChatClient(list(turns))


@pytest.fixture
def rig(engine):
    return Rig(engine)


async def run_row(engine, rid):
    async with engine.connect() as c:
        return (
            await c.execute(
                text("select status, failure_code, finished_at is not null, attempt from runs where id=:i"), {"i": rid}
            )
        ).first()


async def events(engine, rid):
    async with engine.connect() as c:
        return [
            (r[0], r[1], r[2])
            for r in (
                await c.execute(text("select type, step_key, data from run_events where run_id=:i order by seq"), {"i": rid})
            ).all()
        ]


async def reserved(engine, rid):
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select coalesce(sum(reserved_tokens + reserved_tool_calls + reserved_turns), 0) from budget_usage "
                    "where run_id=:i"
                ),
                {"i": rid},
            )
        ).scalar_one()


async def tool_workflow(client, issuer, world, cfg_id, tool_name="lookup"):
    """agent -> tool step -> terminal"""
    h = H(issuer, world, "quinn")
    a = (
        await client.post(
            AG(world),
            json={
                "name": f"ag-{uuid.uuid4().hex[:6]}",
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
    t = (
        await client.post(
            f"/api/v1/projects/{P(world)}/tools",
            json={
                "name": f"{tool_name}-{uuid.uuid4().hex[:4]}",
                "target": f"https://{TOOL_HOST}/run",
                "parametersSchema": {"type": "object"},
                "effect": "read",
                "timeoutSeconds": 5,
                "maxRetries": 0,
            },
            headers=h,
        )
    ).json()["id"]
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "write",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "write", "type": "agent", "agentId": a, "reads": ["topic"], "writes": ["draft"]},
            {"key": "lookup", "type": "tool", "toolId": t, "reads": ["draft"], "writes": ["facts"]},
            {"key": "end", "type": "terminal", "reads": ["draft", "facts"]},
        ],
        "edges": [{"from": "write", "to": "lookup"}, {"from": "lookup", "to": "end"}],
    }
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid, a


# -- happy path ----------------------------------------------------------------------------------------------------------
async def test_submitted_run_is_executed_to_completion_and_fully_recorded(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="THE-RESULT"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    assert await rig.worker().run_once() is True
    assert await run_row(engine, rid) == ("completed", None, True, 1)
    h = H(issuer, world, "alice")
    got = (await client.get(f"{RUNS(world)}/{rid}", headers=h)).json()
    assert got["status"] == "completed" and got["output"] == {"out": "THE-RESULT"} and got["currentStep"] == "end"
    assert got["usage"] == {"tokens": 15, "cost": "0E-8", "turns": 1, "toolCalls": 0, "usageIncomplete": False}
    assert [(t, k) for t, k, _ in await events(engine, rid)] == [
        ("run.created", None),
        ("run.started", None),
        ("step.started", "go"),
        ("step.completed", "go"),
        ("step.started", "end"),
        ("step.completed", "end"),
        ("run.completed", None),
    ]
    async with engine.connect() as c:
        assert [
            tuple(r)
            for r in (
                await c.execute(text("select step_key, status from run_steps where run_id=:i order by started_at"), {"i": rid})
            ).all()
        ] == [("go", "completed"), ("end", "completed")]
        assert (
            await c.execute(text("select status from background_jobs where run_id=:i"), {"i": rid})
        ).scalar_one() == "succeeded"
        assert (
            await c.execute(
                text("select count(*) from outbox_events where aggregate_id=:i and event_type='run.completed'"), {"i": rid}
            )
        ).scalar_one() == 1
        assert (await c.execute(text("select count(*) from run_checkpoints where run_id=:i"), {"i": rid})).scalar_one() >= 1
    assert await reserved(engine, rid) == 0
    assert await rig.worker().run_once() is False  # queue drained


async def test_failed_governance_stop_records_only_a_code(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="never"))
    rid = (await submit(client, issuer, world, wid, budget={"maxTokens": 5})).json()["id"]  # too small for one model call
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("failed", "budget.exceeded", True, 1)
    assert rig.clients[aid].calls == 0  # no provider call was made
    ev = await events(engine, rid)
    assert ev[-1][0] == "run.failed" and ev[-1][2] == {"code": "budget.exceeded"}


async def test_missing_client_factory_fails_the_run_closed(client, issuer, world, cfg, rig, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker(with_clients=False).run_once()
    assert await run_row(engine, rid) == ("failed", "llm.client_unavailable", True, 1)


async def test_unexpected_errors_never_leak_into_the_run_record(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    boom = FakeChatClient([Turn(text="x")])

    async def explode(*a, **k):
        raise RuntimeError("SECRET-INTERNAL-DETAIL password=hunter2")

    boom._inner_get_response = lambda **k: explode()  # noqa: SLF001
    rig.clients[aid] = boom
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    row = await run_row(engine, rid)
    assert row[0] == "failed" and row[1] == "run.internal_error"
    async with engine.connect() as c:
        dump = str((await c.execute(text("select failure_code, failure_detail from runs where id=:i"), {"i": rid})).all()) + str(
            await events(engine, rid)
        )
    assert "hunter2" not in dump and "SECRET-INTERNAL-DETAIL" not in dump


# -- cancel --------------------------------------------------------------------------------------------------------------
async def test_cancelling_a_running_run_stops_the_model_call_and_finalises_cancelled(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="late", delay=30))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    task = asyncio.create_task(rig.worker().run_once())
    for _ in range(100):
        if (
            (await run_row(engine, rid))[0] == "running"
            and rig.clients[aid].calls == 0
            and any(t == "step.started" for t, _, _ in await events(engine, rid))
        ):
            break
        await asyncio.sleep(0.05)
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).json() == {
        "status": "cancelling"
    }
    await asyncio.wait_for(task, 10)
    assert await run_row(engine, rid) == ("cancelled", None, True, 1)
    assert [t for t, _, _ in await events(engine, rid)][-1] == "run.cancelled"
    assert await reserved(engine, rid) == 0
    async with engine.connect() as c:
        assert (
            await c.execute(text("select status from run_steps where run_id=:i and step_key='go'"), {"i": rid})
        ).scalar_one() == "cancelled"
        assert (
            await c.execute(text("select status from background_jobs where run_id=:i"), {"i": rid})
        ).scalar_one() == "succeeded"


async def test_a_job_for_an_already_cancelled_run_does_nothing(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="x"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:  # simulate the race: cancelled after the job was claimable
        await c.execute(text("update runs set status='cancelled', finished_at=now() where id=:i"), {"i": rid})
    await rig.worker().run_once()
    assert rig.clients[aid].calls == 0 and (await run_row(engine, rid))[0] == "cancelled"


# -- leases, reaper, redelivery ------------------------------------------------------------------------------------------
async def test_a_worker_that_loses_its_lease_stops_and_does_not_finalise(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="late", delay=30))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    task = asyncio.create_task(rig.worker("w1").run_once())
    for _ in range(100):
        if (await run_row(engine, rid))[0] == "running":
            break
        await asyncio.sleep(0.05)
    async with engine.begin() as c:  # another worker "took over"
        await c.execute(text("update background_jobs set lease_owner='w2' where run_id=:i"), {"i": rid})
    await asyncio.wait_for(task, 10)
    assert (await run_row(engine, rid))[0] == "running"  # untouched: the new owner decides
    async with engine.connect() as c:
        assert (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first() == (
            "running",
            "w2",
        )


async def test_reaper_requeues_while_attempts_remain_then_kills_and_fails_the_run(client, issuer, world, cfg, rig, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await c.execute(text("update runs set status='running' where id=:i"), {"i": rid})
        await c.execute(
            text(
                "update background_jobs set status='running', lease_owner='dead', attempts=1, "
                "lease_expires_at = now() - interval '1 minute' where run_id=:i"
            ),
            {"i": rid},
        )
    assert await q.reap(engine, "runs") == (1, 0)
    async with engine.connect() as c:
        assert (await c.execute(text("select status from background_jobs where run_id=:i"), {"i": rid})).scalar_one() == "queued"
    async with engine.begin() as c:
        await c.execute(
            text(
                "update background_jobs set status='running', lease_owner='dead', attempts=3, "
                "lease_expires_at = now() - interval '1 minute' where run_id=:i"
            ),
            {"i": rid},
        )
    assert await q.reap(engine, "runs") == (0, 1)
    assert await run_row(engine, rid) == ("failed", "worker.lost", True, 0)
    assert [t for t, _, _ in await events(engine, rid)][-1] == "run.failed"
    assert await q.reap(engine, "runs") == (0, 0)  # nothing left to reap


async def test_a_live_lease_is_never_reaped(client, issuer, world, cfg, rig, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    job = await q.claim(engine, "runs", "w1", 60)
    assert job is not None and await q.reap(engine, "runs") == (0, 0)
    assert await q.heartbeat(engine, job.id, "w1", 60) is True and await q.heartbeat(engine, job.id, "intruder", 60) is False
    assert job.run_id == uuid.UUID(rid)


async def test_redelivered_job_continues_a_running_run(client, issuer, world, cfg, rig, engine):
    """Worker died mid-run: the job is requeued by the reaper and the next worker simply executes it."""
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="DONE"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await c.execute(text("update runs set status='running', started_at=now(), attempt=1 where id=:i"), {"i": rid})
    await rig.worker("w2").run_once()
    assert await run_row(engine, rid) == ("completed", None, True, 2)


async def test_each_job_is_executed_exactly_once_under_concurrent_workers(client, issuer, world, cfg, rig, engine):
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_concurrent_runs = 10 where id = 1"))
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rids = [(await submit(client, issuer, world, wid)).json()["id"] for _ in range(6)]
    results = await asyncio.gather(*[rig.worker(f"w{i}").run_once() for i in range(8)])
    assert sorted(results, reverse=True) == [True] * 6 + [False] * 2
    assert [(await run_row(engine, r))[0] for r in rids] == ["completed"] * 6
    assert rig.clients[aid].calls == 6  # one model call per run, none duplicated


async def test_unknown_job_kinds_are_failed_not_executed(client, issuer, world, cfg, rig, engine):
    async with engine.begin() as c:
        await c.execute(
            text("insert into background_jobs (queue, kind, payload, max_attempts) values ('runs', 'mystery', '{}', 3)")
        )
    try:
        assert await rig.worker().run_once() is True
        async with engine.connect() as c:
            assert (await c.execute(text("select status, last_error from background_jobs where kind='mystery'"))).first() == (
                "failed",
                "unknown job kind",
            )
    finally:
        async with engine.begin() as c:
            await c.execute(text("delete from background_jobs where kind='mystery'"))


# -- resume --------------------------------------------------------------------------------------------------------------
async def test_failed_tool_step_is_resumed_through_the_api_without_rerunning_the_agent(client, issuer, world, cfg, rig, engine):
    wid, aid = await tool_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="DRAFT"))
    rig.tool_status = 500
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "tool.upstream_5xx")
    assert rig.clients[aid].calls == 1 and len(rig.tool_hits) == 1

    rig.tool_status = 200  # the upstream recovered
    assert (await client.post(f"{RUNS(world)}/{rid}/resume", headers=H(issuer, world, "quinn"))).status_code == 202
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert rig.clients[aid].calls == 1  # NOT re-run
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()["output"]
    assert out == {"draft": "DRAFT", "facts": "tool-says-hi"}
    types = [t for t, _, _ in await events(engine, rid)]
    assert "run.failed" in types and "run.resume_requested" in types and "run.resumed" in types and types[-1] == "run.completed"
    async with engine.connect() as c:
        assert [
            r[0] for r in (await c.execute(text("select status from tool_invocations where run_id=:i"), {"i": rid})).all()
        ] == ["succeeded"]


# -- accounting, keys, shutdown, output -----------------------------------------------------------------------------------
async def test_reservations_leaked_by_a_crashed_worker_are_charged_not_forgotten(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:  # what a worker killed mid model-call leaves behind
        await c.execute(
            text(
                "insert into budget_usage (run_id, scope_key, reserved_tokens, reserved_cost, reserved_turns) "
                "values (:i, 'run', 100, 1, 1)"
            ),
            {"i": rid},
        )
    await rig.worker().run_once()
    async with engine.connect() as c:
        row = (
            await c.execute(
                text(
                    "select tokens, cost, turns, reserved_tokens, reserved_cost, reserved_turns, usage_incomplete "
                    "from budget_usage where run_id=:i and scope_key='run'"
                ),
                {"i": rid},
            )
        ).first()
    assert tuple(row) == (
        115,
        1,  # what the crashed worker reserved; calls themselves aren't priced
        2,
        0,
        0,
        0,
        False,
    )  # 15 real + 100 worst-case charged
    assert [d for t, _, d in await events(engine, rid) if t == "run.completed"][0]["chargedLeakedReservations"] == 1


async def test_without_the_checkpoint_key_the_run_fails_closed(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rig.settings = rig.settings.model_copy(update={"credential_encryption_keys": SecretStr("")})
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "checkpoint.key_unavailable") and rig.clients[aid].calls == 0


async def test_graceful_shutdown_hands_the_job_back_without_charging_an_attempt(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="late", delay=30))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    task = asyncio.create_task(rig.worker().run_once())
    for _ in range(100):
        if (await run_row(engine, rid))[0] == "running" and any(t == "step.started" for t, _, _ in await events(engine, rid)):
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with engine.connect() as c:
        assert tuple(
            (
                await c.execute(text("select status, attempts, lease_owner from background_jobs where run_id=:i"), {"i": rid})
            ).first()
        ) == ("queued", 0, None)
    assert (await run_row(engine, rid))[0] == "running"  # still resumable by the next worker
    assert await reserved(engine, rid) == 0


async def test_oversized_output_is_truncated_not_stored_whole(client, issuer, world, cfg, engine):
    rig = Rig(engine, run_output_max_chars=20)
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="X" * 500))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()["output"]
    assert out["truncated"] is True and len(out["preview"]) == 20


async def test_a_redelivered_job_for_a_run_with_a_pending_cancel_finalises_cancelled_without_running(
    client, issuer, world, cfg, rig, engine
):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="x"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:  # worker died after the cancel request; the reaper re-queued the job
        await c.execute(text("update runs set status='cancelling', cancel_requested_at=now() where id=:i"), {"i": rid})
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:3] == ("cancelled", None, True) and rig.clients[aid].calls == 0
    assert [t for t, _, _ in await events(engine, rid)][-1] == "run.cancelled"
