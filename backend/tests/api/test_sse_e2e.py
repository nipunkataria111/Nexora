"""Server-sent events of a run: ordered, resumable, bounded, authorised."""

import asyncio
import json

from tests.api.test_human_input_e2e import answer, asked
from tests.api.test_runs_api import RUNS, cfg  # noqa: F401
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401


def app_of(client):
    return client._transport.app


def tune(client, **kw):
    app = app_of(client)
    app.state.settings = app.state.settings.model_copy(update=kw)


def parse(body: str):
    out = []
    for block in body.split("\n\n"):
        f = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line and not line.startswith(":"))
        if f.get("event") and f["event"] != "end" or "id" in f:
            out.append((int(f["id"]), f["event"], json.loads(f["data"])))
    return out


async def finished(client, issuer, world, rig):
    rid, req = await asked(client, issuer, world, rig)
    await answer(client, issuer, world, rid, req["id"], "eu")
    await rig.worker("w2").run_once()
    return rid


async def test_stream_of_a_finished_run_replays_every_event_in_order_then_ends(client, issuer, world, cfg, rig, engine):
    rid = await finished(client, issuer, world, rig)
    r = await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "alice"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    got = parse(r.text)
    listed = (await client.get(f"{RUNS(world)}/{rid}/events", headers=H(issuer, world, "alice"))).json()["items"]
    assert [(g[0], g[1]) for g in got] == [(i["seq"], i["type"]) for i in listed] and len(got) >= 5
    assert [g[0] for g in got] == sorted(g[0] for g in got)
    assert got[-1][1] == "run.completed" and r.text.rstrip().endswith("event: end\ndata: {}")
    assert app_of(client).state.sse_open == 0  # the slot is released


async def test_resume_with_last_event_id_and_after_seq(client, issuer, world, cfg, rig, engine):
    rid = await finished(client, issuer, world, rig)
    allev = parse((await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "alice"))).text)
    mid = allev[2][0]
    h = {**H(issuer, world, "alice"), "Last-Event-ID": str(mid)}
    assert [g[0] for g in parse((await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=h)).text)] == [
        g[0] for g in allev if g[0] > mid
    ]
    q = (await client.get(f"{RUNS(world)}/{rid}/events/stream?afterSeq={mid}", headers=H(issuer, world, "alice"))).text
    assert [g[0] for g in parse(q)] == [g[0] for g in allev if g[0] > mid]


async def test_live_stream_sees_events_that_happen_while_it_is_open(client, issuer, world, cfg, rig, engine):
    tune(client, sse_poll_seconds=0.05)
    rid, req = await asked(client, issuer, world, rig)  # paused, awaiting an answer
    task = asyncio.create_task(client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "alice")))
    await asyncio.sleep(0.4)
    assert not task.done()  # still open: the run is waiting
    await answer(client, issuer, world, rid, req["id"], "us")
    await rig.worker("w2").run_once()
    r = await asyncio.wait_for(task, 5)
    types = [g[1] for g in parse(r.text)]
    assert types[-1] == "run.completed" and "input.provided" in types and "run.resumed" in types
    assert len(types) == len({g[0] for g in parse(r.text)})  # no event delivered twice


async def test_stream_is_time_bounded_and_authorised_and_capped(client, issuer, world, cfg, rig, engine):
    rid, _ = await asked(client, issuer, world, rig)
    tune(client, sse_poll_seconds=0.05, sse_max_seconds=0.3)
    r = await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "alice"))
    assert r.status_code == 200 and "event: end" not in r.text and "input.requested" in r.text  # ended by the deadline
    assert (await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "bob"))).status_code == 404
    tune(client, sse_max_streams=0)
    r = await client.get(f"{RUNS(world)}/{rid}/events/stream", headers=H(issuer, world, "alice"))
    assert r.status_code == 429
    assert app_of(client).state.sse_open == 0
