"""Several workers and users on ONE database and ONE queue: cross-worker resume, atomic claiming, restarts, retries,
ownership, key rotation and older signatures. Real API + worker + Postgres; fake model and tool upstream."""

import asyncio
import uuid
from collections import Counter

import pytest
import structlog
from pydantic import SecretStr
from sqlalchemy import text
from structlog.testing import capture_logs

from nexus.application import run_service
from nexus.maf.checkpoint_keys import CheckpointContext, _legacy_mac, load_checkpoint_keyring
from nexus.maf.checkpoints import CheckpointAccessError, PostgresCheckpointStorage, resign_checkpoints
from nexus.maf.workflow import CHECKPOINT_TYPES
from nexus.worker import queue as q
from tests.api.conftest import TEST_CREDENTIAL_KEYS
from tests.api.test_hitl_e2e import decide, paused_run, requests_of
from tests.api.test_runs_api import RUNS, active_workflow, cfg, submit  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import Rig, events, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn

SECOND_KEY = "test-k2:dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXU="


@pytest.fixture
def logs(client, monkeypatch):
    """Captured structured logs. The app caches loggers on first use, so give the modules fresh ones (after app start)."""
    from nexus.maf import checkpoints
    from nexus.worker import executor, service

    structlog.reset_defaults()
    for module in (checkpoints, executor, service):
        monkeypatch.setattr(module, "log", structlog.get_logger())
    with capture_logs() as captured:
        yield captured


def other_machine(a: Rig, *, keyring: str = TEST_CREDENTIAL_KEYS, local_file: str | None = None, **overrides) -> Rig:
    """A second host: its own local secret directory, the same database, queue, model and tool upstream."""
    b = Rig(a.engine, credential_encryption_keys=SecretStr(keyring), worker_retry_delay_seconds=0.0, **overrides)
    b.secrets.values.clear()
    if local_file:
        b.secrets.values["checkpoint-hmac"] = local_file
    b.clients, b.tool_hits = a.clients, a.tool_hits
    return b


async def approve_all(client, issuer, world, rid):
    for item in await requests_of(client, issuer, world, rid):
        assert (await decide(client, issuer, world, rid, item["id"])).status_code == 200


async def rows(engine, sql, **params):
    async with engine.connect() as c:
        return [tuple(r) for r in (await c.execute(text(sql), params)).all()]


async def signatures(engine, rid):
    return [bytes(r[0]) for r in await rows(engine, "select payload_hmac from run_checkpoints where run_id=:i", i=rid)]


async def context_of(engine, rid) -> CheckpointContext:
    row = (await rows(engine, "select id, project_id, workflow_id, initiated_by from runs where id=:i", i=rid))[0]
    return CheckpointContext(*row)


async def storage_for(rig_, ctx, **kw):
    keys = await load_checkpoint_keyring(rig_.settings, rig_.secrets)
    return PostgresCheckpointStorage(rig_.engine, ctx, keys, max_bytes=5_000_000, allowed_types=CHECKPOINT_TYPES, **kw)


async def checkpoint_names(engine, rid):
    return (await rows(engine, "select distinct workflow_name from run_checkpoints where run_id=:i", i=rid))[0][0]


# -- the reported failure ------------------------------------------------------------------------------------------------
async def test_a_run_paused_on_one_machine_resumes_on_another_with_a_different_local_key(
    client, issuer, world, cfg, rig, engine, logs
):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)  # signed on machine A (local file "kkk...")
    await approve_all(client, issuer, world, rid)
    b = other_machine(rig, local_file="a-completely-different-local-key-file-value")
    logs.clear()
    await b.worker("machine-b").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and len(rig.tool_hits) == 1
    assert all(s.startswith(b"v2:test-k1:") for s in await signatures(engine, rid))
    named = {e["event"]: e for e in logs}
    assert {"job_claimed", "run_attempt_started", "checkpoint_verified", "checkpoint_signed", "run_attempt_ended"} <= set(named)
    assert named["checkpoint_verified"]["worker_id"] == "machine-b" and named["checkpoint_verified"]["key_ids"] == ["test-k1"]
    assert TEST_CREDENTIAL_KEYS.split(":")[1] not in str(logs) and "a-completely-different" not in str(logs)


# -- concurrency ---------------------------------------------------------------------------------------------------------
async def test_many_users_and_workflows_run_concurrently_across_workers(client, issuer, world, cfg, rig, engine):
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_concurrent_runs=50 where id=1"))
    submitted = []
    for i, who in enumerate(["quinn", "builder"] * 4):
        wid, aid = await active_workflow(client, issuer, world, cfg)
        rig.script(aid, Turn(text=f"result-{i}", delay=0.1))
        submitted.append(((await submit(client, issuer, world, wid, who=who)).json()["id"], who))
    machines = [rig, other_machine(rig), other_machine(rig)]

    async def drain(m, name):
        while await m.worker(name).run_once():
            pass

    await asyncio.gather(*(drain(m, f"w{n}") for n, m in enumerate(machines * 2)))
    for i, (rid, who) in enumerate(submitted):
        assert (await run_row(engine, rid)) == ("completed", None, True, 1)  # exactly one attempt each
        out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()["output"]
        assert out == {"out": f"result-{i}"}
        payload = (await rows(engine, "select payload from background_jobs where run_id=:i", i=rid))[0][0]
        ctx = await context_of(engine, rid)
        assert str(ctx.user_id) == str(world.ids["users"][who])
        assert payload == {
            "runId": rid,
            "projectId": str(ctx.project_id),
            "workflowId": str(ctx.workflow_id),
            "userId": str(ctx.user_id),
        }
        assert await (await storage_for(rig, ctx)).get_latest(workflow_name=await checkpoint_names(engine, rid))


async def test_concurrent_claimers_never_get_the_same_job(client, issuer, world, cfg, rig, engine):
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_concurrent_runs=50 where id=1"))
    wid, _ = await active_workflow(client, issuer, world, cfg)
    runs = {(await submit(client, issuer, world, wid)).json()["id"] for _ in range(6)}
    claimed = await asyncio.gather(*(q.claim(engine, "runs", f"w{i}", 60) for i in range(9)))
    got = [str(j.run_id) for j in claimed if j]
    assert Counter(got) == Counter(runs)


async def test_one_worker_process_runs_several_jobs_at_once(client, issuer, world, cfg, rig, engine):
    submitted = []
    for _ in range(3):
        wid, aid = await active_workflow(client, issuer, world, cfg)
        rig.script(aid, Turn(text="ok", delay=30))
        submitted.append((await submit(client, issuer, world, wid)).json()["id"])
    stop = asyncio.Event()
    m = other_machine(rig, worker_concurrency=3, worker_poll_seconds=0.05)
    task = asyncio.create_task(m.worker("multi").run_forever(stop))
    for _ in range(200):
        states = [(await run_row(engine, r))[0] for r in submitted]
        if states == ["running"] * 3:
            break
        await asyncio.sleep(0.05)
    assert states == ["running"] * 3
    task.cancel()  # shutdown: every slot hands its job back
    with pytest.raises(asyncio.CancelledError):
        await task
    jobs = await rows(engine, "select status, attempts from background_jobs where run_id = any(:i)", i=submitted)
    assert jobs == [("queued", 0)] * 3


# -- duplicates and stale workers ----------------------------------------------------------------------------------------
async def test_a_run_never_has_two_queued_or_two_executing_jobs(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await run_service.enqueue(c, rid, "run.resume", "runs", 3)
    assert (await rows(engine, "select count(*) from background_jobs where run_id=:i", i=rid)) == [(1,)]
    first = await q.claim(engine, "runs", "w1", 60)
    async with engine.begin() as c:  # a second job while the first is executing waits its turn
        await run_service.enqueue(c, rid, "run.resume", "runs", 3)
    assert first and await q.claim(engine, "runs", "w2", 60) is None
    await q.finish(engine, first.id, "w1", ok=True)
    assert await q.claim(engine, "runs", "w2", 60)


async def test_a_job_whose_recorded_context_disagrees_with_the_run_never_executes(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="never"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await c.execute(
            text(
                "update background_jobs set payload = jsonb_set(payload, '{userId}', to_jsonb(cast(:u as text))) where run_id=:i"
            ),
            {"u": str(uuid.uuid4()), "i": rid},
        )
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "job.context_mismatch") and rig.clients[aid].calls == 0


async def test_a_worker_that_no_longer_holds_the_job_can_neither_checkpoint_nor_finalise(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    ctx, name = await context_of(engine, rid), await checkpoint_names(engine, rid)
    latest = await (await storage_for(rig, ctx)).get_latest(workflow_name=name)
    await approve_all(client, issuer, world, rid)
    job = await q.claim(engine, "runs", "new-owner", 60)
    stale = await storage_for(rig, ctx, worker_id="old-owner", job_id=job.id)
    with pytest.raises(CheckpointAccessError):
        await stale.save(latest)
    await (await storage_for(rig, ctx, worker_id="new-owner", job_id=job.id)).save(latest)
    run = {"id": ctx.run_id, "project_id": ctx.project_id}
    async with engine.begin() as c:
        await c.execute(text("update runs set status='running', lease_owner='new-owner' where id=:i"), {"i": rid})
    await rig.worker("old-owner")._x._finalize_failure(run, job, "run.internal_error")
    assert (await run_row(engine, rid))[:2] == ("running", None)


# -- restarts and retries ------------------------------------------------------------------------------------------------
async def test_a_worker_killed_mid_run_is_replaced_and_the_checkpoint_restored(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="never", delay=30), Turn(text="after-restart"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    task = asyncio.create_task(rig.worker("first").run_once())
    for _ in range(200):
        if rig.clients[aid].calls == 1 and await signatures(engine, rid):
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await other_machine(rig).worker("second").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert "run.resumed" in [t for t, _, _ in await events(engine, rid)]


async def test_a_node_without_the_key_hands_the_job_back_and_a_capable_node_finishes_it(
    client, issuer, world, cfg, rig, engine, logs
):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    await approve_all(client, issuer, world, rid)
    wrong = other_machine(rig, keyring=SECOND_KEY)
    await wrong.worker("misconfigured").run_once()
    assert (await run_row(engine, rid))[:2] == ("queued", None) and rig.tool_hits == []
    assert {"checkpoint_verification_failed", "job_deferred"} <= {e["event"] for e in logs}
    await rig.worker("capable").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and len(rig.tool_hits) == 1


async def test_when_no_node_can_verify_the_run_fails_after_the_attempts_and_stays_resumable(
    client, issuer, world, cfg, rig, engine
):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    await approve_all(client, issuer, world, rid)
    wrong = other_machine(rig, keyring=SECOND_KEY)
    for _ in range(wrong.settings.worker_job_max_attempts):
        assert await wrong.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "checkpoint.key_unavailable")
    assert not await wrong.worker().run_once()
    h = H(issuer, world, "quinn")
    assert (await client.post(f"{RUNS(world)}/{rid}/resume", headers=h)).status_code == 202
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)


async def test_a_tampered_checkpoint_is_refused_at_once_and_nothing_runs(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    await approve_all(client, issuer, world, rid)
    async with engine.begin() as c:
        await c.execute(
            text("update run_checkpoints set payload = overlay(payload placing '\\x58'::bytea from 10 for 1) where run_id=:i"),
            {"i": rid},
        )
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "checkpoint.integrity_failed") and rig.tool_hits == []


# -- ownership -----------------------------------------------------------------------------------------------------------
async def test_checkpoints_are_invisible_outside_their_owner_context(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    ctx, name = await context_of(engine, rid), await checkpoint_names(engine, rid)
    mine = await (await storage_for(rig, ctx)).list_checkpoint_ids(workflow_name=name)
    assert mine
    for field in ("project_id", "workflow_id", "user_id"):
        other = await storage_for(rig, CheckpointContext(**{**ctx.__dict__, field: uuid.uuid4()}))
        assert await other.list_checkpoint_ids(workflow_name=name) == []
        assert await other.get_latest(workflow_name=name) is None
        assert await other.delete(mine[0]) is False
        assert await other.prune(keep_latest=1) == 0


async def test_the_owner_can_prune_and_delete_its_checkpoints(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    ctx, name = await context_of(engine, rid), await checkpoint_names(engine, rid)
    store = await storage_for(rig, ctx)
    before = await store.list_checkpoint_ids(workflow_name=name)
    removed = await store.prune(keep_latest=1)
    kept = await store.list_checkpoint_ids(workflow_name=name)
    assert removed >= 1 and len(kept) == len(before) - removed
    assert await store.delete(kept[0]) is True


async def test_only_the_initiator_or_a_run_manager_may_resume(client, issuer, world, cfg, rig, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    theirs = (await submit(client, issuer, world, wid, who="quinn")).json()["id"]
    mine = (await submit(client, issuer, world, wid, who="builder")).json()["id"]
    async with engine.begin() as c:
        for rid in (theirs, mine):
            await c.execute(text("update runs set status='failed', finished_at=now() where id=:i"), {"i": rid})
    builder = H(issuer, world, "builder")  # has run:resume, not run:cancel_any
    denied = await client.post(f"{RUNS(world)}/{theirs}/resume", headers=builder)
    assert denied.status_code == 403 and "resume another user's run" in denied.text
    allowed = await client.post(f"{RUNS(world)}/{mine}/resume", headers=builder)
    assert "run.no_checkpoint" in allowed.text  # past the ownership check
    assert "run.no_checkpoint" in (await client.post(f"{RUNS(world)}/{theirs}/resume", headers=H(issuer, world, "quinn"))).text


# -- key rotation and older signatures -----------------------------------------------------------------------------------
async def test_a_run_paused_before_a_key_rotation_resumes_after_it(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    await approve_all(client, issuer, world, rid)
    await other_machine(rig, keyring=f"{SECOND_KEY},{TEST_CREDENTIAL_KEYS}").worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert any(s.startswith(b"v2:test-k2:") for s in await signatures(engine, rid))


async def test_resigning_moves_checkpoints_to_the_new_key_so_the_old_one_can_be_removed(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    rotated = other_machine(rig, keyring=f"{SECOND_KEY},{TEST_CREDENTIAL_KEYS}")
    counts = await resign_checkpoints(engine, await load_checkpoint_keyring(rotated.settings, rotated.secrets), batch=1)
    assert counts["resigned"] >= 1
    assert all(s.startswith(b"v2:test-k2:") for s in await signatures(engine, rid))
    await approve_all(client, issuer, world, rid)
    await other_machine(rig, keyring=SECOND_KEY).worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)


async def test_older_checkpoints_are_verified_where_their_key_lives_and_then_upgraded(client, issuer, world, cfg, rig, engine):
    rid, _, _, _ = await paused_run(client, issuer, world, cfg, rig)
    local = rig.secrets.values["checkpoint-hmac"].encode()
    async with engine.begin() as c:  # exactly what the previous version stored
        found = (
            await c.execute(text("select checkpoint_id, workflow_name, payload from run_checkpoints where run_id=:i"), {"i": rid})
        ).all()
        for cp, name, payload in found:
            await c.execute(
                text("update run_checkpoints set payload_hmac=:m where checkpoint_id=:c"),
                {"m": _legacy_mac(local, uuid.UUID(rid), cp, name, bytes(payload)), "c": cp},
            )
    await approve_all(client, issuer, world, rid)
    await other_machine(rig).worker("without-old-key").run_once()
    assert (await run_row(engine, rid))[:2] == ("queued", None)
    assert all(len(s) == 32 for s in await signatures(engine, rid))  # left untouched by the node that cannot judge it
    await rig.worker("has-old-key").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert all(s.startswith(b"v2:") for s in await signatures(engine, rid))
