import asyncio
import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import phase_of, stub_capacity
from tests.api.test_tools_api import H, P, mk_tool

RUNS = lambda world, k="A": f"/api/v1/projects/{P(world, k)}/runs"  # noqa: E731
WF = lambda world, k="A": f"/api/v1/projects/{P(world, k)}/workflows"  # noqa: E731
AG = lambda world, k="A": f"/api/v1/projects/{P(world, k)}/agents"  # noqa: E731


@pytest.fixture(autouse=True)
async def cfg(engine, world, monkeypatch):
    """System ceilings + one LLM configuration/model. Always restored, even when a test fails."""
    i = {k: str(uuid.uuid4()) for k in ("sr", "cfg")}
    async with engine.begin() as c:
        await c.execute(
            text(
                "update system_limits set max_temperature=1.5, max_output_tokens=2000, max_run_tokens=100000, max_run_cost=10, "
                "max_turns=20, max_tool_calls=30, max_concurrent_runs=3 where id = 1"
            )
        )
        await c.execute(
            text("insert into secret_refs (id, name, vault_secret_name) values (:sr, :n, 'v')"), {**i, "n": "s" + i["sr"]}
        )
        await c.execute(
            text(
                "insert into llm_configurations (id, name, provider, secret_ref_id) values (:cfg, :n, 'openai_compatible', :sr)"
            ),
            {**i, "n": "tst-llm-" + i["cfg"]},
        )
    stub_capacity(monkeypatch, i["cfg"])
    yield i["cfg"]
    async with engine.begin() as c:
        await c.execute(text("delete from runs where project_id in (select id from projects where name like 'proj-%')"))
        await c.execute(text("delete from workflows where project_id in (select id from projects where name like 'proj-%')"))
        await c.execute(
            text("update agents set llm_configuration_id = null, model_id = null where llm_configuration_id = :cfg"), i
        )
        await c.execute(text("delete from agents where project_id in (select id from projects where name like 'proj-%')"))
        await c.execute(text("delete from llm_configurations where id = :cfg"), i)
        await c.execute(text("delete from secret_refs where id = :sr"), i)
        await c.execute(
            text(
                "update system_limits set max_temperature=null, max_output_tokens=null, max_run_tokens=null, max_run_cost=null, "
                "max_turns=null, max_tool_calls=null, max_concurrent_runs=null where id = 1"
            )
        )


async def active_workflow(client, issuer, world, cfg, *, budget=None, inputs=None, project="A", who="quinn"):
    h = H(issuer, world, who)
    a = await client.post(
        AG(world, project),
        json={
            "name": f"ag-{uuid.uuid4().hex[:6]}",
            "instructions": "ORIGINAL-INSTRUCTIONS",
            "llmConfigurationId": cfg,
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
    assert a.status_code == 201, a.text
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world, project),
        "entryStepKey": "go",
        "inputDefinitions": inputs or {"topic": {"type": "string", "required": True}},
        "steps": [
            {
                "key": "go",
                "type": "agent",
                "agentId": a.json()["id"],
                "reads": ["topic"] if not inputs else [],
                "writes": ["out"],
            },
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "go", "to": "end"}],
    }
    if budget:
        body["budget"] = budget
    w = await client.post(WF(world, project), json=body, headers=h)
    assert w.status_code == 201, w.text
    wid = w.json()["id"]
    assert (await client.post(f"{WF(world, project)}/{wid}/publish", headers=h)).status_code == 201
    assert (await client.post(f"{WF(world, project)}/{wid}/activate", headers=h)).status_code == 200
    return wid, a.json()["id"]


def run_body(wid, **kw):
    return {"workflowId": wid, "instruction": "write about it", "inputs": {"topic": "cats"}, **kw}


async def submit(client, issuer, world, wid, who="quinn", key=None, **kw):
    h = {**H(issuer, world, who), **({"Idempotency-Key": key} if key else {})}
    return await client.post(RUNS(world), json=run_body(wid, **kw), headers=h)


def codes(r):
    return {e["code"] for e in r.json().get("errors", [])}


# -- submission ----------------------------------------------------------------------------------------------------------
async def test_submit_enqueues_and_stores_an_immutable_secret_free_snapshot(client, issuer, world, cfg, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg, budget={"maxTurns": 5})
    r = await submit(client, issuer, world, wid, budget={"maxTokens": 40000})
    assert r.status_code == 202, r.text
    j = r.json()
    assert j["status"] == "queued" and r.headers["Location"].endswith(j["id"]) and j["workflowVersion"] == 1
    assert j["budget"] == {
        "max_tokens": "40000",
        "max_cost": "10",
        "max_turns": "5",
        "max_tool_calls": "30",
    }  # narrowed, else ceilings
    async with engine.connect() as c:
        row = (
            await c.execute(text("select config_snapshot, config_snapshot_sha256 from runs where id=:i"), {"i": j["id"]})
        ).first()
        snap = row[0]
        assert snap["workflow"]["version"] == 1 and snap["agents"][aid]["instructions"] == "ORIGINAL-INSTRUCTIONS"
        assert snap["agents"][aid]["config"]["model_id"] == "m1" and len(row[1]) == 64
        assert "secret" not in str(snap).lower() and "api_key" not in str(snap).lower()
        job = (
            await c.execute(text("select queue, kind, status, max_attempts from background_jobs where run_id=:i"), {"i": j["id"]})
        ).first()
        assert tuple(job) == ("runs", "run.execute", "queued", 3)
        ev = (await c.execute(text("select seq, type from run_events where run_id=:i"), {"i": j["id"]})).all()
        assert [tuple(e) for e in ev] == [(1, "run.created")]
        assert (
            await c.execute(text("select count(*) from outbox_events where aggregate_id=:i"), {"i": j["id"]})
        ).scalar_one() == 1
        assert (
            await c.execute(text("select count(*) from audit_logs where target_id=:i and action='run.create'"), {"i": j["id"]})
        ).scalar_one() == 1
    # later edits to the agent never change the stored snapshot
    h = {**H(issuer, world, "quinn"), "If-Match": '"1"'}
    assert (await client.patch(f"{AG(world)}/{aid}", json={"instructions": "CHANGED"}, headers=h)).status_code == 200
    async with engine.connect() as c:
        assert (
            await c.execute(
                text("select config_snapshot->'agents'->:a->>'instructions' from runs where id=:i"), {"a": aid, "i": j["id"]}
            )
        ).scalar_one() == "ORIGINAL-INSTRUCTIONS"


async def test_idempotency_key_replays_the_same_run_and_rejects_a_different_request(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    a = await submit(client, issuer, world, wid, key="k-1")
    b = await submit(client, issuer, world, wid, key="k-1")
    assert (
        a.status_code == 202
        and b.status_code == 200
        and b.headers["Idempotency-Replayed"] == "true"
        and a.json()["id"] == b.json()["id"]
    )
    c = await submit(client, issuer, world, wid, key="k-1", instruction="something else")
    assert c.status_code == 409 and "idempotency" in c.text
    async with engine.connect() as cn:
        assert (await cn.execute(text("select count(*) from runs where idempotency_key='k-1'"))).scalar_one() == 1
        assert (
            await cn.execute(text("select count(*) from background_jobs where run_id=:i"), {"i": a.json()["id"]})
        ).scalar_one() == 1


async def test_concurrent_identical_submissions_create_exactly_one_run(client, issuer, world, cfg):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    res = await asyncio.gather(*[submit(client, issuer, world, wid, key="race") for _ in range(6)])
    assert sorted(r.status_code for r in res) == [200] * 5 + [202] and len({r.json()["id"] for r in res}) == 1


@pytest.mark.parametrize(
    "kw,expect",
    [
        ({"inputs": {}}, "required"),
        ({"inputs": {"topic": 5}}, "type"),
        ({"inputs": {"topic": "x", "extra": 1}}, "declared"),
        ({"instruction": "  "}, "instruction"),
    ],
)
async def test_input_validation(client, issuer, world, cfg, kw, expect):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    r = await submit(client, issuer, world, wid, **kw)
    assert r.status_code == 422 and expect in r.text


async def test_budget_can_only_narrow(client, issuer, world, cfg):
    wid, _ = await active_workflow(client, issuer, world, cfg, budget={"maxTurns": 5})
    for bad in (
        {"maxTurns": 6},
        {"maxTokens": 100001},
        {"maxCost": "10.5"},
        {"maxToolCalls": 0},
        {"bananas": 1},
        {"maxTurns": True},
    ):
        r = await submit(client, issuer, world, wid, budget=bad)
        assert r.status_code == 422, bad
    assert (await submit(client, issuer, world, wid, budget={"maxTurns": 5})).status_code == 202


async def test_only_active_published_workflows_can_run(client, issuer, world, cfg):
    h = H(issuer, world, "quinn")
    wid, _ = await active_workflow(client, issuer, world, cfg)
    assert (await client.post(f"{WF(world)}/{wid}/pause", headers=h)).status_code == 200
    assert (await submit(client, issuer, world, wid)).status_code == 409
    assert (await submit(client, issuer, world, str(uuid.uuid4()))).status_code == 404


async def test_a_workflow_of_another_project_is_not_found(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)  # lives in project A
    async with engine.begin() as c:  # builder also works in project B
        mid = str(uuid.uuid4())
        await c.execute(
            text("insert into project_memberships (id, project_id, user_id, status) values (:m, :p, :u, 'active')"),
            {"m": mid, "p": P(world, "B"), "u": world.ids["users"]["builder"]},
        )
        await c.execute(
            text(
                "insert into project_member_roles (membership_id, role_id, project_id) select :m, id, :p from roles "
                "where name = 'project_builder' and built_in"
            ),
            {"m": mid, "p": P(world, "B")},
        )
    r = await client.post(RUNS(world, "B"), json=run_body(wid), headers=H(issuer, world, "builder"))
    assert r.status_code == 404


async def test_missing_ceilings_fail_closed_with_every_issue(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_turns = null, max_concurrent_runs = null where id = 1"))
    r = await submit(client, issuer, world, wid)
    assert r.status_code == 422 and "config.ceiling_missing" in codes(r)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from runs where workflow_id=:w"), {"w": wid})).scalar_one() == 0


async def test_permissions(client, issuer, world, cfg):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    assert (await submit(client, issuer, world, wid, who="alice")).status_code == 403  # viewer
    assert (await submit(client, issuer, world, wid, who="bob")).status_code == 404  # other project
    assert (await submit(client, issuer, world, wid, who="builder")).status_code == 202  # run:create + workflow:execute


async def test_concurrency_limit_is_enforced_even_under_a_race(client, issuer, world, cfg):
    wid, _ = await active_workflow(client, issuer, world, cfg)  # limit is 3
    res = await asyncio.gather(*[submit(client, issuer, world, wid) for _ in range(8)])
    assert sorted(r.status_code for r in res) == [202] * 3 + [409] * 5
    assert all("run.concurrency_limit" in r.text for r in res if r.status_code == 409)


# -- reads ---------------------------------------------------------------------------------------------------------------
async def test_get_list_events_and_isolation(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    ids = [(await submit(client, issuer, world, wid)).json()["id"] for _ in range(3)]
    h = H(issuer, world, "alice")  # viewer can read
    one = await client.get(f"{RUNS(world)}/{ids[0]}", headers=h)
    assert one.status_code == 200 and one.json()["usage"] == {
        "tokens": 0,
        "cost": "0",
        "turns": 0,
        "toolCalls": 0,
        "usageIncomplete": False,
    }
    p1 = (await client.get(f"{RUNS(world)}?limit=2", headers=h)).json()
    p2 = (await client.get(f"{RUNS(world)}?limit=2&cursor={p1['page']['nextCursor']}", headers=h)).json()
    assert {i["id"] for i in p1["items"] + p2["items"]} == set(ids) and p2["page"]["nextCursor"] is None
    assert len((await client.get(f"{RUNS(world)}?status=completed", headers=h)).json()["items"]) == 0
    assert len((await client.get(f"{RUNS(world)}?workflowId={wid}", headers=h)).json()["items"]) == 3
    ev = (await client.get(f"{RUNS(world)}/{ids[0]}/events", headers=h)).json()
    assert [e["type"] for e in ev["items"]] == ["run.created"] and ev["nextAfterSeq"] == 1
    assert (await client.get(f"{RUNS(world)}/{ids[0]}/events?afterSeq=1", headers=h)).json()["items"] == []
    assert (await client.get(f"{RUNS(world)}/{ids[0]}/events?types=nope", headers=h)).json()["items"] == []
    for path in ("", "/events"):
        assert (await client.get(f"{RUNS(world)}/{ids[0]}{path}", headers=H(issuer, world, "bob"))).status_code == 404
        assert (
            await client.get(f"{RUNS(world, 'B')}/{ids[0]}{path}", headers=H(issuer, world, "bob"))
        ).status_code == 404  # foreign id
    async with engine.begin() as c:
        await c.execute(text("update runs set status='completed' where id=:i"), {"i": ids[0]})
        await c.execute(
            text(
                "insert into run_events (run_id, seq, project_id, type, data) select id, 2, project_id, 'run.completed', "
                "cast(:d as jsonb) from runs where id=:i"
            ),
            {"i": ids[0], "d": '{"output": {"out": "RESULT"}}'},
        )
    assert (await client.get(f"{RUNS(world)}/{ids[0]}", headers=h)).json()["output"] == {"out": "RESULT"}


# -- cancel --------------------------------------------------------------------------------------------------------------
async def test_cancel_queued_run_finalises_immediately_and_cancels_the_job(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    r = await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))
    assert r.status_code == 202 and r.json() == {"status": "cancelled"}
    async with engine.connect() as c:
        assert (await c.execute(text("select status from background_jobs where run_id=:i"), {"i": rid})).scalar_one() == "failed"
        assert (await c.execute(text("select status, finished_at is not null from runs where id=:i"), {"i": rid})).first() == (
            "cancelled",
            True,
        )
    again = await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))
    assert again.status_code == 409 and "run.terminal" in again.text


async def test_cancel_running_run_requests_cancellation_idempotently(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await c.execute(text("update runs set status='running' where id=:i"), {"i": rid})
    h = H(issuer, world, "quinn")
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=h)).json() == {"status": "cancelling"}
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=h)).json() == {"status": "cancelling"}
    async with engine.connect() as c:
        assert (
            await c.execute(text("select status, cancel_requested_at is not null from runs where id=:i"), {"i": rid})
        ).first() == ("cancelling", True)
        assert (
            await c.execute(text("select count(*) from run_events where run_id=:i and type='run.cancel_requested'"), {"i": rid})
        ).scalar_one() == 1


async def test_cancelling_someone_elses_run_needs_cancel_any(client, issuer, world, cfg):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid, who="builder")).json()["id"]
    assert (
        await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "alice"))
    ).status_code == 403  # viewer: no run:cancel
    other = (await submit(client, issuer, world, wid, who="quinn")).json()["id"]
    assert (await client.post(f"{RUNS(world)}/{other}/cancel", headers=H(issuer, world, "builder"))).status_code == 403
    assert (
        await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))
    ).status_code == 202  # project_admin has cancel_any
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "bob"))).status_code == 404


# -- resume --------------------------------------------------------------------------------------------------------------
async def failed_run(client, issuer, world, cfg, engine, *, checkpoint=True, invocation=None):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    async with engine.begin() as c:
        await c.execute(
            text("update runs set status='failed', failure_code='tool.timeout', finished_at=now() where id=:i"), {"i": rid}
        )
        await c.execute(text("update background_jobs set status='failed' where run_id=:i"), {"i": rid})
        if checkpoint:
            await c.execute(
                text(
                    "insert into run_checkpoints (checkpoint_id, run_id, workflow_name, graph_signature_hash, iteration_count, "
                    "payload, payload_hmac, size_bytes) values (:c, :i, 'w', 'h', 1, '\\x00', '\\x00', 1)"
                ),
                {"c": f"cp-{rid}", "i": rid},
            )
    if invocation:
        tool = (await mk_tool(client, issuer, world, isIdempotent=invocation == "idempotent")).json()["id"]
        async with engine.begin() as c:
            pid = P(world)
            await c.execute(
                text(
                    "insert into tool_invocations (run_id, project_id, tool_id, tool_name, call_id, status) "
                    "values (:i, :p, :t, 't', 'c1', 'indeterminate')"
                ),
                {"i": rid, "p": pid, "t": tool},
            )
    return rid


async def test_resume_rules(client, issuer, world, cfg, engine):
    h = H(issuer, world, "quinn")
    no_cp = await failed_run(client, issuer, world, cfg, engine, checkpoint=False)
    r = await client.post(f"{RUNS(world)}/{no_cp}/resume", headers=h)
    assert r.status_code == 409 and "run.no_checkpoint" in r.text
    ok = await failed_run(client, issuer, world, cfg, engine)
    assert (await client.post(f"{RUNS(world)}/{ok}/resume", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.post(f"{RUNS(world)}/{ok}/resume", headers=h)).json() == {"status": "queued"}
    async with engine.connect() as c:
        assert (await c.execute(text("select status, failure_code from runs where id=:i"), {"i": ok})).first() == ("queued", None)
        assert (
            await c.execute(text("select kind, status from background_jobs where run_id=:i and kind='run.resume'"), {"i": ok})
        ).first() == ("run.resume", "queued")
    again = await client.post(f"{RUNS(world)}/{ok}/resume", headers=h)
    assert again.status_code == 409 and "run.not_resumable" in again.text


async def test_resume_refuses_unknown_side_effects_unless_acknowledged(client, issuer, world, cfg, engine):
    h = H(issuer, world, "quinn")
    rid = await failed_run(client, issuer, world, cfg, engine, invocation="non-idempotent")
    r = await client.post(f"{RUNS(world)}/{rid}/resume", headers=h)
    assert r.status_code == 409 and "run.side_effect_indeterminate" in r.text
    ok = await client.post(f"{RUNS(world)}/{rid}/resume", json={"acknowledgeSideEffects": True}, headers=h)
    assert ok.status_code == 202
    async with engine.connect() as c:
        d = (
            await c.execute(text("select details::text from audit_logs where target_id=:i and action='run.resume'"), {"i": rid})
        ).scalar_one()
    assert '"acknowledged_side_effects": true' in d
    safe = await failed_run(client, issuer, world, cfg, engine, invocation="idempotent")
    assert (
        await client.post(f"{RUNS(world)}/{safe}/resume", headers=h)
    ).status_code == 202  # idempotent: no acknowledgement needed


# -- gaps found by mutation checks ---------------------------------------------------------------------------------------
async def _custom_role(engine, world, who, codes_):
    """Give `who` (a project A member) ONLY the listed project permissions."""
    rid = str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i, :n, :n, 'project')"),
            {"i": rid, "n": f"tst-{uuid.uuid4().hex[:6]}"},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r, 'project', id, "
                "'project' from permissions where code = any(:c)"
            ),
            {"r": rid, "c": list(codes_)},
        )
        await c.execute(
            text(
                "update project_member_roles set role_id = :r where project_id = :p and membership_id = "
                "(select id from project_memberships where project_id = :p and user_id = :u)"
            ),
            {"r": rid, "p": P(world), "u": world.ids["users"]["target"] if who == "target" else world.ids["users"][who]},
        )


async def test_run_create_alone_is_not_enough_workflow_execute_is_also_required(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    await _custom_role(engine, world, "target", ["run:create", "run:read", "workflow:read"])
    r = await submit(client, issuer, world, wid, who="target")
    assert r.status_code == 403 and "workflow:execute" in r.text


async def test_cancel_and_resume_need_their_own_permissions_even_for_your_own_run(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    await _custom_role(engine, world, "target", ["run:create", "run:read", "workflow:execute"])
    async with engine.begin() as c:  # about run permissions, not about which roles see the workflow
        await c.execute(
            text(
                "update project_phases set role_restricted = false where id in (select phase_id from project_phase_workflows where workflow_id = :w)"
            ),
            {"w": wid},
        )
    mine = (await submit(client, issuer, world, wid, who="target")).json()["id"]
    h = H(issuer, world, "target")
    assert (await client.post(f"{RUNS(world)}/{mine}/cancel", headers=h)).status_code == 403
    assert (await client.post(f"{RUNS(world)}/{mine}/resume", headers=h)).status_code == 403


async def test_each_missing_budget_ceiling_is_reported_on_its_own(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    for column, field in (
        ("max_turns", "budget.maxTurns"),
        ("max_run_tokens", "budget.maxTokens"),
        ("max_run_cost", "budget.maxCost"),
        ("max_tool_calls", "budget.maxToolCalls"),
    ):
        async with engine.begin() as c:
            await c.execute(text(f"update system_limits set {column} = null where id = 1"))  # noqa: S608
        r = await submit(client, issuer, world, wid)
        assert r.status_code == 422 and any(
            e["code"] == "config.ceiling_missing" and e["loc"] == [field] for e in r.json()["errors"]
        ), column
        async with engine.begin() as c:
            await c.execute(
                text(
                    "update system_limits set max_turns=20, max_run_tokens=100000, max_run_cost=10, max_tool_calls=30 where id = 1"
                )
            )
    assert (await submit(client, issuer, world, wid)).status_code == 202
