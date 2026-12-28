"""A workflow that is in NO phase keeps the roles it was assigned before phases had roles: who sees it and what it produced, over the
real API (and the worker for runs). A workflow in a phase takes the roles of its phase instead (tests/api/test_phase_roles.py).

world users used here (project A): quinn = project admin, builder = project builder, alice = viewer. sysadm = platform administrator,
a member of no project.
"""

import uuid

from sqlalchemy import text

from tests.api.conftest import phase_of
from tests.api.test_hitl_e2e import approval_workflow, decide, requests_of, start
from tests.api.test_runs_api import RUNS, WF, cfg  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import rig  # noqa: F401
from tests.fakes.chat_client import Turn


async def custom_role(engine, codes, *, scope="project"):
    rid = str(uuid.uuid4())
    name = f"tst-wfrole-{rid[:8]}"
    async with engine.begin() as c:
        await c.execute(
            text("insert into roles (id,name,normalized_name,scope) values (:i,:n,:n,:s)"), {"i": rid, "n": name, "s": scope}
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id,role_scope,permission_id,permission_scope) "
                "select :r,:s,id,:s from permissions where code = any(:c)"
            ),
            {"r": rid, "s": scope, "c": codes},
        )
    return rid


async def unphased(engine, wid):
    """Takes the workflow out of its phase: from now on only its own assignment decides who sees it."""
    async with engine.begin() as c:
        await c.execute(text("delete from project_phase_workflows where workflow_id = :w"), {"w": wid})


async def give(engine, world, who, role_id, *, project="A"):
    """Adds a role to the user's membership of a project, creating the membership if there is none."""
    args = {"p": P(world, project), "u": world.ids["users"][who], "r": role_id}
    async with engine.begin() as c:
        await c.execute(
            text(
                "insert into project_memberships (id, project_id, user_id) values (gen_random_uuid(), :p, :u) on conflict do nothing"
            ),
            args,
        )
        await c.execute(
            text("""insert into project_member_roles (membership_id, role_id, project_id)
                    select id, :r, :p from project_memberships where project_id = :p and user_id = :u on conflict do nothing"""),
            args,
        )


async def assign(client, issuer, world, wid, role_ids, who="quinn"):
    """PUT the workflow back unchanged, with this assignment (None: leave the field out)."""
    url = f"{WF(world)}/{wid}"
    cur = await client.get(url, headers=H(issuer, world, who))
    body = {
        k: v for k, v in cur.json().items() if k in ("name", "description", "entryStepKey", "inputDefinitions", "steps", "edges")
    }
    if role_ids is not None:
        body["assignedRoleIds"] = role_ids
    return await client.put(url, json=body, headers={**H(issuer, world, who), "If-Match": cur.headers["etag"]})


async def listed(client, issuer, world, who, wid):
    r = await client.get(WF(world), params={"limit": 200}, headers=H(issuer, world, who))
    assert r.status_code == 200, r.text
    return any(w["id"] == wid for w in r.json()["items"])


async def status(client, issuer, world, who, url, method="get", **kw):
    return (await getattr(client, method)(url, headers=H(issuer, world, who), **kw)).status_code


RUNNER = [
    "project:read",
    "workflow:read",
    "workflow:execute",
    "run:create",
    "run:read",
    "run:approve",
    "run:provide_input",
    "run:cancel",
    "artifact:read",
    "artifact:write",
    "tool:execute",
]


async def test_a_new_workflow_needs_a_phase_and_takes_the_roles_of_that_phase(client, issuer, world, cfg, engine):
    h = H(issuer, world, "quinn")
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    cur = (await client.get(f"{WF(world)}/{wid}", headers=h)).json()
    body = {k: v for k, v in cur.items() if k in ("entryStepKey", "inputDefinitions", "steps", "edges")}
    for bad in (
        {},
        {"phaseId": str(uuid.uuid4())},
        {"phaseId": phase_of(world, "B")},
        {"phaseId": phase_of(world), "assignedRoleIds": [str(uuid.uuid4())]},
    ):
        r = await client.post(WF(world), json={**body, "name": f"wf-{uuid.uuid4().hex[:6]}", **bad}, headers=h)
        assert r.status_code == 422, (bad, r.text)
    options = (await client.get(f"{WF(world)}/role-options", headers=h)).json()["items"]
    assert {"project_admin", "project_viewer"} <= {o["name"] for o in options}
    assert cur["phase"]["id"] == phase_of(world) and {r["name"] for r in cur["phase"]["roles"]} >= {"project_admin"}


async def test_only_assigned_roles_the_creator_and_view_all_holders_see_it(client, issuer, world, cfg, engine):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)  # created by quinn
    await unphased(engine, wid)
    strategist = await custom_role(engine, ["project:read", "workflow:read"])
    assert (await assign(client, issuer, world, wid, [strategist])).status_code == 200
    detail = (await client.get(f"{WF(world)}/{wid}", headers=H(issuer, world, "quinn"))).json()
    assert [r["id"] for r in detail["assignedRoles"]] == [strategist]

    url = f"{WF(world)}/{wid}"
    for who in ("alice", "builder"):  # both may read workflows, neither holds the assigned role
        assert not await listed(client, issuer, world, who, wid)
        for path in (url, f"{url}/versions", f"{url}/versions/1", f"{url}/stats"):
            assert await status(client, issuer, world, who, path) == 404, (who, path)
        assert await status(client, issuer, world, who, f"{url}/validate", "post") == 404
    assert await status(client, issuer, world, "builder", url, "delete") == 404  # may delete workflows, not this one
    assert await status(client, issuer, world, "quinn", url) == 200  # creator and project admin
    assert await status(client, issuer, world, "sysadm", url) == 200  # platform administrator, member of no project

    await give(engine, world, "alice", strategist)
    assert await listed(client, issuer, world, "alice", wid) and await status(client, issuer, world, "alice", url) == 200
    assert not await listed(client, issuer, world, "builder", wid)


async def test_the_role_counts_only_in_the_project_where_it_is_held(client, issuer, world, cfg, engine):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    await unphased(engine, wid)
    strategist = await custom_role(engine, ["project:read", "workflow:read"])
    assert (await assign(client, issuer, world, wid, [strategist])).status_code == 200
    await give(engine, world, "alice", strategist, project="B")  # alice holds it in B, is only a viewer in A
    assert not await listed(client, issuer, world, "alice", wid)
    assert await status(client, issuer, world, "alice", f"{WF(world)}/{wid}") == 404


async def test_runs_approvals_history_usage_and_knowledge_follow_the_workflow(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    await unphased(engine, wid)
    mine, others = await custom_role(engine, RUNNER), await custom_role(engine, RUNNER)
    await give(engine, world, "alice", mine)
    await give(engine, world, "builder", others)  # same permissions and more, but not the assigned role
    assert (await assign(client, issuer, world, wid, [mine])).status_code == 200

    assert (await start(client, issuer, world, wid, who="builder")).status_code == 404
    rig.script(aid, Turn(tool_calls=[(tool, {"to": "x"})]), Turn(text="DONE"))
    started = await start(client, issuer, world, wid, who="alice")
    assert started.status_code == 202, started.text
    rid = started.json()["id"]
    await rig.worker().run_once()
    req = (await requests_of(client, issuer, world, rid, who="alice"))[0]["id"]

    run = f"{RUNS(world)}/{rid}"
    for path in (run, f"{run}/events", f"{run}/human-requests", f"/api/v1/projects/{P(world)}/runs/{rid}/usage"):
        assert await status(client, issuer, world, "builder", path) == 404, path
        assert await status(client, issuer, world, "alice", path) == 200, path
    assert (await decide(client, issuer, world, rid, req, who="builder")).status_code == 404
    assert await status(client, issuer, world, "builder", f"{run}/cancel", "post") == 404
    assert (await decide(client, issuer, world, rid, req, who="alice")).status_code == 200
    await rig.worker("w2").run_once()

    async def run_ids(who):
        return {
            r["id"] for r in (await client.get(RUNS(world), params={"limit": 200}, headers=H(issuer, world, who))).json()["items"]
        }

    assert rid in await run_ids("alice") and rid in await run_ids("quinn") and rid not in await run_ids("builder")
    usage = f"/api/v1/projects/{P(world)}/usage"
    for who, expected in (("alice", True), ("builder", False)):
        rows = (await client.get(usage, headers=H(issuer, world, who))).json()["workflows"]
        assert (wid in {w["workflowId"] for w in rows}) is expected, who

    approve = {"projectId": P(world), "workflowRunId": rid}
    assert await status(client, issuer, world, "builder", "/api/v1/knowledge/approve", "post", json=approve) == 404
    saved = await client.post("/api/v1/knowledge/approve", json=approve, headers=H(issuer, world, "alice"))
    assert saved.status_code == 201, saved.text
    doc = saved.json()["id"]

    async def docs(who):
        r = await client.get("/api/v1/knowledge", params={"projectId": P(world)}, headers=H(issuer, world, who))
        return {d["id"] for d in r.json()["items"]}

    assert doc in await docs("alice") and doc not in await docs("builder")
    for path in (f"/api/v1/knowledge/{doc}", f"/api/v1/knowledge/workflow-runs/{rid}"):
        assert await status(client, issuer, world, "builder", path) == 404, path
        assert await status(client, issuer, world, "alice", path) == 200, path

    assert (await assign(client, issuer, world, wid, [others])).status_code == 200  # taken away: history goes with it
    assert await status(client, issuer, world, "alice", run) == 404 and rid not in await run_ids("alice")
    assert doc not in await docs("alice")


async def test_editing_and_opening_to_everyone(client, issuer, world, cfg, engine):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    await unphased(engine, wid)
    strategist = await custom_role(engine, ["project:read", "workflow:read", "workflow:create", "workflow:update"])
    await give(engine, world, "builder", strategist)
    assert (await assign(client, issuer, world, wid, [strategist])).status_code == 200

    kept = await assign(client, issuer, world, wid, None, who="builder")
    assert kept.status_code == 200 and [r["id"] for r in kept.json()["assignedRoles"]] == [strategist]
    assert (await assign(client, issuer, world, wid, [], who="builder")).status_code == 403
    somebody_else = await custom_role(engine, ["project:read", "workflow:read"])
    locked_out = await assign(client, issuer, world, wid, [somebody_else], who="builder")  # neither creator nor view-all
    assert locked_out.status_code == 422 and "lose access" in locked_out.text
    assert await listed(client, issuer, world, "builder", wid)

    opened = await assign(client, issuer, world, wid, [])
    assert opened.status_code == 200 and opened.json()["assignedRoles"] == []
    assert await listed(client, issuer, world, "alice", wid)


async def test_a_role_in_use_cannot_be_deleted_and_losing_it_never_opens_a_workflow(client, issuer, world, cfg, engine):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    await unphased(engine, wid)
    strategist = await custom_role(engine, ["project:read", "workflow:read"])
    assert (await assign(client, issuer, world, wid, [strategist])).status_code == 200
    h = H(issuer, world, "sysadm")
    refused = await client.delete(f"/api/v1/roles/{strategist}", headers=h)
    assert refused.status_code == 409 and "workflows" in refused.text
    async with engine.begin() as c:  # the link disappears by any means: the workflow stays restricted
        await c.execute(text("delete from workflow_roles where workflow_id = :w"), {"w": wid})
    assert not await listed(client, issuer, world, "alice", wid)
    assert await listed(client, issuer, world, "quinn", wid)
    assert (await client.delete(f"/api/v1/roles/{strategist}", headers=h)).status_code == 204
