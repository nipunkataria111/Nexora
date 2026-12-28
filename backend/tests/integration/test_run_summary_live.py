"""Run summaries against the real database: scheduling with the run's ending, claiming exactly once, the model call (fake model),
what is stored, and that nothing here ever changes the run. Needs the DATABASE_* settings of a throw-away database."""

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from nexus.application import run_summary_service as svc
from nexus.application.tracing import NOOP_TRACER
from nexus.core.config import get_settings
from nexus.domain.config_resolution import ResolvedConfig
from nexus.maf.run_summary import RunSummarizer
from nexus.worker import queue as q
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.integration.db_helpers import make_engine, temp_run

AGENT = str(uuid.uuid4())
CFG = str(uuid.uuid4())
FINAL = "Supplier B is recommended: 4.10 per unit and delivery within a week."


class Clients:
    def __init__(self, client):
        self.client = client

    async def prepare(self, specs, state):
        return lambda spec: self.client


async def trace_args(run):
    return {"run_id": str(run["id"]), "name": "t", "metadata": {}, "user_id": None, "tags": []}


@pytest.fixture
async def env():
    eng = make_engine()
    async with temp_run(eng) as run_id:
        resolved = ResolvedConfig(CFG, "test-model", Decimal(0), 1000, 100_000, Decimal(10), 5, 5, 32_000, provider="ollama")
        definition = {
            "steps": [{"key": "s1", "type": "agent", "agentId": AGENT, "name": "Research"}, {"key": "end", "type": "terminal"}]
        }
        snapshot = {
            "agents": {AGENT: {"name": "Analyst", "instructions": "Compare suppliers.", "config": resolved.to_snapshot()}}
        }
        async with eng.begin() as c:
            version = str(uuid.uuid4())  # versions are immutable: the run is pointed at one that has the definition
            await c.execute(
                text(
                    "insert into workflow_versions (id, workflow_id, project_id, version, definition, definition_sha256) "
                    "select :v, workflow_id, project_id, 2, cast(:d as jsonb), repeat('b', 64) from runs where id = :r"
                ),
                {"v": version, "d": json.dumps(definition), "r": run_id},
            )
            await c.execute(text("update runs set workflow_version_id = :v where id = :r"), {"v": version, "r": run_id})
            await c.execute(
                text(
                    "update runs set instruction = 'Compare three suppliers', status = 'completed', config_snapshot = cast(:s as jsonb) where id = :r"
                ),
                {"s": json.dumps(snapshot), "r": run_id},
            )
            for seq, (kind, step, data) in enumerate(
                [
                    ("step.started", "s1", {}),
                    ("step.completed", "s1", {"output": "Raw notes: B cheapest."}),
                    ("run.completed", None, {"output": FINAL}),
                ],
                1,
            ):
                await c.execute(
                    text(
                        "insert into run_events (run_id, seq, project_id, type, step_key, data) select :r, :s, project_id, :t, :k, cast(:d as jsonb) from runs where id = :r"
                    ),
                    {"r": run_id, "s": seq, "t": kind, "k": step, "d": json.dumps(data)},
                )
            await c.execute(text("update runs set last_event_seq = 3 where id = :r"), {"r": run_id})
        yield eng, uuid.UUID(run_id)
    await eng.dispose()


async def schedule(eng, run_id, seq=3, status="completed"):
    async with eng.begin() as c:
        project = (await c.execute(text("select project_id from runs where id = :r"), {"r": run_id})).scalar_one()
        await svc.schedule(c, run_id, project, status, seq, queue="runs-summary-test", max_attempts=3)


async def row(eng, run_id):
    async with eng.connect() as c:
        return (await c.execute(text("select * from run_summaries where run_id = :r"), {"r": run_id})).mappings().first()


async def jobs(eng, run_id):
    async with eng.connect() as c:
        return (
            await c.execute(
                text("select count(*) from background_jobs where run_id = :r and kind = 'run.summarize'"), {"r": run_id}
            )
        ).scalar_one()


def summarizer(eng, client):
    return RunSummarizer(eng, get_settings(), Clients(client), NOOP_TRACER, trace_args)


def job(run_id):
    return q.Job(uuid.uuid4(), svc.JOB_KIND, run_id, 1, 3)


async def test_ending_schedules_one_summary_and_one_job_even_when_repeated(env):
    eng, run_id = env
    await schedule(eng, run_id)
    await schedule(eng, run_id)  # the same ending reported again
    assert (await row(eng, run_id))["status"] == "pending" and await jobs(eng, run_id) == 1


async def test_summary_is_written_from_the_runs_own_facts_and_stored(env):
    eng, run_id = env
    await schedule(eng, run_id)
    client = FakeChatClient([Turn(text="You compared three suppliers; B came out cheapest.", input_tokens=900, output_tokens=40)])
    await summarizer(eng, client).summarize(job(run_id))
    r = await row(eng, run_id)
    assert (
        r["status"] == "succeeded"
        and r["summary"].startswith("You compared")
        and (r["input_tokens"], r["output_tokens"]) == (900, 40)
    )
    sent = "\n".join(m.text for m in client.seen_messages[0])
    assert "Compare three suppliers" in sent and "Analyst" in sent and "Raw notes: B cheapest." in sent and FINAL in sent
    async with eng.connect() as c:
        assert (
            await c.execute(
                text("select count(*) from llm_call_usage where run_id = :r and agent_id = :a"),
                {"r": run_id, "a": uuid.UUID(int=0)},
            )
        ).scalar_one() == 1
        assert (await c.execute(text("select status from runs where id = :r"), {"r": run_id})).scalar_one() == "completed"
        assert (
            await c.execute(text("select count(*) from run_events where run_id = :r"), {"r": run_id})
        ).scalar_one() == 3  # journal untouched


async def test_a_redelivered_event_never_writes_a_second_summary(env):
    eng, run_id = env
    await schedule(eng, run_id)
    client = FakeChatClient([Turn(text="First.")])
    await summarizer(eng, client).summarize(job(run_id))
    await summarizer(eng, client).summarize(job(run_id))  # another job for the same ending
    assert client.calls == 1 and (await row(eng, run_id))["summary"] == "First."


async def test_a_failing_model_leaves_an_unavailable_summary_and_the_run_untouched(env):
    eng, run_id = env

    class Broken(FakeChatClient):
        def _inner_get_response(self, **k):
            raise RuntimeError("provider said: key sk-secret is bad")

    await schedule(eng, run_id)
    await summarizer(eng, Broken([])).summarize(job(run_id))
    r = await row(eng, run_id)
    assert r["status"] == "failed" and r["summary"] is None and "sk-secret" not in (r["error_code"] or "")
    async with eng.connect() as c:
        assert (await svc.read(c, r["project_id"], run_id, stale_seconds=900))["status"] == "failed"
        assert (await c.execute(text("select status from runs where id = :r"), {"r": run_id})).scalar_one() == "completed"


async def test_a_run_that_ends_again_gets_a_new_summary(env):
    eng, run_id = env
    await schedule(eng, run_id, seq=3, status="failed")
    await summarizer(eng, FakeChatClient([Turn(text="It stopped early.")])).summarize(job(run_id))
    await schedule(eng, run_id, seq=9, status="completed")  # resumed and finished
    r = await row(eng, run_id)
    assert r["status"] == "pending" and r["summary"] is None and r["source_seq"] == 9


async def test_a_summary_stuck_in_progress_reads_as_unavailable(env):
    eng, run_id = env
    await schedule(eng, run_id)
    async with eng.begin() as c:
        await c.execute(text("update run_summaries set updated_at = now() - interval '1 hour' where run_id = :r"), {"r": run_id})
    async with eng.connect() as c:
        project = (await c.execute(text("select project_id from runs where id = :r"), {"r": run_id})).scalar_one()
        assert (await svc.read(c, project, run_id, stale_seconds=900))["status"] == "failed"
        assert await svc.read(c, uuid.uuid4(), run_id, stale_seconds=900) is None  # another project sees nothing


async def test_the_workers_ending_of_a_run_schedules_the_summary_and_the_worker_writes_it(env):
    """The real path: RunExecutor ends the run (one transaction), WorkerService claims the `run.summarize` job and runs it."""
    from nexus.infrastructure.egress import EgressPolicy
    from nexus.infrastructure.secrets.stores import InMemorySecretStore
    from nexus.worker.executor import RunExecutor
    from nexus.worker.service import WorkerService

    eng, run_id = env
    s = get_settings().model_copy(update={"worker_queue": "runs-summary-test", "worker_poll_seconds": 0.1})
    client = FakeChatClient([Turn(text="Written by the worker.")])
    executor = RunExecutor(eng, s, InMemorySecretStore(), EgressPolicy.from_settings(s), Clients(client), "test-worker")
    async with eng.begin() as c:
        project = (await c.execute(text("select project_id from runs where id = :r"), {"r": run_id})).scalar_one()
        await c.execute(text("delete from run_events where run_id = :r and type = 'run.completed'"), {"r": run_id})
        await c.execute(text("update runs set status = 'running', last_event_seq = 2 where id = :r"), {"r": run_id})
        assert await executor._finish_row(c, run_id, project, "completed", None, "run.completed", {"output": FINAL})
    assert (await row(eng, run_id))["status"] == "pending" and await jobs(eng, run_id) == 1  # committed with the ending
    service = WorkerService(eng, s, executor)
    assert await service.run_once(housekeeping=False)
    r = await row(eng, run_id)
    assert r["status"] == "succeeded" and r["summary"] == "Written by the worker." and r["source_seq"] == 3
    async with eng.connect() as c:
        assert (
            await c.execute(
                text("select status from background_jobs where run_id = :r and kind = 'run.summarize'"), {"r": run_id}
            )
        ).scalar_one() == "succeeded"
        assert (await c.execute(text("select status from runs where id = :r"), {"r": run_id})).scalar_one() == "completed"
