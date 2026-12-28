"""Project phases through the real API + Postgres."""

import asyncio
import uuid

from sqlalchemy import text

from tests.api.conftest import PROJECT_ROLE_IDS
from tests.api.test_tools_api import H, P

WORLD_WITHOUT_PHASES = True  # these tests count and order the phases of a project: it starts with none


def url(world, k="A", suffix=""):
    return f"/api/v1/projects/{P(world, k)}/phases{suffix}"


def by_name(view):
    return {p["name"]: p for p in view["phases"]}


def waits(view):
    names = {p["id"]: p["name"] for p in view["phases"]}
    return {p["name"]: [names[i] for i in p["dependsOn"]] for p in view["phases"]}


async def add(client, issuer, world, name, *, who="quinn", k="A", **body):
    return await client.post(
        url(world, k), json={"name": name, "roleIds": PROJECT_ROLE_IDS, **body}, headers=H(issuer, world, who)
    )


async def added(client, issuer, world, *names):
    for name in names:
        r = await add(client, issuer, world, name)
        assert r.status_code == 201, r.text
    return r.json()


async def edit(client, issuer, world, view, target, **body):
    phase = by_name(view)[target]
    return await client.patch(
        url(world, suffix=f"/{phase['id']}"),
        json=body,
        headers={**H(issuer, world, "quinn"), "If-Match": f'"{phase["rowVersion"]}"'},
    )


async def remove(client, issuer, world, view, name):
    phase = by_name(view)[name]
    return await client.delete(
        url(world, suffix=f"/{phase['id']}"), headers={**H(issuer, world, "quinn"), "If-Match": f'"{phase["rowVersion"]}"'}
    )


async def actions(engine, project_id):
    async with engine.connect() as c:
        rows = await c.execute(
            text("select action from audit_logs where project_id = :p and target_type = 'project_phase' order by occurred_at"),
            {"p": project_id},
        )
        return [r[0] for r in rows.all()]


async def test_create_list_view_update_delete_and_audit(client, issuer, world, engine):
    view = await added(client, issuer, world, "Discovery", "Design", "Build")
    assert [(p["name"], p["position"]) for p in view["phases"]] == [("Discovery", 1), ("Design", 2), ("Build", 3)]
    assert all(
        "status" not in p and "allowedStatuses" not in p and "canRun" not in p for p in view["phases"]
    )  # a phase has no state
    assert waits(view) == {"Discovery": [], "Design": ["Discovery"], "Build": ["Design"]}
    build = by_name(view)["Build"]
    one = await client.get(url(world, suffix=f"/{build['id']}"), headers=H(issuer, world, "alice"))
    assert one.status_code == 200 and one.headers["etag"] == f'"{build["rowVersion"]}"'

    r = await edit(client, issuer, world, view, "Build", name="Implement", description="code it")
    assert r.status_code == 200, r.text
    view = r.json()
    assert by_name(view)["Implement"]["description"] == "code it"
    r = await remove(client, issuer, world, view, "Design")
    assert r.status_code == 200, r.text
    assert waits(r.json()) == {"Discovery": [], "Implement": ["Discovery"]}
    assert [p["position"] for p in r.json()["phases"]] == [1, 2]
    assert await actions(engine, P(world)) == ["phase.create"] * 3 + ["phase.update", "phase.delete"]


async def test_dependencies_persist_branches_and_reject_cycles(client, issuer, world, engine):
    view = await added(client, issuer, world, "a", "b", "c", "d")
    a, b, c, d = (by_name(view)[n]["id"] for n in "abcd")
    view = (await edit(client, issuer, world, view, "c", dependsOn=[a])).json()
    view = (await edit(client, issuer, world, view, "d", dependsOn=[b, c])).json()
    assert waits(view) == {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"]}
    stored = await client.get(url(world), headers=H(issuer, world, "quinn"))
    assert waits(stored.json()) == waits(view)
    for name, target in (("a", d), ("c", d), ("c", c)):  # later phase (would be a cycle) and itself
        r = await edit(client, issuer, world, view, name, dependsOn=[target])
        assert r.status_code == 422, r.text
    r = await edit(client, issuer, world, view, "c", followsPrevious=True)
    assert waits(r.json())["c"] == ["b"]
    async with engine.connect() as conn:
        n = await conn.execute(text("select count(*) from project_phase_dependencies where project_id = :p"), {"p": P(world)})
        assert n.scalar_one() == 4  # b->a, c->b, d->b, d->c


async def test_reorder_relinks_and_insert_takes_its_place(client, issuer, world):
    view = await added(client, issuer, world, "a", "b", "c")
    ids = [p["id"] for p in view["phases"]]
    r = await client.put(url(world, suffix="/order"), json={"phaseIds": ids[::-1]}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 200, r.text
    assert waits(r.json()) == {"c": [], "b": ["c"], "a": ["b"]}
    r = await add(client, issuer, world, "first", position=1)
    assert [p["name"] for p in r.json()["phases"]] == ["first", "c", "b", "a"]
    assert waits(r.json())["c"] == ["first"]
    for wrong in (ids, ids + [ids[0]], ids + [str(uuid.uuid4())]):  # out of date, repeated, unknown
        r = await client.put(url(world, suffix="/order"), json={"phaseIds": wrong}, headers=H(issuer, world, "quinn"))
        assert r.status_code == 412, r.text


async def test_a_phase_has_no_state_and_can_be_changed_and_deleted_at_any_time(client, issuer, world):
    view = await added(client, issuer, world, "a", "b")
    assert (
        await client.put(
            url(world, suffix=f"/{by_name(view)['a']['id']}/status"),
            json={"status": "completed"},
            headers=H(issuer, world, "quinn"),
        )
    ).status_code in (404, 405)
    assert all(p["canDelete"] for p in view["phases"])
    ids = [p["id"] for p in view["phases"]]
    r = await client.put(url(world, suffix="/order"), json={"phaseIds": ids[::-1]}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 200, r.text
    assert (await remove(client, issuer, world, r.json(), "b")).status_code == 200


async def test_stale_versions_duplicate_names_and_bad_input(client, issuer, world):
    view = await added(client, issuer, world, "Design")
    assert (await add(client, issuer, world, "design")).status_code == 409
    for body in (
        {"name": " "},
        {"name": "x" * 121},
        {"name": "ok", "position": 9},
        {"name": "ok", "position": 0},
        {"name": "ok", "extra": 1},
    ):
        r = await client.post(url(world), json=body, headers=H(issuer, world, "quinn"))
        assert r.status_code == 422, body
    assert (await edit(client, issuer, world, view, "Design", name="Design 2")).status_code == 200
    assert (await edit(client, issuer, world, view, "Design", name="Design 3")).status_code == 412  # the old version
    phase_id = view["phases"][0]["id"]
    r = await client.patch(url(world, suffix=f"/{phase_id}"), json={"name": "n"}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 412  # no If-Match


async def test_two_writers_cannot_both_take_one_place(client, issuer, world):
    a, b = await asyncio.gather(add(client, issuer, world, "left"), add(client, issuer, world, "right"))
    assert (a.status_code, b.status_code) == (201, 201), (a.text, b.text)
    view = (await client.get(url(world), headers=H(issuer, world, "quinn"))).json()
    assert [p["position"] for p in view["phases"]] == [1, 2]


async def test_roles_and_project_isolation(client, issuer, world):
    view = await added(client, issuer, world, "a")
    phase = view["phases"][0]
    reader = await client.get(url(world), headers=H(issuer, world, "alice"))
    assert reader.status_code == 200 and reader.json()["editable"] is False
    assert reader.json()["phases"][0]["canDelete"] is False
    assert (await add(client, issuer, world, "x", who="alice")).status_code == 403
    assert (await client.get(url(world), headers=H(issuer, world, "bob"))).status_code == 404  # not a member

    # sysadm may act in both projects, which makes a cross-project id the only thing stopping these
    admin = {**H(issuer, world, "sysadm"), "If-Match": f'"{phase["rowVersion"]}"'}
    other = url(world, "B", f"/{phase['id']}")
    assert (await client.get(other, headers=admin)).status_code == 404
    assert (await client.patch(other, json={"name": "stolen"}, headers=admin)).status_code == 404
    assert (await client.delete(other, headers=admin)).status_code == 404
    r = await add(client, issuer, world, "b1", who="sysadm", k="B", dependsOn=[phase["id"]])
    assert r.status_code == 422, r.text
    assert (await client.get(url(world, "B"), headers=admin)).json()["phases"] == []


async def test_the_database_itself_refuses_a_dependency_across_projects(client, issuer, world, engine):
    a = (await added(client, issuer, world, "a"))["phases"][0]["id"]
    b = (await add(client, issuer, world, "b", who="sysadm", k="B")).json()["phases"][0]["id"]
    try:
        async with engine.begin() as c:
            await c.execute(
                text("insert into project_phase_dependencies (project_id, phase_id, depends_on_phase_id) values (:p, :a, :b)"),
                {"p": P(world), "a": a, "b": b},
            )
    except Exception as e:  # noqa: BLE001
        assert "fk_phase_dependencies_depends_on" in str(e)
    else:
        raise AssertionError("the cross-project dependency was accepted")


async def test_an_inactive_project_keeps_its_phases_read_only(client, issuer, world):
    await added(client, issuer, world, "a")
    project = f"/api/v1/projects/{P(world)}"
    current = await client.get(project, headers=H(issuer, world, "quinn"))
    r = await client.patch(
        project, json={"status": "inactive"}, headers={**H(issuer, world, "quinn"), "If-Match": current.headers["etag"]}
    )
    assert r.status_code == 200, r.text
    assert (await add(client, issuer, world, "b")).status_code == 409
    listed = (await client.get(url(world), headers=H(issuer, world, "quinn"))).json()
    assert listed["editable"] is False and listed["phases"][0]["canDelete"] is False


async def test_a_new_project_can_start_with_its_phases_in_one_transaction(client, issuer, world, engine):
    admin = H(issuer, world, "sysadm")
    name = f"with-phases-{uuid.uuid4().hex[:8]}"
    roles = PROJECT_ROLE_IDS[:2]
    body = {
        "name": name,
        "phases": [{"name": " Discovery ", "description": "learn", "roleIds": roles}, {"name": "Build", "roleIds": roles[:1]}],
    }
    r = await client.post("/api/v1/projects", json=body, headers=admin)
    assert r.status_code == 201, r.text
    project_id = r.json()["id"]
    view = (await client.get(f"/api/v1/projects/{project_id}/phases", headers=admin)).json()
    assert waits(view) == {"Discovery": [], "Build": ["Discovery"]}
    assert [(p["position"], p["description"]) for p in view["phases"]] == [(1, "learn"), (2, "")]
    assert [[r["id"] for r in p["roles"]] for p in view["phases"]] == [sorted(roles), roles[:1]] and all(
        p["roleRestricted"] for p in view["phases"]
    )
    assert await actions(engine, project_id) == ["phase.create"] * 2
    # later changes work on them like on any other phase
    r = await client.post(f"/api/v1/projects/{project_id}/phases", json={"name": "Release", "roleIds": roles}, headers=admin)
    assert r.status_code == 201 and waits(r.json())["Release"] == ["Build"]


async def test_a_bad_phase_creates_no_project_at_all(client, issuer, world, engine):
    name = f"no-project-{uuid.uuid4().hex[:8]}"
    r1 = PROJECT_ROLE_IDS[:1]
    for phases in (
        [{"name": "a", "roleIds": r1}, {"name": "A", "roleIds": r1}],
        [{"name": " ", "roleIds": r1}],
        [{"name": "ok", "roleIds": r1}, {"name": "x" * 121, "roleIds": r1}],
        [{"name": "a", "roleIds": r1, "x": 1}],
        [{"name": "no roles"}],
        [{"name": "no roles", "roleIds": []}],
        [{"name": "unknown role", "roleIds": [str(uuid.uuid4())]}],
    ):
        r = await client.post("/api/v1/projects", json={"name": name, "phases": phases}, headers=H(issuer, world, "sysadm"))
        assert r.status_code == 422, (phases, r.text)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from projects where name = :n"), {"n": name})).scalar_one() == 0
