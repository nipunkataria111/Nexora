"""N-29 (project creation) and N-27 (inactive / archived projects) through the real API, worker and Postgres."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from nexus.application import project_guard, project_service
from nexus.core.errors import ConflictError
from tests.api.conftest import TOOL_HOST, phase_of
from tests.api.test_human_input_e2e import answer, asked, publish
from tests.api.test_members_api import M, role_id, uid
from tests.api.test_runs_api import RUNS, WF, cfg, run_body  # noqa: F401
from tests.api.test_sse_e2e import tune
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import rig, run_row  # noqa: F401
from tests.api.test_workflow_stats_api import seed_run

PROJECTS = "/api/v1/projects"


def ADM(pid):
    return f"/api/v1/admin/projects/{pid}/status"


async def set_status(client, issuer, world, status, who="sysadm", pid=None):
    return await client.put(ADM(pid or P(world)), json={"status": status}, headers=H(issuer, world, who))


async def current(engine, world):
    async with engine.connect() as c:
        return (await c.execute(text("select status from projects where id=:p"), {"p": P(world)})).scalar_one()


def code(r):
    return r.json().get("detail", "") if r.headers.get("content-type", "").startswith("application/problem") else r.text


# ====================================================== pure rules =====================================================
def test_the_status_matrix():
    v = project_guard.verdict
    assert [v(s, "execute") for s in ("active", "inactive", "archived")] == [None, "project.inactive", "project.archived"]
    assert [v(s, "content") for s in ("active", "inactive", "archived")] == [None, None, "project.archived"]


# ============================================================ N-29 =====================================================
async def test_only_a_system_administrator_creates_projects(client, issuer, world, engine):
    ok = await client.post(PROJECTS, json={"name": f"n29-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, "sysadm"))
    assert ok.status_code == 201
    for who in ("alice", "quinn", "useradm", "roleman", "builder"):  # viewer, PROJECT admin, user admin, role manager
        r = await client.post(PROJECTS, json={"name": f"n29-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, who))
        assert r.status_code == 403, who
    assert (await client.post(PROJECTS, json={"name": "x"})).status_code == 401


async def test_holding_project_create_through_a_custom_role_is_not_enough(client, issuer, world, engine):
    """The decision is 'system administrators', not 'whoever has the permission': the built-in role is required."""
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text(
                    "insert into roles (name, normalized_name, scope) values ('tst-creator','tst-creator','system') returning id"
                )
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'system',id,'system' "
                "from permissions where code='project:create'"
            ),
            {"r": rid},
        )
        await c.execute(
            text("insert into system_role_assignments (user_id, role_id) values (:u,:r)"), {"u": uid(world, "carol"), "r": rid}
        )
    r = await client.post(PROJECTS, json={"name": f"n29-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, "carol"))
    assert r.status_code == 403
    async with engine.connect() as c:  # and the refusal is audited
        assert (
            await c.execute(
                text("select count(*) from audit_logs where action='authz.denied' and actor_user_id=:u"),
                {"u": uid(world, "carol")},
            )
        ).scalar_one() == 1


async def _counts(engine, user):
    out = []
    async with engine.connect() as c:
        for q in (
            "select count(*) from projects where created_by=:u",
            "select count(*) from project_memberships where user_id=:u and added_by=:u",
            "select count(*) from project_member_roles where assigned_by=:u",
        ):
            out.append((await c.execute(text(q), {"u": user})).scalar_one())
    return tuple(out)


async def test_creation_is_atomic_when_the_role_grant_fails(client, issuer, world, engine, monkeypatch):
    before = await _counts(engine, uid(world, "sysadm"))
    real = project_service.text

    def sabotage(sql, *a, **k):
        if "insert into project_member_roles" in str(sql):
            raise RuntimeError("injected failure after the project and membership rows were written")
        return real(sql, *a, **k)

    monkeypatch.setattr(project_service, "text", sabotage)
    with pytest.raises(RuntimeError):  # the ASGI transport re-raises server errors
        await client.post(PROJECTS, json={"name": f"n29-rb-{uuid.uuid4().hex[:6]}"}, headers=H(issuer, world, "sysadm"))
    monkeypatch.undo()
    assert await _counts(engine, uid(world, "sysadm")) == before  # project, membership and role grant: ALL rolled back


async def test_creation_is_atomic_when_the_audit_write_fails(client, issuer, world, engine, monkeypatch):
    from nexus.application import audit_service

    before = await _counts(engine, uid(world, "sysadm"))

    async def boom(*a, **k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(audit_service, "record", boom)
    with pytest.raises(RuntimeError):
        await client.post(PROJECTS, json={"name": f"n29-au-{uuid.uuid4().hex[:6]}"}, headers=H(issuer, world, "sysadm"))
    monkeypatch.undo()
    assert await _counts(engine, uid(world, "sysadm")) == before


async def test_the_creator_is_the_first_project_admin_and_system_admin_is_not_a_project_admin(client, issuer, world, engine):
    pid = (await client.post(PROJECTS, json={"name": f"n29-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, "sysadm"))).json()[
        "id"
    ]
    mine = await client.get(f"{PROJECTS}/{pid}/members", headers=H(issuer, world, "sysadm"))
    assert [(m["userId"], [r["name"] for r in m["roles"]]) for m in mine.json()["items"]] == [
        (uid(world, "sysadm"), ["project_admin"])
    ]
    assert (
        await client.get(f"{PROJECTS}/{pid}", headers=H(issuer, world, "sysadm2"))
    ).status_code == 200  # another system admin reaches it (N-58) without being a member
    assert (await client.get(f"{PROJECTS}/{pid}/members", headers=H(issuer, world, "useradm"))).status_code == 404


# ====================================================== who may change status ==========================================
async def test_only_a_system_administrator_may_reactivate_or_restore(client, issuer, world, engine):
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    for who in (
        "quinn",
        "alice",
        "useradm",
        "roleman",
        "bob",
        "carol",
    ):  # project admin, viewer, user admin, role manager, others
        r = await set_status(client, issuer, world, "active", who=who)
        assert r.status_code in (403, 404), who
    assert await current(engine, world) == "inactive"
    # the PROJECT admin cannot do it through PATCH either
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))).headers["etag"]
    r = await client.patch(
        f"{PROJECTS}/{P(world)}", json={"status": "active"}, headers={**H(issuer, world, "quinn"), "If-Match": ver}
    )
    assert r.status_code == 403 and "project.restore_requires_system_admin" in r.text
    assert await current(engine, world) == "inactive"
    assert (await set_status(client, issuer, world, "active")).status_code == 200
    assert await current(engine, world) == "active"
    assert (await set_status(client, issuer, world, "bogus")).status_code == 422
    assert (await set_status(client, issuer, world, "active", pid=str(uuid.uuid4()))).status_code == 404
    assert (await client.put(ADM(P(world)), json={"status": "active"})).status_code == 401


async def test_a_project_admin_may_only_restrict(client, issuer, world, engine):
    h = lambda ver: {**H(issuer, world, "quinn"), "If-Match": ver}  # noqa: E731
    ver = lambda: client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))  # noqa: E731
    r = await client.patch(f"{PROJECTS}/{P(world)}", json={"status": "inactive"}, headers=h((await ver()).headers["etag"]))
    assert r.status_code == 200 and r.json()["status"] == "inactive"
    r = await client.patch(f"{PROJECTS}/{P(world)}", json={"status": "archived"}, headers=h((await ver()).headers["etag"]))
    assert r.status_code == 200 and r.json()["status"] == "archived"
    r = await client.patch(f"{PROJECTS}/{P(world)}", json={"status": "inactive"}, headers=h((await ver()).headers["etag"]))
    assert r.status_code == 409 and "project.archived" in r.text
    async with engine.connect() as c:
        rows = (
            await c.execute(
                text("select details from audit_logs where action='project.status_change' and project_id=:p order by id"),
                {"p": P(world)},
            )
        ).all()
    assert [(d[0]["from"], d[0]["to"], d[0]["by"]) for d in rows] == [
        ("active", "inactive", "project_admin"),
        ("inactive", "archived", "project_admin"),
    ]


# ===================================================== N-27 inactive ===================================================
async def test_inactive_project_is_readable(client, issuer, world, cfg, engine, rig):
    rid, req = await asked(client, issuer, world, rig)  # a paused run exists (history + pending request)
    seeded = await seed_run(engine, world, await publish(client, issuer, world), "completed", secs=3)
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    tune(client, sse_poll_seconds=0.05, sse_max_seconds=0.3)  # the stream of a paused run stays open until its deadline
    a = H(issuer, world, "alice")
    for url in (
        f"{PROJECTS}/{P(world)}",
        f"{PROJECTS}/{P(world)}/members",
        f"{PROJECTS}/{P(world)}/runs",
        f"{PROJECTS}/{P(world)}/runs/{rid}",
        f"{PROJECTS}/{P(world)}/runs/{seeded}",
        f"{PROJECTS}/{P(world)}/runs/{rid}/events",
        f"{PROJECTS}/{P(world)}/runs/{rid}/human-requests",
        f"{PROJECTS}/{P(world)}/workflows",
        f"{PROJECTS}/{P(world)}/agents",
        f"{PROJECTS}/{P(world)}/members/{uid(world, 'quinn')}/roles",
        f"{PROJECTS}/{P(world)}/runs/{rid}/events/stream",
    ):
        r = await client.get(url, headers=a)
        assert r.status_code == 200, (url, r.status_code)
    listed = (await client.get(PROJECTS, headers=a)).json()["items"]
    assert [p["id"] for p in listed] == [P(world)]  # inactive projects stay in the normal listing


async def test_inactive_project_refuses_metadata_membership_and_execution(client, issuer, world, cfg, engine, rig):
    wid = await publish(client, issuer, world)
    rid, req = await asked(client, issuer, world, rig)  # paused, awaiting an answer
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    q = H(issuer, world, "quinn")
    viewer = await role_id(engine, "project_viewer")
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=q)).headers["etag"]
    refused = {
        "metadata": await client.patch(f"{PROJECTS}/{P(world)}", json={"description": "x"}, headers={**q, "If-Match": ver}),
        "member add": await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer]}, headers=q),
        "member put": await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": [viewer]}, headers=q),
        "member remove": await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=q),
        "role assign": await client.put(
            f"{M(world)}/{uid(world, 'alice')}/roles/{await role_id(engine, 'project_builder')}", headers=q
        ),
        "role remove": await client.delete(f"{M(world)}/{uid(world, 'alice')}/roles/{viewer}", headers=q),
        "submit": await client.post(RUNS(world), json=run_body(wid), headers=q),
        "answer": await answer(client, issuer, world, rid, req["id"], "eu", who="builder"),
        "resume": await client.post(f"{RUNS(world)}/{rid}/resume", json={"acknowledgeSideEffects": True}, headers=q),
    }
    for name, r in refused.items():
        assert r.status_code == 409 and "project.inactive" in r.text, (name, r.status_code, r.text)
    async with engine.connect() as c:  # nothing changed behind the refusals
        assert (
            await c.execute(text("select count(*) from project_memberships where project_id=:p"), {"p": P(world)})
        ).scalar_one() == 7
        assert (await c.execute(text("select count(*) from runs where project_id=:p"), {"p": P(world)})).scalar_one() == 1
        assert (await c.execute(text("select description from projects where id=:p"), {"p": P(world)})).scalar_one() == ""
    assert (await run_row(engine, rid))[0] == "awaiting_approval"


async def test_inactive_project_still_allows_content_preparation_and_cancelling(client, issuer, world, cfg, engine, rig):
    rid, _ = await asked(client, issuer, world, rig)
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    q = H(issuer, world, "quinn")
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "end",
        "inputDefinitions": {},
        "steps": [{"key": "end", "type": "terminal", "reads": []}],
        "edges": [],
    }
    assert (await client.post(WF(world), json=body, headers=q)).status_code == 201  # content may be prepared
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=q)).status_code in (
        200,
        202,
    )  # and a stuck run can be cancelled
    assert (await run_row(engine, rid))[0] == "cancelled"


async def test_reactivation_restores_everything(client, issuer, world, cfg, engine, rig):
    wid = await publish(client, issuer, world)
    q = H(issuer, world, "quinn")
    await set_status(client, issuer, world, "inactive")
    assert (await client.post(RUNS(world), json=run_body(wid), headers=q)).status_code == 409
    assert (await set_status(client, issuer, world, "active")).status_code == 200
    assert (await client.post(RUNS(world), json=run_body(wid), headers=q)).status_code == 202
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=q)).headers["etag"]
    assert (
        await client.patch(f"{PROJECTS}/{P(world)}", json={"description": "back"}, headers={**q, "If-Match": ver})
    ).status_code == 200


async def test_the_worker_refuses_to_start_or_resume_a_run_in_a_project_that_is_not_active(
    client, issuer, world, cfg, engine, rig
):
    rid, req = await asked(client, issuer, world, rig)  # paused awaiting an answer (the worker has run once)
    assert (await answer(client, issuer, world, rid, req["id"], "eu")).status_code == 200  # resume job queued
    wid = await publish(client, issuer, world)
    queued = (await client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn"))).json()[
        "id"
    ]  # queued while active
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200  # ...then the project is deactivated
    for _ in range(3):
        await rig.worker().run_once()
    for r in (queued, rid):
        row = await run_row(engine, r)
        assert row[0] == "failed" and row[1] == "project.not_active", (r, row)
    assert rig.tool_hits == []


# ==================================================== N-27 archived ====================================================
async def test_archived_project_is_a_read_only_historical_record(client, issuer, world, cfg, engine, rig):
    wid = await publish(client, issuer, world)
    done = await seed_run(engine, world, wid, "completed", secs=2)
    async with engine.connect() as c:
        before = {
            t: (await c.execute(text(f"select count(*) from {t} where project_id=:p"), {"p": P(world)})).scalar_one()  # noqa: S608
            for t in ("runs", "workflows", "project_memberships", "run_events")
        }
    assert (await set_status(client, issuer, world, "archived")).status_code == 200
    a = H(issuer, world, "alice")
    for url in (
        f"{PROJECTS}/{P(world)}",
        f"{PROJECTS}/{P(world)}/members",
        f"{PROJECTS}/{P(world)}/runs",
        f"{PROJECTS}/{P(world)}/runs/{done}",
        f"{PROJECTS}/{P(world)}/runs/{done}/events",
        f"{PROJECTS}/{P(world)}/workflows",
        f"{PROJECTS}/{P(world)}/workflows/{wid}",
        f"{PROJECTS}/{P(world)}/workflows/{wid}/stats",
        f"{PROJECTS}/{P(world)}/agents",
    ):
        assert (await client.get(url, headers=a)).status_code == 200, url
    assert done in [r["id"] for r in (await client.get(f"{PROJECTS}/{P(world)}/runs", headers=a)).json()["items"]]
    async with engine.connect() as c:  # nothing is ever physically deleted
        after = {
            t: (await c.execute(text(f"select count(*) from {t} where project_id=:p"), {"p": P(world)})).scalar_one()
            for t in before
        }  # noqa: S608
        assert (
            await c.execute(text("select deleted_at is null from projects where id=:p"), {"p": P(world)})
        ).scalar_one() is True
    assert after == before


async def test_archived_project_refuses_every_modification(client, issuer, world, cfg, engine):
    wid = await publish(client, issuer, world)
    assert (await set_status(client, issuer, world, "archived")).status_code == 200
    q = H(issuer, world, "quinn")
    viewer, builder = await role_id(engine, "project_viewer"), await role_id(engine, "project_builder")
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=q)).headers["etag"]
    wbody = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "end",
        "inputDefinitions": {},
        "steps": [{"key": "end", "type": "terminal", "reads": []}],
        "edges": [],
    }
    A, T, S = f"{PROJECTS}/{P(world)}/agents", f"{PROJECTS}/{P(world)}/tools", f"{PROJECTS}/{P(world)}/secret-refs"
    refused = {
        "patch": await client.patch(f"{PROJECTS}/{P(world)}", json={"description": "x"}, headers={**q, "If-Match": ver}),
        "delete project": await client.delete(f"{PROJECTS}/{P(world)}", headers={**q, "If-Match": ver}),
        "member add": await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer]}, headers=q),
        "member put": await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": []}, headers=q),
        "member remove": await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=q),
        "role assign": await client.put(f"{M(world)}/{uid(world, 'alice')}/roles/{builder}", headers=q),
        "role remove": await client.delete(f"{M(world)}/{uid(world, 'alice')}/roles/{viewer}", headers=q),
        "submit": await client.post(RUNS(world), json=run_body(wid), headers=q),
        "workflow create": await client.post(WF(world), json=wbody, headers=q),
        "workflow publish": await client.post(f"{WF(world)}/{wid}/publish", json={}, headers=q),
        "workflow pause": await client.post(f"{WF(world)}/{wid}/pause", headers=q),
        "workflow activate": await client.post(f"{WF(world)}/{wid}/activate", headers=q),
        "workflow duplicate": await client.post(
            f"{WF(world)}/{wid}/duplicate", json={"name": "dup-x", "phaseId": phase_of(world)}, headers=q
        ),
        "workflow delete": await client.delete(f"{WF(world)}/{wid}", headers=q),
        "agent create": await client.post(A, json={"name": "a1", "instructions": "x"}, headers=q),
        "tool create": await client.post(
            T,
            json={
                "name": "t1",
                "target": f"https://{TOOL_HOST}/run",
                "parametersSchema": {"type": "object"},
                "effect": "external",
                "requiresApproval": True,
                "timeoutSeconds": 5,
                "maxRetries": 0,
            },
            headers=q,
        ),
        "secret ref create": await client.post(S, json={"name": "s1", "value": "v"}, headers=q),
    }
    for name, r in refused.items():
        assert r.status_code == 409 and "project.archived" in r.text, (name, r.status_code, r.text[:200])


async def test_archived_projects_leave_the_normal_listing_but_stay_reachable(client, issuer, world):
    a = H(issuer, world, "alice")
    assert [p["id"] for p in (await client.get(PROJECTS, headers=a)).json()["items"]] == [P(world)]
    await set_status(client, issuer, world, "archived")
    assert (await client.get(PROJECTS, headers=a)).json()["items"] == []
    arch = (await client.get(f"{PROJECTS}?status=archived", headers=a)).json()["items"]
    assert [p["id"] for p in arch] == [P(world)] and arch[0]["status"] == "archived"
    assert (await client.get(f"{PROJECTS}/{P(world)}", headers=a)).status_code == 200
    assert (await client.get(PROJECTS, headers=H(issuer, world, "bob"))).json()["items"][0]["id"] == P(
        world, "B"
    )  # others unaffected


async def test_restoring_an_archived_project_needs_a_system_administrator_and_then_everything_works(
    client, issuer, world, cfg, engine
):
    wid = await publish(client, issuer, world)
    await set_status(client, issuer, world, "archived")
    q = H(issuer, world, "quinn")
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=q)).headers["etag"]
    r = await client.patch(f"{PROJECTS}/{P(world)}", json={"status": "active"}, headers={**q, "If-Match": ver})
    assert r.status_code == 409  # archived: PATCH refused outright
    assert (await set_status(client, issuer, world, "active", who="quinn")).status_code == 403
    assert (await set_status(client, issuer, world, "active", who="useradm")).status_code == 403
    assert await current(engine, world) == "archived"
    assert (await set_status(client, issuer, world, "active")).status_code == 200  # system administrator
    assert (await client.post(RUNS(world), json=run_body(wid), headers=q)).status_code == 202
    assert (await set_status(client, issuer, world, "archived", pid=P(world))).status_code in (200, 409)  # (a run is now queued)


async def test_archiving_is_refused_while_runs_are_in_progress(client, issuer, world, cfg, engine):
    wid = await publish(client, issuer, world)
    await client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn"))  # queued
    for r in (await set_status(client, issuer, world, "archived"),):
        assert r.status_code == 409 and "project.has_active_runs" in r.text
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))).headers["etag"]
    r = await client.patch(
        f"{PROJECTS}/{P(world)}", json={"status": "archived"}, headers={**H(issuer, world, "quinn"), "If-Match": ver}
    )
    assert r.status_code == 409 and "project.has_active_runs" in r.text
    assert await current(engine, world) == "active"
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200  # deactivating is allowed


# ======================================================= concurrency ===================================================
async def test_a_status_change_waits_for_an_in_flight_submission_and_vice_versa(client, issuer, world, cfg, engine):
    """Deterministic lock ordering. (1) A transaction that has passed the guard holds the project row SHARED: a status change
    must wait for it. (2) A status change in progress holds the row: a guarded operation must wait, then see the NEW status."""
    pid = uuid.UUID(P(world))
    # (1) guard first, status change second
    holder = await engine.connect()
    await project_guard.assert_writable(holder, pid, project_guard.EXECUTE)  # share lock, transaction still open
    async with engine.connect() as c2:
        task = asyncio.create_task(
            project_service.change_status(c2, actor=uuid.UUID(uid(world, "sysadm")), project_id=pid, new_status="inactive")
        )
        await asyncio.sleep(0.5)
        assert not task.done(), "status change ran while a guarded operation was in flight"
        await holder.commit()
        await asyncio.wait_for(task, 5)
    await holder.close()
    assert await current(engine, world) == "inactive"
    # (2) status change first (active again, held open), guarded operation second
    await set_status(client, issuer, world, "active")
    changer = await engine.connect()
    await changer.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"runs:{pid}"})
    await changer.execute(text("update projects set status='inactive' where id=:p"), {"p": pid})  # uncommitted
    async with engine.connect() as c3:
        guarded = asyncio.create_task(project_guard.assert_writable(c3, pid, project_guard.EXECUTE))
        await asyncio.sleep(0.5)
        assert not guarded.done(), "guarded operation ran while a status change was in progress"
        await changer.commit()
        with pytest.raises(ConflictError, match="project.inactive"):  # ...and it sees the committed status
            await asyncio.wait_for(guarded, 5)
    await changer.close()


async def test_submission_racing_deactivation_never_leaves_a_run_in_an_inactive_project_unaccounted(
    client, issuer, world, cfg, engine
):
    wid = await publish(client, issuer, world)
    barrier = asyncio.Barrier(2)

    async def go(fn):
        await barrier.wait()
        return await fn()

    s, d = await asyncio.gather(
        go(lambda: client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn"))),
        go(lambda: set_status(client, issuer, world, "inactive")),
    )
    assert d.status_code == 200 and await current(engine, world) == "inactive"
    async with engine.connect() as c:
        runs = (await c.execute(text("select count(*) from runs where project_id=:p"), {"p": P(world)})).scalar_one()
    assert (s.status_code, runs) in {(202, 1), (409, 0)}, (
        s.status_code,
        runs,
    )  # accepted before the change, or refused: never both


async def test_concurrent_status_transitions_form_one_consistent_chain(client, issuer, world, engine):
    barrier = asyncio.Barrier(3)

    async def go(st, who):
        await barrier.wait()
        return await set_status(client, issuer, world, st, who=who)

    rs = await asyncio.gather(go("inactive", "sysadm"), go("archived", "sysadm2"), go("inactive", "sysadm"))
    assert all(r.status_code == 200 for r in rs)
    async with engine.connect() as c:
        rows = [
            r[0]
            for r in (
                await c.execute(
                    text("select details from audit_logs where action='project.status_change' and project_id=:p order by id"),
                    {"p": P(world)},
                )
            ).all()
        ]
    chain = "active"  # ordered by the audit sequence id: occurred_at is the TRANSACTION START time, which queued transactions share out of order
    for d in rows:  # every change started where the previous one ended
        assert d["from"] == chain and d["to"] != d["from"], rows
        chain = d["to"]
    assert chain == await current(engine, world)


# ================================================== isolation and escalation ===========================================
async def test_status_changes_never_cross_projects_or_escalate(client, issuer, world, engine):
    await set_status(client, issuer, world, "inactive")
    assert await current(engine, world) == "inactive"
    async with engine.connect() as c:  # project B is untouched
        assert (await c.execute(text("select status from projects where id=:p"), {"p": P(world, "B")})).scalar_one() == "active"
    # B's members cannot touch A's status, A's admin cannot touch B's
    ver = (await client.get(f"{PROJECTS}/{P(world, 'B')}", headers=H(issuer, world, "bob"))).headers["etag"]
    assert (
        await client.patch(
            f"{PROJECTS}/{P(world)}", json={"status": "archived"}, headers={**H(issuer, world, "bob"), "If-Match": ver}
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"{PROJECTS}/{P(world, 'B')}", json={"status": "inactive"}, headers={**H(issuer, world, "quinn"), "If-Match": ver}
        )
    ).status_code == 404
    # a system administrator reaches the project's data (N-58), but a user_admin does not
    assert (await client.get(f"{PROJECTS}/{P(world)}/members", headers=H(issuer, world, "sysadm"))).status_code == 200
    assert (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "useradm"))).status_code == 404
    assert set((await set_status(client, issuer, world, "active")).json()) == {
        "id",
        "status",
    }  # and the response reveals only that
    # a deleted project cannot be reactivated into existence
    async with engine.begin() as c:
        await c.execute(text("update projects set deleted_at=now() where id=:p"), {"p": P(world, "B")})
    assert (await set_status(client, issuer, world, "inactive", pid=P(world, "B"))).status_code == 404


# ============================== gaps found by mutation checks: every remaining guarded write has its own test ==============
async def test_every_content_write_is_refused_in_an_archived_project(client, issuer, world, cfg, engine):
    from tests.api.test_hitl_e2e import approval_workflow
    from tests.api.test_skills_api import active_skill, update_body

    q = H(issuer, world, "quinn")
    wid, aid, _tool_name, tid = await approval_workflow(client, issuer, world, cfg)  # active: agent + tool + mapping + workflow
    base = f"{PROJECTS}/{P(world)}"
    ref = (await client.post(f"{base}/secret-refs", json={"name": f"s-{uuid.uuid4().hex[:6]}", "value": "v"}, headers=q)).json()[
        "id"
    ]
    attached = await active_skill(client, issuer, world)
    source = await active_skill(client, issuer, world)
    to_copy = await active_skill(client, issuer, world)
    assert (await client.put(f"{base}/agents/{aid}/skills", json={"skillId": attached["id"]}, headers=q)).status_code == 204
    copy_id = (await client.post(f"{base}/agents/{aid}/skills/copies", json={"skillId": source["id"]}, headers=q)).json()[
        "skillId"
    ]
    etag = lambda url: client.get(url, headers=q)  # noqa: E731
    a_ver = (await etag(f"{base}/agents/{aid}")).headers["etag"]
    t_ver = (await etag(f"{base}/tools/{tid}")).headers["etag"]
    w = await etag(f"{base}/workflows/{wid}")
    w_ver, w_body = (
        w.headers["etag"],
        {k: v for k, v in w.json().items() if k in ("name", "description", "entryStepKey", "inputDefinitions", "steps", "edges")},
    )

    assert (await set_status(client, issuer, world, "archived")).status_code == 200
    refused = {
        "agent patch": await client.patch(f"{base}/agents/{aid}", json={"instructions": "y"}, headers={**q, "If-Match": a_ver}),
        "agent delete": await client.delete(f"{base}/agents/{aid}", headers=q),
        "agent tool map": await client.put(f"{base}/agents/{aid}/tools/{tid}", headers=q),
        "agent tool unmap": await client.delete(f"{base}/agents/{aid}/tools/{tid}", headers=q),
        "tool patch": await client.patch(f"{base}/tools/{tid}", json={"description": "d"}, headers={**q, "If-Match": t_ver}),
        "tool delete": await client.delete(f"{base}/tools/{tid}", headers=q),
        "workflow replace": await client.put(f"{base}/workflows/{wid}", json=w_body, headers={**q, "If-Match": w_ver}),
        "secret ref delete": await client.delete(f"{base}/secret-refs/{ref}", headers=q),
        "skill attach": await client.put(f"{base}/agents/{aid}/skills", json={"skillId": to_copy["id"]}, headers=q),
        "skill detach": await client.delete(f"{base}/agents/{aid}/skills/{attached['id']}", headers=q),
        "skill copy": await client.post(f"{base}/agents/{aid}/skills/copies", json={"skillId": to_copy["id"]}, headers=q),
        "copy detach": await client.delete(f"{base}/agents/{aid}/skills/{copy_id}", headers=q),
    }
    for name, r in refused.items():
        assert r.status_code == 409 and "project.archived" in r.text, (name, r.status_code, r.text[:160])
    # the LIBRARY is global, not project content: archiving a project does not freeze it
    await update_body(client, issuer, world, source["id"], "lib v2")


async def test_an_approval_decision_is_refused_in_an_inactive_project(client, issuer, world, cfg, engine, rig):
    from tests.api.test_hitl_e2e import decide, paused_run, requests_of

    rid, *_ = await paused_run(client, issuer, world, cfg, rig)
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    r = await decide(client, issuer, world, rid, req)
    assert r.status_code == 409 and "project.inactive" in r.text
    assert (await requests_of(client, issuer, world, rid))[0]["status"] == "pending"  # nothing was decided
    assert (await set_status(client, issuer, world, "active")).status_code == 200
    assert (await decide(client, issuer, world, rid, req)).status_code == 200  # and it works again once reactivated
