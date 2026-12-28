"""Roles on phases: a phase decides who sees the workflows in it, and what they produced, over the real API (and the worker for runs).

world users used here (project A): quinn = project admin, builder = project builder, alice = viewer. sysadm = platform administrator,
a member of no project. The world's default phase holds every built-in project role; the tests make their own phases with custom roles.
"""

import uuid

from sqlalchemy import text

from tests.api.conftest import PROJECT_ROLE_IDS, phase_of
from tests.api.test_hitl_e2e import approval_workflow, start
from tests.api.test_project_phases_api import url as phases_url
from tests.api.test_runs_api import WF, cfg  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_workflow_roles import custom_role, give, listed, status

READER = ["project:read", "workflow:read", "workflow:execute", "run:create", "run:read"]


async def new_phase(client, issuer, world, name, role_ids, *, who="quinn"):
    r = await client.post(
        phases_url(world), json={"name": name, "roleIds": role_ids, "dependsOn": []}, headers=H(issuer, world, who)
    )
    assert r.status_code == 201, r.text
    return next(p for p in r.json()["phases"] if p["name"] == name)


async def open_phase(engine, world, name):
    """A phase as it was before phases had roles (migration 0025 leaves existing phases like this)."""
    pid = str(uuid.uuid4())
    async with engine.begin() as c:
        pos = (
            await c.execute(
                text("select coalesce(max(position), 0) + 1 from project_phases where project_id = :p"), {"p": P(world)}
            )
        ).scalar()
        await c.execute(
            text("insert into project_phases (id, project_id, name, position) values (:i, :p, :n, :pos)"),
            {"i": pid, "p": P(world), "n": name, "pos": pos},
        )
    return pid


async def workflow_in(client, issuer, world, like, phase_id, who="quinn"):
    """A new workflow made like `like`, created inside `phase_id`."""
    h = H(issuer, world, who)
    cur = (await client.get(f"{WF(world)}/{like}", headers=h)).json()
    body = {k: v for k, v in cur.items() if k in ("description", "entryStepKey", "inputDefinitions", "steps", "edges")}
    return await client.post(WF(world), json={**body, "name": f"wf-{uuid.uuid4().hex[:8]}", "phaseId": phase_id}, headers=h)


async def plan(client, issuer, world, who="quinn"):
    r = await client.get(phases_url(world), headers=H(issuer, world, who))
    assert r.status_code == 200, r.text
    return {p["id"]: p for p in r.json()["phases"]}


async def edit(client, issuer, world, phase, who="quinn", **body):
    return await client.patch(
        phases_url(world, suffix=f"/{phase['id']}"),
        json=body,
        headers={**H(issuer, world, who), "If-Match": f'"{phase["rowVersion"]}"'},
    )


async def bind(client, issuer, world, phase, workflow_ids, who="quinn"):
    return await client.put(
        phases_url(world, suffix=f"/{phase['id']}/workflows"),
        json={"workflowIds": list(workflow_ids)},
        headers={**H(issuer, world, who), "If-Match": f'"{phase["rowVersion"]}"'},
    )


async def test_a_phase_needs_roles_that_are_project_roles(client, issuer, world, engine):
    system_role = await custom_role(engine, ["user:read"], scope="system")
    for bad in ({}, {"roleIds": []}, {"roleIds": [system_role]}, {"roleIds": [str(uuid.uuid4())]}):
        r = await client.post(
            phases_url(world), json={"name": f"p-{uuid.uuid4().hex[:6]}", **bad}, headers=H(issuer, world, "quinn")
        )
        assert r.status_code == 422, (bad, r.text)
    mine = await custom_role(engine, READER)  # a role made after the code was written is as good as a built-in one
    phase = await new_phase(client, issuer, world, "Discovery", [mine, PROJECT_ROLE_IDS[0]])
    assert phase["roleRestricted"] and {r["id"] for r in phase["roles"]} == {mine, PROJECT_ROLE_IDS[0]}


async def test_the_roles_of_the_phase_decide_who_sees_its_workflows_and_the_phase_itself_stays_visible(
    client, issuer, world, cfg, engine
):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    analysts, designers = await custom_role(engine, READER), await custom_role(engine, READER)
    phase = await new_phase(client, issuer, world, "Requirements", [analysts, designers])
    wid = (await workflow_in(client, issuer, world, like, phase["id"])).json()["id"]
    path = f"{WF(world)}/{wid}"

    for who in ("alice", "builder"):  # may read workflows, hold neither role
        assert not await listed(client, issuer, world, who, wid)
        assert await status(client, issuer, world, who, path) == 404
        seen = (await plan(client, issuer, world, who))[phase["id"]]
        assert (
            seen["name"] == "Requirements" and seen["workflows"] == [] and seen["hiddenWorkflowCount"] == 1
        )  # the box, not its content
        assert {r["id"] for r in seen["roles"]} == {analysts, designers}
    assert await status(client, issuer, world, "quinn", path) == 200  # creator and project admin
    assert await status(client, issuer, world, "sysadm", path) == 200  # sees every workflow, member of no project

    await give(engine, world, "alice", designers)  # ONE of the phase's roles is enough
    assert await listed(client, issuer, world, "alice", wid) and await status(client, issuer, world, "alice", path) == 200
    assert (await plan(client, issuer, world, "alice"))[phase["id"]]["workflows"][0]["workflowId"] == wid
    assert not await listed(client, issuer, world, "builder", wid)
    detail = (await client.get(path, headers=H(issuer, world, "alice"))).json()
    assert detail["phase"]["id"] == phase["id"] and {r["id"] for r in detail["phase"]["roles"]} == {analysts, designers}


async def test_runs_follow_the_phase_of_their_workflow(client, issuer, world, cfg, engine):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    runner = await custom_role(
        engine, ["project:read", "workflow:read", "workflow:execute", "run:create", "run:read", "run:cancel"]
    )
    other = await custom_role(
        engine, ["project:read", "workflow:read", "workflow:execute", "run:create", "run:read", "run:cancel"]
    )
    phase = await new_phase(client, issuer, world, "Design", [runner])
    wid = (await workflow_in(client, issuer, world, like, phase["id"])).json()["id"]
    h = H(issuer, world, "quinn")
    assert (await client.post(f"{WF(world)}/{wid}/publish", headers=h)).status_code == 201
    assert (await client.post(f"{WF(world)}/{wid}/activate", headers=h)).status_code == 200
    await give(engine, world, "alice", runner)
    await give(engine, world, "builder", other)
    assert (await start(client, issuer, world, wid, who="builder")).status_code == 404
    started = await start(client, issuer, world, wid, who="alice")
    assert started.status_code == 202, started.text
    run = f"/api/v1/projects/{P(world)}/runs/{started.json()['id']}"
    assert await status(client, issuer, world, "builder", run) == 404 and await status(client, issuer, world, "alice", run) == 200
    await edit(
        client, issuer, world, (await plan(client, issuer, world))[phase["id"]], roleIds=[other, runner]
    )  # a second role joins
    assert await status(client, issuer, world, "builder", run) == 200


async def test_a_phase_without_roles_stays_open_until_roles_are_given_and_can_never_be_emptied(
    client, issuer, world, cfg, engine
):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    phase_id = await open_phase(engine, world, "Legacy")
    wid = (await workflow_in(client, issuer, world, like, phase_id)).json()["id"]
    assert await listed(client, issuer, world, "alice", wid) and await listed(client, issuer, world, "builder", wid)

    legacy = (await plan(client, issuer, world))[phase_id]
    assert legacy["roles"] == [] and not legacy["roleRestricted"]
    mine = await custom_role(engine, READER)
    done = await edit(client, issuer, world, legacy, roleIds=[mine])
    assert done.status_code == 200, done.text
    assert not await listed(client, issuer, world, "alice", wid)  # from now on the phase's rule applies
    restricted = (await plan(client, issuer, world))[phase_id]
    for bad in ([], [str(uuid.uuid4())]):
        assert (await edit(client, issuer, world, restricted, roleIds=bad)).status_code == 422
    assert (await edit(client, issuer, world, restricted, roleIds=None)).status_code == 422  # nothing to update
    async with engine.connect() as c:  # even if the links disappear by any means the phase stays closed
        assert (
            await c.execute(text("select role_restricted from project_phases where id = :i"), {"i": phase_id})
        ).scalar_one() is True


async def test_editing_the_roles_needs_the_right_and_keeps_your_own_access(client, issuer, world, cfg, engine):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    editor = await custom_role(engine, [*READER, "project:update", "workflow:create"])
    somebody_else = await custom_role(engine, READER)
    await give(engine, world, "builder", editor)
    phase = await new_phase(client, issuer, world, "Build", [editor])
    assert (await edit(client, issuer, world, phase, who="alice", roleIds=[editor])).status_code == 403
    locked_out = await edit(
        client, issuer, world, phase, who="builder", roleIds=[somebody_else]
    )  # neither view-all nor holding it
    assert locked_out.status_code == 422 and "lose access" in locked_out.text
    assert (await edit(client, issuer, world, phase, who="quinn", roleIds=[somebody_else])).status_code == 200  # view-all may


async def test_a_workflow_is_made_in_a_phase_whose_roles_you_hold_and_one_phase_only(client, issuer, world, cfg, engine):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    mine = await custom_role(engine, READER)
    first = await new_phase(client, issuer, world, "First", [mine])
    second = await new_phase(client, issuer, world, "Second", [mine])
    refused = await workflow_in(
        client, issuer, world, like, first["id"], who="builder"
    )  # builder holds none of the phase's roles
    assert refused.status_code == 422 and "role of this phase" in refused.text
    wid = (await workflow_in(client, issuer, world, like, first["id"])).json()["id"]

    view = await plan(client, issuer, world)
    taken = await bind(client, issuer, world, view[second["id"]], [wid])  # already lives in "First"
    assert taken.status_code == 422 and "another phase" in taken.text and "copy" in taken.text
    assert (await bind(client, issuer, world, view[first["id"]], [wid])).status_code == 200  # it stays where it is


async def test_copy_to_phase_gives_the_copy_the_roles_of_its_own_phase(client, issuer, world, cfg, engine):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    a, b = await custom_role(engine, READER), await custom_role(engine, READER)
    first, second = await new_phase(client, issuer, world, "First", [a]), await new_phase(client, issuer, world, "Second", [b])
    wid = (await workflow_in(client, issuer, world, like, first["id"])).json()["id"]
    await give(engine, world, "alice", a)
    await give(engine, world, "builder", b)

    h = H(issuer, world, "quinn")
    assert (
        await client.post(f"{WF(world)}/{wid}/duplicate", json={"name": "no-phase"}, headers=h)
    ).status_code == 422  # a phase is needed
    copy = await client.post(
        f"{WF(world)}/{wid}/duplicate", json={"name": f"copy-{uuid.uuid4().hex[:6]}", "phaseId": second["id"]}, headers=h
    )
    assert copy.status_code == 201, copy.text
    cid = copy.json()["id"]
    assert copy.json()["phase"]["id"] == second["id"]
    assert await listed(client, issuer, world, "alice", wid) and not await listed(client, issuer, world, "alice", cid)
    assert await listed(client, issuer, world, "builder", cid) and not await listed(client, issuer, world, "builder", wid)
    assert [w["workflowId"] for w in (await plan(client, issuer, world))[second["id"]]["workflows"]] == [cid]


async def test_a_workflow_with_its_own_roles_cannot_be_dropped_into_an_open_phase_and_roles_come_from_the_phase(
    client, issuer, world, cfg, engine
):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    phase_id = await open_phase(engine, world, "Open")
    strategist = await custom_role(engine, READER)
    async with engine.begin() as c:  # an older workflow in no phase, seen only by one role
        await c.execute(text("delete from project_phase_workflows where workflow_id = :w"), {"w": like})
        await c.execute(text("update workflows set role_restricted = true where id = :w"), {"w": like})
        await c.execute(
            text("insert into workflow_roles (workflow_id, project_id, role_id) values (:w, :p, :r)"),
            {"w": like, "p": P(world), "r": strategist},
        )
    view = await plan(client, issuer, world)
    refused = await bind(client, issuer, world, view[phase_id], [like])
    assert refused.status_code == 422 and "roles" in refused.text  # it would be open to everyone
    await edit(client, issuer, world, view[phase_id], roleIds=[strategist])
    assert (await bind(client, issuer, world, (await plan(client, issuer, world))[phase_id], [like])).status_code == 200

    # a workflow in a phase takes the phase's roles: its own assignment cannot be changed
    h = H(issuer, world, "quinn")
    cur = await client.get(f"{WF(world)}/{like}", headers=h)
    body = {
        k: v for k, v in cur.json().items() if k in ("name", "description", "entryStepKey", "inputDefinitions", "steps", "edges")
    }
    r = await client.put(
        f"{WF(world)}/{like}", json={**body, "assignedRoleIds": PROJECT_ROLE_IDS}, headers={**h, "If-Match": cur.headers["etag"]}
    )
    assert r.status_code == 422 and "phase" in r.text


async def test_taking_a_workflow_out_of_a_restricted_phase_or_deleting_the_phase_never_opens_it(
    client, issuer, world, cfg, engine
):
    like, *_ = await approval_workflow(client, issuer, world, cfg)
    mine = await custom_role(engine, READER)
    keep, gone = await new_phase(client, issuer, world, "Keep", [mine]), await new_phase(client, issuer, world, "Gone", [mine])
    kept = (await workflow_in(client, issuer, world, like, keep["id"])).json()["id"]
    lost = (await workflow_in(client, issuer, world, like, gone["id"])).json()["id"]
    await give(engine, world, "alice", mine)
    assert await listed(client, issuer, world, "alice", kept) and await listed(client, issuer, world, "alice", lost)

    view = await plan(client, issuer, world)
    assert (await bind(client, issuer, world, view[keep["id"]], [])).status_code == 200  # taken out of its phase
    deleted = await client.delete(
        phases_url(world, suffix=f"/{gone['id']}"),
        headers={**H(issuer, world, "quinn"), "If-Match": f'"{view[gone["id"]]["rowVersion"]}"'},
    )
    assert deleted.status_code == 200, deleted.text
    for wid in (kept, lost):
        assert not await listed(client, issuer, world, "alice", wid), wid  # closed, not open to everyone
        assert await listed(client, issuer, world, "quinn", wid)  # creator and admin still see them


async def test_a_role_used_by_a_phase_cannot_be_deleted(client, issuer, world, engine):
    mine = await custom_role(engine, READER)
    await new_phase(client, issuer, world, "Uses it", [mine])
    refused = await client.delete(f"/api/v1/roles/{mine}", headers=H(issuer, world, "sysadm"))
    assert refused.status_code == 409 and "phases" in refused.text


async def test_the_default_phase_of_the_world_is_what_other_tests_rely_on(client, issuer, world, cfg):
    wid, *_ = await approval_workflow(client, issuer, world, cfg)
    detail = (await client.get(f"{WF(world)}/{wid}", headers=H(issuer, world, "quinn"))).json()
    assert detail["phase"]["id"] == phase_of(world) and detail["assignedRoles"] == []


async def test_someone_creating_a_project_can_list_the_roles_a_phase_may_have(client, issuer, world, engine):
    mine = await custom_role(engine, READER)
    ok = await client.get("/api/v1/project-creation/role-options", headers=H(issuer, world, "sysadm"))
    assert ok.status_code == 200 and mine in {r["id"] for r in ok.json()["items"]}
    assert (await client.get("/api/v1/project-creation/role-options", headers=H(issuer, world, "alice"))).status_code == 403


async def test_each_phase_tells_the_caller_whether_they_are_let_into_it(client, issuer, world, cfg, engine):
    mine, others = await custom_role(engine, READER), await custom_role(engine, READER)
    ours = await new_phase(client, issuer, world, "Ours", [mine])
    theirs = await new_phase(client, issuer, world, "Theirs", [others])
    legacy = await open_phase(engine, world, "Legacy")
    await give(engine, world, "alice", mine)
    seen = await plan(client, issuer, world, "alice")
    assert seen[ours["id"]]["canAccess"] is True  # holds one of its roles
    assert seen[theirs["id"]]["canAccess"] is False  # the box is visible, the way in is not
    assert seen[legacy]["canAccess"] is True  # a phase without roles is open
    assert all(p["canAccess"] for p in (await plan(client, issuer, world, "quinn")).values())  # sees every workflow
