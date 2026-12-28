"""Human-in-the-loop tool approvals through the real API + worker + Postgres checkpoints (fake model, fake tool upstream)."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import TOOL_HOST, phase_of
from tests.api.test_runs_api import AG, RUNS, WF, cfg, run_body  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import Rig, events, reserved, rig, run_row  # noqa: F401
from tests.fakes.chat_client import Turn

SECRET_ARG = "sk-VERY-SECRET-ARG"


async def approval_workflow(client, issuer, world, cfg_id, *, effect="external", name="notify"):
    h = H(issuer, world, "quinn")
    tool_name = f"{name}-{uuid.uuid4().hex[:4]}"
    t = (
        await client.post(
            f"/api/v1/projects/{P(world)}/tools",
            json={
                "name": tool_name,
                "target": f"https://{TOOL_HOST}/run",
                "parametersSchema": {"type": "object"},
                "effect": effect,
                "requiresApproval": True,
                "timeoutSeconds": 5,
                "maxRetries": 0,
            },
            headers=h,
        )
    ).json()["id"]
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
    assert (await client.put(f"{AG(world)}/{a}/tools/{t}", headers=h)).status_code == 204
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "go",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "go", "type": "agent", "agentId": a, "reads": ["topic"], "writes": ["out"]},
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "go", "to": "end"}],
    }
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid, a, tool_name, t


async def start(client, issuer, world, wid, who="quinn", **kw):
    return await client.post(RUNS(world), json=run_body(wid, **kw), headers=H(issuer, world, who))


async def requests_of(client, issuer, world, rid, who="alice"):
    return (await client.get(f"{RUNS(world)}/{rid}/human-requests", headers=H(issuer, world, who))).json()["items"]


async def decide(client, issuer, world, rid, req_id, decision="approve", who="builder", **kw):
    return await client.post(
        f"{RUNS(world)}/{rid}/approvals/{req_id}", json={"decision": decision, **kw}, headers=H(issuer, world, who)
    )


async def paused_run(client, issuer, world, cfg_id, rig, *, calls=1, effect="external", **kw):
    wid, aid, tool, tid = await approval_workflow(client, issuer, world, cfg_id, effect=effect)
    rig.script(aid, Turn(tool_calls=[(tool, {"to": f"user{i}", "api_key": SECRET_ARG}) for i in range(calls)]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid, **kw)).json()["id"]
    await rig.worker().run_once()
    return rid, aid, tool, tid


# -- pause ---------------------------------------------------------------------------------------------------------------
async def test_an_approval_tool_pauses_the_run_without_holding_anything(client, issuer, world, cfg, rig, engine):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, rig)
    assert (await run_row(engine, rid))[:2] == ("awaiting_approval", None)
    assert rig.tool_hits == [] and rig.clients[aid].calls == 1  # the tool did NOT run
    async with engine.connect() as c:
        job = (await c.execute(text("select status, lease_owner from background_jobs where run_id=:i"), {"i": rid})).first()
        assert tuple(job) == ("succeeded", None)  # no job, lease or task is held while waiting
        assert (await c.execute(text("select lease_owner from runs where id=:i"), {"i": rid})).scalar_one() is None
        assert (
            await c.execute(text("select count(*) from run_checkpoints where run_id=:i and has_pending_requests"), {"i": rid})
        ).scalar_one() >= 1
    items = await requests_of(client, issuer, world, rid)
    assert len(items) == 1 and items[0]["status"] == "pending" and items[0]["tool"] == tool and items[0]["stepKey"] == "go"
    assert items[0]["arguments"] == {"to": "user0", "api_key": "***"}  # approver sees args, secrets masked
    assert SECRET_ARG not in str(items) and SECRET_ARG not in str(await events(engine, rid))
    assert [t for t, _, _ in await events(engine, rid)][-2:] == ["approval.requested", "run.awaiting_approval"]
    assert await reserved(engine, rid) == 0


# -- approve / reject ----------------------------------------------------------------------------------------------------
async def test_approval_resumes_in_a_fresh_worker_and_the_tool_runs_exactly_once(client, issuer, world, cfg, rig, engine):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    r = await decide(client, issuer, world, rid, req, reason="looks fine")
    assert r.status_code == 200 and r.json() == {"status": "approved", "runResumed": True}
    assert (await run_row(engine, rid))[0] == "queued"
    await rig.worker("w2").run_once()  # a different worker process picks it up
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert len(rig.tool_hits) == 1 and rig.clients[aid].calls == 2
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()["output"]
    assert out == {"out": "DONE"}
    async with engine.connect() as c:
        assert [
            r[0] for r in (await c.execute(text("select status from tool_invocations where run_id=:i"), {"i": rid})).all()
        ] == ["succeeded"]
        acts = {
            r[0]
            for r in (
                await c.execute(text("select action from audit_logs where target_id=:i or details->>'run_id'=:i"), {"i": rid})
            ).all()
        }
        assert {"run.approval_approve", "tool.invoke"} <= acts
        d = (
            await c.execute(
                text("select decided_by is not null, decided_via, decision->>'reason' from human_requests where run_id=:i"),
                {"i": rid},
            )
        ).first()
        assert tuple(d) == (True, "user", "looks fine")
    journal = await events(engine, rid)
    types = [t for t, _, _ in journal]
    assert "approval.approved" in types and "run.resumed" in types and types[-1] == "run.completed"
    calls = [(t, k, d) for t, k, d in journal if t.startswith("tool.")]  # the screens list the call and its values
    assert [(t, k, d["tool"]) for t, k, d in calls] == [("tool.started", "go", tool), ("tool.completed", "go", tool)]
    assert calls[0][2]["arguments"] == {"to": "user0", "api_key": "***"} and calls[1][2]["result"]
    assert calls[0][2]["toolCallId"] == calls[1][2]["toolCallId"] and SECRET_ARG not in str(journal)


async def test_rejection_means_the_tool_never_runs_but_the_run_continues(client, issuer, world, cfg, rig, engine):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req, "reject", reason="no")).json() == {
        "status": "rejected",
        "runResumed": True,
    }
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and rig.tool_hits == []
    assert rig.clients[aid].calls == 2
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tool_invocations where run_id=:i"), {"i": rid})).scalar_one() == 0


async def test_approval_does_not_bypass_the_gate_permissions_are_rechecked_at_call_time(client, issuer, world, cfg, rig, engine):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    async with engine.begin() as c:  # the run's initiator loses tool:execute while it waits
        await c.execute(
            text(
                "delete from project_member_roles where project_id=:p and membership_id = "
                "(select id from project_memberships where project_id=:p and user_id=:u)"
            ),
            {"p": P(world), "u": world.ids["users"]["quinn"]},
        )
        await c.execute(
            text(
                "insert into project_member_roles (membership_id, role_id, project_id) select m.id, r.id, :p from "
                "project_memberships m, roles r where m.project_id=:p and m.user_id=:u and r.name='project_viewer' and r.built_in"
            ),
            {"p": P(world), "u": world.ids["users"]["quinn"]},
        )
    assert (await decide(client, issuer, world, rid, req)).status_code == 200
    await rig.worker("w2").run_once()
    assert rig.tool_hits == []  # approved, but the gate still refused the call
    assert (await run_row(engine, rid))[:2] == ("failed", "tool.denied.permission")
    async with engine.connect() as c:
        assert [
            tuple(r)
            for r in (await c.execute(text("select status, error_code from tool_invocations where run_id=:i"), {"i": rid})).all()
        ] == [("failed", "tool.denied.permission")]
        assert (
            await c.execute(text("select count(*) from audit_logs where details->>'run_id'=:i and outcome='denied'"), {"i": rid})
        ).scalar_one() == 1


# -- rules ---------------------------------------------------------------------------------------------------------------
async def test_decisions_are_single_use_and_permission_checked(client, issuer, world, cfg, rig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req, who="alice")).status_code == 403  # viewer
    assert (await decide(client, issuer, world, rid, req, who="bob")).status_code == 404  # other project
    assert (await decide(client, issuer, world, rid, str(uuid.uuid4()))).status_code == 404
    assert (await decide(client, issuer, world, rid, req, "maybe")).status_code == 422
    assert (await decide(client, issuer, world, rid, req)).status_code == 200
    again = await decide(client, issuer, world, rid, req, "reject")
    assert again.status_code == 409 and "request.not_pending" in again.text
    assert (await client.get(f"{RUNS(world)}/{rid}/human-requests", headers=H(issuer, world, "bob"))).status_code == 404


async def test_all_pending_requests_must_be_decided_and_the_last_one_resumes_exactly_once(
    client, issuer, world, cfg, rig, engine
):
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, rig, calls=2)
    reqs = [r["id"] for r in await requests_of(client, issuer, world, rid)]
    assert len(reqs) == 2
    res = await asyncio.gather(*[decide(client, issuer, world, rid, q) for q in reqs])
    assert sorted(r.json()["runResumed"] for r in res) == [False, True]  # exactly one resumer
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from background_jobs where run_id=:i and kind='run.resume'"), {"i": rid})
        ).scalar_one() == 1
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and len(rig.tool_hits) == 2


async def test_first_of_two_decisions_keeps_the_run_paused(client, issuer, world, cfg, rig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, rig, calls=2)
    reqs = [r["id"] for r in await requests_of(client, issuer, world, rid)]
    assert (await decide(client, issuer, world, rid, reqs[0])).json()["runResumed"] is False
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    assert await rig.worker("w2").run_once() is False  # nothing to run yet


async def test_cancelling_a_waiting_run_cancels_its_pending_requests(client, issuer, world, cfg, rig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, rig)
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).json() == {"status": "cancelled"}
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["cancelled"]
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req)).status_code == 409


# -- approve-all policy --------------------------------------------------------------------------------------------------
async def test_approve_all_policy_auto_approves_with_a_full_audit_trail(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(tool_calls=[(tool, {"to": "x"})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid, approvalPolicy={"mode": "approve_all"})).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None) and len(rig.tool_hits) == 1  # one worker pass, no human
    item = (await requests_of(client, issuer, world, rid))[0]
    assert item["status"] == "approved" and item["decidedVia"] == "approve_all" and item["decidedBy"] is None
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from audit_logs where target_id=:i and action='run.approval_auto'"), {"i": rid})
        ).scalar_one() == 1
    assert "approval.auto_approved" in [t for t, _, _ in await events(engine, rid)]


async def test_destructive_tools_are_never_auto_approved(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg, effect="destructive")
    rig.script(aid, Turn(tool_calls=[(tool, {})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid, approvalPolicy={"mode": "approve_all"})).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and rig.tool_hits == []
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "pending"


async def test_only_run_approvers_can_start_an_approve_all_run_and_the_policy_is_validated(
    client, issuer, world, cfg, rig, engine
):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:  # a user who may run but not approve
        # about the approve permission, not about which roles see the workflow
        await c.execute(
            text(
                "update project_phases set role_restricted = false where id in (select phase_id from project_phase_workflows where workflow_id = :w)"
            ),
            {"w": wid},
        )
        rid_ = str(uuid.uuid4())
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i, :n, :n, 'project')"),
            {"i": rid_, "n": f"tst-{uuid.uuid4().hex[:6]}"},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r, 'project', id, 'project' "
                "from permissions where code = any(:c)"
            ),
            {"r": rid_, "c": ["run:create", "run:read", "workflow:execute"]},
        )
        await c.execute(
            text(
                "update project_member_roles set role_id=:r where project_id=:p and membership_id = (select id from "
                "project_memberships where project_id=:p and user_id=:u)"
            ),
            {"r": rid_, "p": P(world), "u": world.ids["users"]["target"]},
        )
    assert (await start(client, issuer, world, wid, who="target", approvalPolicy={"mode": "approve_all"})).status_code == 403
    assert (await start(client, issuer, world, wid, who="target", approvalPolicy={"mode": "ask"})).status_code == 202
    for bad in ({"mode": "whatever"}, {"mode": "ask", "extra": 1}, {}):
        assert (await start(client, issuer, world, wid, approvalPolicy=bad)).status_code == 422, bad


# -- approve all, chosen while the run waits ------------------------------------------------------------------------------
async def test_approve_all_on_a_waiting_run_covers_the_waiting_and_every_later_tool_call(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(
        aid,
        Turn(tool_calls=[(tool, {"to": "a"}), (tool, {"to": "b"})]),
        Turn(tool_calls=[(tool, {"to": "c"})]),
        Turn(text="DONE"),
    )
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    first, second = [r["id"] for r in await requests_of(client, issuer, world, rid)]
    r = await decide(client, issuer, world, rid, first, approveAllForRun=True)
    assert r.status_code == 200
    assert r.json() == {"status": "approved", "runResumed": True, "approvedRequestIds": [first, second]}
    await rig.worker("w2").run_once()  # the later call does not pause the run again
    assert (await run_row(engine, rid))[:2] == ("completed", None) and len(rig.tool_hits) == 3
    items = await requests_of(client, issuer, world, rid)
    assert [(i["status"], i["decidedVia"], i["decidedBy"] is not None) for i in items] == [
        ("approved", "user", True),
        ("approved", "approve_all", True),  # approved by the person's click
        ("approved", "approve_all", False),  # approved later by the worker, under the policy
    ]
    async with engine.connect() as c:
        actions = [r[0] for r in (await c.execute(text("select action from audit_logs where target_id=:i"), {"i": rid})).all()]
    assert actions.count("run.approval_approve") == 2 and actions.count("run.approval_auto") == 1


async def test_approve_all_on_a_waiting_run_still_asks_for_destructive_tools(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg, effect="destructive")
    rig.script(aid, Turn(tool_calls=[(tool, {}), (tool, {})]), Turn(tool_calls=[(tool, {})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    first, second = [r["id"] for r in await requests_of(client, issuer, world, rid)]
    r = await decide(client, issuer, world, rid, first, approveAllForRun=True)
    assert r.json() == {"status": "approved", "runResumed": False, "approvedRequestIds": [first]}
    assert (await decide(client, issuer, world, rid, second)).json()["runResumed"] is True
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and len(rig.tool_hits) == 2
    assert (await requests_of(client, issuer, world, rid))[-1]["status"] == "pending"


async def test_approve_all_does_not_answer_a_question_that_is_waiting(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(tool_calls=[(tool, {}), ("ask_human", {"question": "Which one?"})]), Turn(text="DONE"))
    rid = (await start(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    items = await requests_of(client, issuer, world, rid)
    approval = next(i["id"] for i in items if i["kind"] == "approval")
    r = await decide(client, issuer, world, rid, approval, approveAllForRun=True)
    assert r.json() == {"status": "approved", "runResumed": False, "approvedRequestIds": [approval]}
    assert [i["status"] for i in await requests_of(client, issuer, world, rid) if i["kind"] == "input"] == ["pending"]
    assert (await run_row(engine, rid))[0] == "awaiting_approval"


async def test_approve_all_needs_an_approval_and_the_permission_to_approve(client, issuer, world, cfg, rig, engine):
    rid, *_ = await paused_run(client, issuer, world, cfg, rig, calls=2)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req, "reject", approveAllForRun=True)).status_code == 422
    assert (await decide(client, issuer, world, rid, req, who="alice", approveAllForRun=True)).status_code == 403
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["pending", "pending"]
    async with engine.connect() as c:
        policy = (await c.execute(text("select approval_policy from runs where id=:i"), {"i": rid})).scalar_one()
    assert policy == {"mode": "ask"}


# -- gaps found by mutation checks ---------------------------------------------------------------------------------------
async def test_a_stale_resume_job_does_not_run_anything_while_a_decision_is_still_missing(
    client, issuer, world, cfg, rig, engine
):
    rid, aid, *_ = await paused_run(client, issuer, world, cfg, rig)
    async with engine.begin() as c:  # e.g. a re-delivered job: run flips to queued with the request still pending
        await c.execute(text("update runs set status='queued' where id=:i"), {"i": rid})
        await c.execute(
            text(
                "insert into background_jobs (queue, kind, payload, run_id, max_attempts) values ('runs', 'run.resume', '{}', :i, 3)"
            ),
            {"i": rid},
        )
    await rig.worker("w2").run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval" and rig.tool_hits == [] and rig.clients[aid].calls == 1
    assert [r["status"] for r in await requests_of(client, issuer, world, rid)] == ["pending"]


class FakeEvent:
    def __init__(self, request_id, kind="function_approval_request", name="whatever"):
        from types import SimpleNamespace

        call = SimpleNamespace(name=name, arguments={"x": 1})
        self.request_id, self.source_executor_id = request_id, "go.agent.0"
        self.data = SimpleNamespace(type=kind, function_call=call, to_function_approval_response=lambda ok: ("resp", ok))


async def executor_and_run(client, issuer, world, cfg, rig, engine):
    rid, aid, tool, _ = await paused_run(client, issuer, world, cfg, rig)
    ex = rig.worker().__dict__["_x"]
    async with engine.connect() as c:
        run = dict(
            (await c.execute(text("select id, project_id, workflow_id, workflow_version_id from runs where id=:i"), {"i": rid}))
            .mappings()
            .first()
        )
        definition = (
            await c.execute(text("select definition from workflow_versions where id=:v"), {"v": run["workflow_version_id"]})
        ).scalar_one()
    return ex, run, definition, rid, aid, tool


async def test_unsupported_request_types_fail_closed_with_a_stable_code(client, issuer, world, cfg, rig, engine):
    from nexus.maf.workflow import RunTerminatedError

    ex, run, definition, *_ = await executor_and_run(client, issuer, world, cfg, rig, engine)
    with pytest.raises(RunTerminatedError) as e:
        await ex._triage(run, [FakeEvent("r-x", kind="user_input_request")], definition, {}, {"mode": "ask"})  # noqa: SLF001
    assert e.value.failure_code == "hitl.unsupported_request"


async def test_triaging_the_same_request_twice_records_it_once(client, issuer, world, cfg, rig, engine):
    ex, run, definition, rid, aid, tool = await executor_and_run(client, issuer, world, cfg, rig, engine)
    ev = FakeEvent("maf-req-1", name=tool)
    for _ in range(2):  # worker crashed after recording and re-ran the step
        await ex._triage(run, [ev], definition, {}, {"mode": "ask"})  # noqa: SLF001
    async with engine.connect() as c:
        assert (
            await c.execute(
                text("select count(*) from human_requests where run_id=:i and maf_request_id='maf-req-1'"), {"i": rid}
            )
        ).scalar_one() == 1
        assert (
            await c.execute(text("select count(*) from run_events where run_id=:i and type='approval.requested'"), {"i": rid})
        ).scalar_one() == 2  # 1 real + 1 fake


async def test_a_cancel_that_arrives_while_pausing_wins_over_the_pause(client, issuer, world, cfg, rig, engine):
    ex, run, *_ = await executor_and_run(client, issuer, world, cfg, rig, engine)
    rid = run["id"]
    async with engine.begin() as c:
        await c.execute(text("update runs set status='cancelling', cancel_requested_at=now() where id=:i"), {"i": rid})
    await ex._finalize_waiting(run, 1)  # noqa: SLF001
    assert (await run_row(engine, rid))[0] == "cancelled"


async def test_forced_interleaving_of_the_last_two_decisions_still_resumes_exactly_once(
    client, issuer, world, cfg, rig, engine, monkeypatch
):
    """Without the run-row lock both deciders would each see the other's request still pending and nobody would resume the run."""
    from nexus.application import human_request_service as hs

    rid, *_ = await paused_run(client, issuer, world, cfg, rig, calls=2)
    reqs = [r["id"] for r in await requests_of(client, issuer, world, rid)]
    barrier = asyncio.Barrier(2)
    real = hs.run_service.append_event

    async def synced(*a, **k):
        out = await real(*a, **k)
        try:
            await asyncio.wait_for(barrier.wait(), 0.7)  # tolerant: a lock-holder keeps the other away, so one just times out
        except (TimeoutError, asyncio.BrokenBarrierError):
            pass
        return out

    monkeypatch.setattr(hs.run_service, "append_event", synced)
    res = await asyncio.gather(*[decide(client, issuer, world, rid, q) for q in reqs])
    assert sorted(r.json()["runResumed"] for r in res) == [False, True]
    assert (await run_row(engine, rid))[0] == "queued"
