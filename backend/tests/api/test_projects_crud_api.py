"""Projects CRUD through the real API + Postgres."""

import asyncio
import uuid

from sqlalchemy import text

from tests.api.test_human_input_e2e import publish
from tests.api.test_runs_api import RUNS, cfg, run_body  # noqa: F401
from tests.api.test_tools_api import H, P

PROJECTS = "/api/v1/projects"


def uniq(prefix="proj"):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def create(client, issuer, world, who="sysadm", **body):
    return await client.post(PROJECTS, json={"name": uniq(), **body}, headers=H(issuer, world, who))


async def audit(engine, action, project_id):
    async with engine.connect() as c:
        return (
            await c.execute(
                text("select actor_user_id, details, outcome from audit_logs where action=:a and project_id=:p"),
                {"a": action, "p": project_id},
            )
        ).all()


# -- create --------------------------------------------------------------------------------------------------------------
async def test_create_makes_the_creator_project_admin_atomically(client, issuer, world, engine):
    r = await create(client, issuer, world, description="d", phase="discovery")
    assert r.status_code == 201, r.text
    body = r.json()
    assert r.headers["etag"] == '"1"' and r.headers["location"].endswith(body["id"])
    assert (body["status"], body["phase"], body["description"]) == ("active", "discovery", "d")
    # there is no admin bypass: the creator can only manage the project because they were made its administrator
    mine = await client.get(f"{PROJECTS}/{body['id']}", headers=H(issuer, world, "sysadm"))
    assert mine.status_code == 200
    async with engine.connect() as c:
        roles = [
            r[0]
            for r in (
                await c.execute(
                    text(
                        "select r.name from project_memberships m join project_member_roles mr on mr.membership_id=m.id "
                        "join roles r on r.id=mr.role_id where m.project_id=:p"
                    ),
                    {"p": body["id"]},
                )
            ).all()
        ]
    assert roles == ["project_admin"]
    rows = await audit(engine, "project.create", uuid.UUID(body["id"]))
    assert len(rows) == 1 and str(rows[0][0]) == world.ids["users"]["sysadm"]


async def test_create_requires_the_system_permission_and_validates(client, issuer, world, engine):
    assert (await create(client, issuer, world, who="alice")).status_code == 403  # project viewer: not a system permission
    assert (
        await create(client, issuer, world, who="quinn")
    ).status_code == 403  # project ADMIN of A still cannot create projects
    assert (await client.post(PROJECTS, json={"name": "x"})).status_code == 401
    h = H(issuer, world, "sysadm")
    for bad in (
        {"name": ""},
        {"name": "  "},
        {"name": "x" * 121},
        {"name": "ok", "status": "deleted"},
        {"name": "ok", "extra": 1},
        {"name": "ok", "description": "d" * 2001},
        {},
    ):
        assert (await client.post(PROJECTS, json=bad, headers=h)).status_code == 422, bad


async def test_duplicate_names_conflict_case_insensitively_but_deleted_names_are_reusable(client, issuer, world):
    name = uniq("Dup")
    a = await client.post(PROJECTS, json={"name": name}, headers=H(issuer, world, "sysadm"))
    assert a.status_code == 201
    b = await client.post(PROJECTS, json={"name": name.lower()}, headers=H(issuer, world, "sysadm2"))
    assert b.status_code == 409 and "project.name_taken" in b.text
    assert (
        await client.delete(f"{PROJECTS}/{a.json()['id']}", headers={**H(issuer, world, "sysadm"), "If-Match": '"1"'})
    ).status_code == 204
    assert (await client.post(PROJECTS, json={"name": name}, headers=H(issuer, world, "sysadm2"))).status_code == 201


# -- list / get ----------------------------------------------------------------------------------------------------------
async def test_list_shows_only_projects_the_caller_actively_belongs_to(client, issuer, world):
    mine = (await client.get(PROJECTS, headers=H(issuer, world, "alice"))).json()["items"]
    assert [p["id"] for p in mine] == [P(world)]  # A only: not B, and nothing for anyone else
    assert [p["id"] for p in (await client.get(PROJECTS, headers=H(issuer, world, "bob"))).json()["items"]] == [P(world, "B")]
    assert (await client.get(PROJECTS, headers=H(issuer, world, "erin"))).json()["items"] == []  # suspended member
    assert (await client.get(PROJECTS, headers=H(issuer, world, "carol"))).json()["items"] == []  # no memberships
    assert (await client.get(PROJECTS, headers=H(issuer, world, "dave"))).status_code in (401, 403)  # pending user
    assert (await client.get(PROJECTS)).status_code == 401


async def test_list_paging_filters_search_and_wildcards(client, issuer, world):
    h = H(issuer, world, "sysadm")
    tag = uuid.uuid4().hex[:6]
    ids = []
    for i, st in enumerate(("active", "inactive", "active")):
        ids.append((await client.post(PROJECTS, json={"name": f"pg{tag}_{i}", "status": st}, headers=h)).json()["id"])
    # a system administrator lists EVERY project (N-58), so these calls are narrowed to this test's own projects
    p1 = (await client.get(f"{PROJECTS}?limit=2&search=pg{tag}", headers=h)).json()
    assert [i["id"] for i in p1["items"]] == ids[:2] and p1["page"]["nextCursor"]
    p2 = (await client.get(f"{PROJECTS}?limit=2&search=pg{tag}&cursor={p1['page']['nextCursor']}", headers=h)).json()
    assert [i["id"] for i in p2["items"]] == ids[2:] and p2["page"]["nextCursor"] is None
    assert [i["id"] for i in (await client.get(f"{PROJECTS}?status=inactive&search=pg{tag}", headers=h)).json()["items"]] == [
        ids[1]
    ]
    assert len((await client.get(f"{PROJECTS}?search=pg{tag}", headers=h)).json()["items"]) == 3
    assert (await client.get(f"{PROJECTS}?search=%25", headers=h)).json()["items"] == []  # '%' is a literal, not a wildcard
    assert (await client.get(f"{PROJECTS}?search=pg{tag}_1", headers=h)).json()["items"][0]["id"] == ids[1]
    assert (await client.get(f"{PROJECTS}?status=bogus", headers=h)).status_code == 422
    assert (await client.get(f"{PROJECTS}?cursor=garbage", headers=h)).status_code == 422
    assert (await client.get(f"{PROJECTS}?limit=0", headers=h)).status_code == 422


async def test_a_system_admin_lists_every_project_and_nobody_else_does(client, issuer, world):
    a, b = P(world), P(world, "B")
    admin_ids = {p["id"] for p in (await client.get(f"{PROJECTS}?limit=200", headers=H(issuer, world, "sysadm"))).json()["items"]}
    assert {a, b} <= admin_ids  # sysadm is a member of neither
    for who in ("useradm", "carol"):  # a system role that is not system_admin, and a user with no membership
        assert (await client.get(PROJECTS, headers=H(issuer, world, who))).json()["items"] == []
    assert [p["id"] for p in (await client.get(PROJECTS, headers=H(issuer, world, "alice"))).json()["items"]] == [a]


async def test_get_returns_etag(client, issuer, world):
    r = await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "alice"))
    assert r.status_code == 200 and r.headers["etag"].startswith('"')


# -- patch ---------------------------------------------------------------------------------------------------------------
async def test_patch_requires_if_match_and_detects_stale_writes(client, issuer, world, engine):
    pid = (await create(client, issuer, world)).json()["id"]
    h = H(issuer, world, "sysadm")
    url = f"{PROJECTS}/{pid}"
    assert (await client.patch(url, json={"description": "x"}, headers=h)).status_code == 412  # If-Match missing
    assert (await client.patch(url, json={"description": "x"}, headers={**h, "If-Match": "abc"})).status_code == 412
    r = await client.patch(
        url, json={"description": "new", "phase": "build", "status": "inactive"}, headers={**h, "If-Match": '"1"'}
    )
    assert r.status_code == 200 and r.headers["etag"] == '"2"'
    assert (r.json()["description"], r.json()["phase"], r.json()["status"]) == ("new", "build", "inactive")
    stale = await client.patch(url, json={"description": "again"}, headers={**h, "If-Match": '"1"'})
    assert stale.status_code == 412
    assert (await client.get(url, headers=h)).json()["description"] == "new"  # stale write changed nothing
    rows = await audit(engine, "project.update", uuid.UUID(pid))
    assert len(rows) == 1 and rows[0][1] == {"fields": ["description", "phase", "status"]}  # field NAMES only


async def test_patch_validation_conflicts_and_permissions(client, issuer, world):
    p1, p2 = (await create(client, issuer, world)).json(), (await create(client, issuer, world)).json()
    h = {**H(issuer, world, "sysadm"), "If-Match": '"1"'}
    assert (await client.patch(f"{PROJECTS}/{p1['id']}", json={}, headers=h)).status_code == 422
    assert (await client.patch(f"{PROJECTS}/{p1['id']}", json={"name": " "}, headers=h)).status_code == 422
    assert (await client.patch(f"{PROJECTS}/{p1['id']}", json={"status": "gone"}, headers=h)).status_code == 422
    assert (await client.patch(f"{PROJECTS}/{p1['id']}", json={"rowVersion": 5, "name": "x"}, headers=h)).status_code == 422
    clash = await client.patch(f"{PROJECTS}/{p1['id']}", json={"name": p2["name"].upper()}, headers=h)
    assert clash.status_code == 409 and "project.name_taken" in clash.text
    one = {**H(issuer, world, "alice"), "If-Match": '"1"'}
    assert (await client.patch(f"{PROJECTS}/{P(world)}", json={"description": "x"}, headers=one)).status_code == 403  # viewer
    assert (
        await client.patch(f"{PROJECTS}/{P(world, 'B')}", json={"description": "x"}, headers=one)
    ).status_code == 404  # not a member
    assert (await client.patch(f"{PROJECTS}/{uuid.uuid4()}", json={"description": "x"}, headers=h)).status_code == 404


# -- delete --------------------------------------------------------------------------------------------------------------
async def test_delete_is_soft_and_hides_the_project_everywhere(client, issuer, world, engine):
    pid = (await create(client, issuer, world)).json()["id"]
    h = H(issuer, world, "sysadm")
    assert (await client.delete(f"{PROJECTS}/{pid}", headers=h)).status_code == 412  # If-Match required
    assert (await client.delete(f"{PROJECTS}/{pid}", headers={**h, "If-Match": '"7"'})).status_code == 412
    assert (await client.delete(f"{PROJECTS}/{pid}", headers={**h, "If-Match": '"1"'})).status_code == 204
    assert (await client.get(f"{PROJECTS}/{pid}", headers=h)).status_code == 404
    assert pid not in [p["id"] for p in (await client.get(PROJECTS, headers=h)).json()["items"]]
    assert (await client.delete(f"{PROJECTS}/{pid}", headers={**h, "If-Match": '"2"'})).status_code == 404
    async with engine.connect() as c:  # soft: the row is still there
        assert (await c.execute(text("select deleted_at is not null from projects where id=:p"), {"p": pid})).scalar_one() is True
    assert len(await audit(engine, "project.delete", uuid.UUID(pid))) == 1


async def test_delete_needs_permission_and_is_refused_while_runs_are_in_progress(client, issuer, world, cfg, engine):
    one = {**H(issuer, world, "alice"), "If-Match": '"1"'}
    assert (await client.delete(f"{PROJECTS}/{P(world)}", headers=one)).status_code == 403
    wid = await publish(client, issuer, world)
    rid = (await client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn"))).json()["id"]  # queued run
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))).headers["etag"]
    r = await client.delete(f"{PROJECTS}/{P(world)}", headers={**H(issuer, world, "quinn"), "If-Match": ver})
    assert r.status_code == 409 and "project.has_active_runs" in r.text
    assert (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))).status_code == 200  # nothing changed
    await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))
    async with engine.begin() as c:
        await c.execute(text("update runs set status='cancelled', finished_at=now() where id=:i"), {"i": rid})
    assert (
        await client.delete(f"{PROJECTS}/{P(world)}", headers={**H(issuer, world, "quinn"), "If-Match": ver})
    ).status_code == 204


async def test_submit_rechecks_deletion_after_taking_the_project_lock(client, issuer, world, cfg, engine):
    """A real, active workflow in a project deleted after authorisation: without the re-check a run would be created."""
    from nexus.application import run_service
    from nexus.core.errors import NotFoundError

    wid = await publish(client, issuer, world)
    async with engine.begin() as c:
        await c.execute(text("update projects set deleted_at = now() where id = :p"), {"p": P(world)})
    async with engine.connect() as c:
        try:
            await run_service.submit(
                c,
                actor=uuid.UUID(world.ids["users"]["quinn"]),
                project_id=uuid.UUID(P(world)),
                workflow_id=uuid.UUID(wid),
                instruction="x",
                inputs={"topic": "t"},
                requested_budget=None,
                idempotency_key=None,
                queue="runs",
                max_attempts=3,
            )
            raise AssertionError("submit into a deleted project must fail")
        except NotFoundError:
            pass
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from runs where project_id=:p"), {"p": P(world)})).scalar_one() == 0


async def test_delete_and_submit_never_both_win(client, issuer, world, cfg, engine):
    wid = await publish(client, issuer, world)
    ver = (await client.get(f"{PROJECTS}/{P(world)}", headers=H(issuer, world, "quinn"))).headers["etag"]
    barrier = asyncio.Barrier(2)

    async def go(coro_fn):
        await barrier.wait()
        return await coro_fn()

    sub = go(lambda: client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn")))
    dele = go(lambda: client.delete(f"{PROJECTS}/{P(world)}", headers={**H(issuer, world, "quinn"), "If-Match": ver}))
    s, d = await asyncio.gather(sub, dele)
    async with engine.connect() as c:
        runs = (await c.execute(text("select count(*) from runs where project_id=:p"), {"p": P(world)})).scalar_one()
        deleted = (await c.execute(text("select deleted_at is not null from projects where id=:p"), {"p": P(world)})).scalar_one()
    assert not (deleted and runs), (s.status_code, d.status_code, runs, deleted)  # a deleted project never holds a live run
    assert (s.status_code, d.status_code) in {(202, 409), (404, 204)}


async def test_delete_waits_for_a_run_submission_that_holds_the_project_lock(client, issuer, world, engine):
    """Deterministic: while a submit-style transaction holds the per-project run lock, delete must NOT complete."""
    from nexus.application import project_service

    pid = (await create(client, issuer, world)).json()["id"]
    holder = await engine.connect()
    await holder.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"runs:{pid}"})
    async with engine.connect() as c:
        task = asyncio.create_task(
            project_service.delete(
                c, actor=uuid.UUID(world.ids["users"]["sysadm"]), project_id=uuid.UUID(pid), expected_version=1
            )
        )
        await asyncio.sleep(0.5)
        assert not task.done(), "delete ran while a submission held the project run lock"
        await holder.commit()
        await asyncio.wait_for(task, 5)
    await holder.close()


async def test_delete_and_membership_changes_bump_the_authorisation_epoch(client, issuer, world, engine):
    pid = (await create(client, issuer, world)).json()["id"]

    async def epoch():
        async with engine.connect() as c:
            return (await c.execute(text("select authz_epoch from projects where id=:p"), {"p": pid})).scalar_one()

    before = await epoch()
    assert (
        await client.delete(f"{PROJECTS}/{pid}", headers={**H(issuer, world, "sysadm"), "If-Match": '"1"'})
    ).status_code == 204
    assert await epoch() == before + 1
