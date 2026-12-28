"""S-9: cancellation and hangs with Anthropic through the real worker. The upstream accepts the request and never answers."""

import asyncio

import httpx
import pytest
from sqlalchemy import text

from nexus.infrastructure.egress import EgressPolicy
from tests.api.test_anthropic_e2e import message
from tests.api.test_provider_e2e import LLM, Net, Stack, store_key
from tests.api.test_runs_api import RUNS, active_workflow, cfg, submit  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import events, reserved, run_row


class HangingNet(Net):
    """The provider takes the request and then never answers. Records that the in-flight request was cancelled (torn down)."""

    def __init__(self, total_timeout=3.0):
        super().__init__()
        self.started = asyncio.Event()
        self.torn_down = False
        self.total = total_timeout

    async def handle(self, req):  # async handler: MockTransport awaits it
        if req.headers["host"] == LLM:
            self.llm.append(req)
            self.started.set()
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                self.torn_down = True
                raise
        return httpx.Response(200, text="tool-says-hi")

    def egress(self):
        async def public(h, p):
            return ["93.184.216.34"]

        from tests.api.conftest import TOOL_HOST

        return EgressPolicy(
            allowed_hosts=[LLM, TOOL_HOST],
            resolver=public,
            max_response_bytes=100_000,
            connect_timeout=1,
            total_timeout=self.total,
            transport=httpx.MockTransport(self.handle),
        )


@pytest.fixture
async def hang(engine, cfg):
    async with engine.begin() as c:
        await c.execute(
            text("update llm_configurations set provider='anthropic', base_url=:u where id=:c"), {"u": f"https://{LLM}", "c": cfg}
        )
    await store_key(engine, cfg)
    return Stack(engine, HangingNet(), None)


async def test_cancelling_a_run_tears_down_the_in_flight_anthropic_request(client, issuer, world, cfg, hang, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    worker = asyncio.create_task(hang.worker().run_once())
    await asyncio.wait_for(hang.net.started.wait(), 5)  # the request is now in flight and unanswered
    assert (await run_row(engine, rid))[0] == "running"
    r = await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))
    assert r.status_code in (200, 202)
    await asyncio.wait_for(worker, 5)  # the worker returns promptly: it did not wait for the provider
    assert (await run_row(engine, rid))[:2] == ("cancelled", None)
    assert hang.net.torn_down is True  # the request itself was cancelled all the way down
    assert len(hang.net.llm) == 1  # and nothing was retried
    assert await reserved(engine, rid) == 0
    types = [t for t, _, _ in await events(engine, rid)]
    assert types[-1] == "run.cancelled" and "run.failed" not in types
    async with engine.connect() as c:
        assert (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first() == (
            "succeeded",
            None,
        )


async def test_an_upstream_that_never_answers_fails_the_run_with_llm_timeout_and_no_retry(client, issuer, world, cfg, engine):
    hung = Stack(engine, HangingNet(total_timeout=0.5), None)
    async with engine.begin() as c:
        await c.execute(
            text("update llm_configurations set provider='anthropic', base_url=:u where id=:c"), {"u": f"https://{LLM}", "c": cfg}
        )
    await store_key(engine, cfg)
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await asyncio.wait_for(hung.worker().run_once(), 10)
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.timeout")  # a stable code, not a hang and not an internal error
    assert len(hung.net.llm) == 1 and hung.net.torn_down is True  # one attempt; the stuck request was torn down
    assert await reserved(engine, rid) == 0


async def test_cancelling_before_the_provider_is_ever_called_makes_no_provider_request(client, issuer, world, cfg, hang, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    await asyncio.wait_for(hang.worker().run_once(), 5)
    assert (await run_row(engine, rid))[0] == "cancelled" and hang.net.llm == []


async def test_a_worker_asked_to_stop_hands_an_in_flight_anthropic_run_back(client, issuer, world, cfg, hang, engine):
    """Graceful shutdown mid-request: the job is released (not failed), so another worker continues the run."""
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    worker = asyncio.create_task(hang.worker("w-old").run_once())
    await asyncio.wait_for(hang.net.started.wait(), 5)
    worker.cancel()  # SIGTERM-style: the task is cancelled
    with pytest.raises(asyncio.CancelledError):
        await worker
    assert hang.net.torn_down is True
    async with engine.connect() as c:
        job = (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first()
    assert tuple(job) == ("queued", None)  # handed back, no attempt charged as a failure
    # a healthy replacement worker finishes it
    healthy = Stack(engine, Net(), None)
    healthy.net.llm_responder = lambda req: httpx.Response(200, json=message("RECOVERED"))
    await healthy.worker("w-new").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
