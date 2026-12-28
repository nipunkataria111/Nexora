"""Workflows in project phases, through the real API and Postgres. A phase only organises: it never decides whether a workflow may run."""

import uuid

from sqlalchemy import text

from nexus.application import workflow_routing_service
from tests.api.test_project_phases_api import added, by_name, url
from tests.api.test_runs_api import WF, active_workflow, cfg, submit  # noqa: F401
from tests.api.test_tools_api import H, P

WORLD_WITHOUT_PHASES = True  # phases are made by hand here, and every workflow starts in none

NO_INPUTS = {"topic": {"type": "string", "required": False}}


async def workflow(client, issuer, world, cfg, **kw):
    return await active_workflow(client, issuer, world, cfg, inputs=NO_INPUTS, **kw)


async def bind(client, issuer, world, view, phase, *workflows, who="quinn"):
    target = by_name(view)[phase]
    return await client.put(
        url(world, suffix=f"/{target['id']}/workflows"),
        json={"workflowIds": list(workflows)},
        headers={**H(issuer, world, who), "If-Match": f'"{target["rowVersion"]}"'},
    )


async def test_binding_keeps_order_and_a_workflow_in_no_phase_is_untouched(client, issuer, world, cfg, engine):
    view = await added(client, issuer, world, "Discovery")
    a, _ = await workflow(client, issuer, world, cfg)
    b, _ = await workflow(client, issuer, world, cfg)
    free, _ = await workflow(client, issuer, world, cfg)
    r = await bind(client, issuer, world, view, "Discovery", b, a)
    assert r.status_code == 200, r.text
    phase = by_name(r.json())["Discovery"]
    assert [w["workflowId"] for w in phase["workflows"]] == [b, a]
    assert all(set(w) == {"workflowId", "name", "status"} for w in phase["workflows"])  # nothing about runs or completion
    assert (await submit(client, issuer, world, free)).status_code == 202


async def test_binding_is_limited_to_the_projects_own_workflows_and_to_editors(client, issuer, world, cfg, engine):
    view = await added(client, issuer, world, "Discovery")
    mine, _ = await workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        other = str(uuid.uuid4())
        await c.execute(
            text("insert into workflows (id, project_id, name) values (:i, :p, 'w-b')"), {"i": other, "p": P(world, "B")}
        )
    assert (await bind(client, issuer, world, view, "Discovery", other)).status_code == 422
    assert (await bind(client, issuer, world, view, "Discovery", mine, mine)).status_code == 422
    assert (await bind(client, issuer, world, view, "Discovery", mine, who="alice")).status_code == 403
    assert (await bind(client, issuer, world, view, "Discovery", mine)).status_code == 200
    assert (await bind(client, issuer, world, view, "Discovery", mine)).status_code == 412  # the old version


async def test_a_workflow_runs_whatever_its_phase_and_the_phases_before_it(client, issuer, world, cfg, engine):
    view = await added(client, issuer, world, "Discovery", "Design")
    a, _ = await workflow(client, issuer, world, cfg)
    b, _ = await workflow(client, issuer, world, cfg)
    view = (await bind(client, issuer, world, view, "Discovery", a)).json()
    view = (await bind(client, issuer, world, view, "Design", b)).json()
    for wid in (b, a, b):  # the later phase first, and a workflow again: nothing is waiting for anything
        run = await submit(client, issuer, world, wid)
        assert run.status_code == 202, run.text


async def test_auto_mode_can_be_narrowed_to_one_phase(client, issuer, world, cfg, engine):
    view = await added(client, issuer, world, "Discovery", "Design")
    a, _ = await workflow(client, issuer, world, cfg)
    b, _ = await workflow(client, issuer, world, cfg)
    free, _ = await workflow(client, issuer, world, cfg)
    view = (await bind(client, issuer, world, view, "Discovery", a)).json()
    view = (await bind(client, issuer, world, view, "Design", b)).json()

    async def offered(phase=None):
        async with engine.connect() as c:
            workflows = await workflow_routing_service._runnable_workflows(c, P(world), None)
            return {str(w["id"]) for w in await workflow_routing_service._in_phase(c, P(world), workflows, phase)}

    assert await offered() == {a, b, free}
    assert await offered(by_name(view)["Discovery"]["id"]) == {a}
    assert await offered(by_name(view)["Design"]["id"]) == {b}


async def test_deleting_a_phase_or_workflow_removes_only_the_link(client, issuer, world, cfg, engine):
    view = await added(client, issuer, world, "Discovery")
    a, _ = await workflow(client, issuer, world, cfg)
    view = (await bind(client, issuer, world, view, "Discovery", a)).json()
    phase = view["phases"][0]
    r = await client.delete(
        url(world, suffix=f"/{phase['id']}"), headers={**H(issuer, world, "quinn"), "If-Match": f'"{phase["rowVersion"]}"'}
    )
    assert r.status_code == 200, r.text
    assert (await client.get(f"{WF(world)}/{a}", headers=H(issuer, world, "quinn"))).status_code == 200
    assert (await submit(client, issuer, world, a)).status_code == 202
