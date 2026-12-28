"""Workflow statistics: SQL aggregates, project isolation, windows."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from tests.api.test_human_input_e2e import publish
from tests.api.test_runs_api import cfg  # noqa: F401
from tests.api.test_tools_api import H, P


def S(world, wid):
    return f"/api/v1/projects/{P(world)}/workflows/{wid}/stats"


async def seed_run(engine, world, wid, status, *, secs=None, tokens=0, cost="0", incomplete=False, age_days=0):
    rid = str(uuid.uuid4())
    started = datetime.now(UTC) - timedelta(days=age_days)
    async with engine.begin() as c:
        v = (await c.execute(text("select published_version_id from workflows where id=:w"), {"w": wid})).scalar_one()
        await c.execute(
            text("""insert into runs (id, project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, status, instruction, inputs,
                budget, config_snapshot, config_snapshot_sha256, started_at, finished_at, created_at)
                values (:i, :p, :w, :v, :u, 'user', :s, 'x', '{}', '{}', '{}', 'h', :st, :fin, :st)"""),
            {
                "i": rid,
                "p": P(world),
                "w": wid,
                "v": v,
                "u": world.ids["users"]["quinn"],
                "s": status,
                "st": started,
                "fin": started + timedelta(seconds=secs) if secs is not None else None,
            },
        )
        if tokens or cost != "0" or incomplete:
            await c.execute(
                text("insert into budget_usage (run_id, scope_key, tokens, cost, usage_incomplete) values (:r,'run',:t,:c,:u)"),
                {"r": rid, "t": tokens, "c": cost, "u": incomplete},
            )
    return rid


async def test_stats_aggregate_in_sql_and_exclude_other_workflows(client, issuer, world, cfg, engine):
    w1, w2 = await publish(client, issuer, world), await publish(client, issuer, world)
    for st, secs, tok, cost in (
        ("completed", 10, 100, "0.5"),
        ("completed", 30, 300, "1.5"),
        ("failed", 20, 50, "0.25"),
        ("cancelled", None, 0, "0"),
    ):
        await seed_run(engine, world, w1, st, secs=secs, tokens=tok, cost=cost)
    await seed_run(engine, world, w1, "running", tokens=7, cost="0.01", incomplete=True)
    await seed_run(engine, world, w2, "completed", secs=99, tokens=999, cost="9")  # a different workflow
    r = await client.get(S(world, w1), headers=H(issuer, world, "alice"))  # viewer has workflow:read
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["totalRuns"] == 5 and d["byStatus"] == {"completed": 2, "failed": 1, "cancelled": 1, "running": 1}
    assert d["successRate"] == 0.5  # 2 of 4 TERMINAL runs (running excluded)
    assert (
        d["durationSeconds"]["runsMeasured"] == 3
        and d["durationSeconds"]["p50"] == 20
        and 28 <= d["durationSeconds"]["p95"] <= 30
    )
    assert (d["tokens"], d["runsWithIncompleteUsage"]) == (457, 1)
    assert float(d["cost"]) == 2.26


async def test_stats_empty_window_and_filters(client, issuer, world, cfg, engine):
    w = await publish(client, issuer, world)
    h = H(issuer, world, "alice")
    empty = (await client.get(S(world, w), headers=h)).json()
    assert (
        empty["totalRuns"] == 0
        and empty["successRate"] is None
        and empty["durationSeconds"]["p50"] is None
        and empty["tokens"] == 0
    )
    await seed_run(engine, world, w, "completed", secs=5, age_days=10)
    await seed_run(engine, world, w, "failed", secs=5, age_days=1)
    now = datetime.now(UTC)
    recent = (await client.get(S(world, w), params={"from": (now - timedelta(days=3)).isoformat()}, headers=h)).json()
    assert recent["byStatus"] == {"failed": 1}
    old = (await client.get(S(world, w), params={"to": (now - timedelta(days=3)).isoformat()}, headers=h)).json()
    assert old["byStatus"] == {"completed": 1}
    assert (
        await client.get(S(world, w), params={"from": now.isoformat(), "to": (now - timedelta(days=1)).isoformat()}, headers=h)
    ).status_code == 422
    assert (await client.get(S(world, w), params={"from": "not-a-date"}, headers=h)).status_code == 422


async def test_stats_permissions_and_isolation(client, issuer, world, cfg):
    w = await publish(client, issuer, world)
    assert (await client.get(S(world, w), headers=H(issuer, world, "assigner"))).status_code == 403  # no workflow:read
    assert (await client.get(S(world, w), headers=H(issuer, world, "bob"))).status_code == 404  # other project
    assert (await client.get(S(world, w))).status_code == 401
    assert (await client.get(S(world, uuid.uuid4()), headers=H(issuer, world, "alice"))).status_code == 404
    other = f"/api/v1/projects/{P(world, 'B')}/workflows/{w}/stats"
    assert (await client.get(other, headers=H(issuer, world, "bob"))).status_code == 404  # A's workflow through B's URL


async def test_window_start_is_inclusive_and_end_exclusive(client, issuer, world, cfg, engine):
    w = await publish(client, issuer, world)
    rid = await seed_run(engine, world, w, "completed", secs=1, age_days=2)
    async with engine.connect() as c:
        at = (await c.execute(text("select created_at from runs where id=:i"), {"i": rid})).scalar_one()
    h = H(issuer, world, "alice")
    assert (await client.get(S(world, w), params={"from": at.isoformat()}, headers=h)).json()[
        "totalRuns"
    ] == 1  # from is inclusive
    assert (await client.get(S(world, w), params={"to": at.isoformat()}, headers=h)).json()["totalRuns"] == 0  # to is exclusive
