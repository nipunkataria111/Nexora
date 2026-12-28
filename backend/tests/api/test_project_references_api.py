"""Domains, tenants and the project fields that use them (tenantId, domainId, projectManagerId), real API + Postgres."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from nexus.application import project_service, reference_data_service
from nexus.application.reference_data_service import ReferenceKind
from nexus.core.errors import NotFoundError
from tests.api.test_projects_crud_api import PROJECTS, audit, create, uniq
from tests.api.test_tools_api import H

KINDS = (("domain", "/api/v1/domains", "domains"), ("tenant", "/api/v1/tenants", "tenants"))
PREFIX = "tst-ref-"


@pytest.fixture(autouse=True)
async def _clean_reference_rows(engine):
    yield
    async with engine.begin() as c:
        for column, table in (("domain_id", "domains"), ("tenant_id", "tenants")):
            mine = f"select id from {table} where name ilike :p"
            await c.execute(text(f"update projects set {column} = null where {column} in ({mine})"), {"p": PREFIX + "%"})
            await c.execute(text(f"delete from {table} where name ilike :p"), {"p": PREFIX + "%"})


async def read(client, headers, project_id):
    """The project as the list returns it: `GET /projects/{id}` is deliberately narrower and has no references."""
    items = (await client.get(f"{PROJECTS}?limit=200", headers=headers)).json()["items"]
    return next(p for p in items if p["id"] == project_id)


async def add(client, issuer, world, url, name=None):
    r = await client.post(url, json={"name": name or uniq(PREFIX)}, headers=H(issuer, world, "sysadm"))
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize(("kind", "url", "table"), KINDS)
async def test_add_and_list_reference_names(client, issuer, world, engine, kind, url, table):
    name = uniq(PREFIX)
    made = await add(client, issuer, world, url, f"  {name}  ")
    assert made["name"] == name and set(made) == {"id", "name"}
    listed = await client.get(url, headers=H(issuer, world, "alice"))  # any approved caller may read
    assert listed.status_code == 200 and made in listed.json()
    again = await client.post(url, json={"name": name.upper()}, headers=H(issuer, world, "sysadm"))
    assert again.status_code == 409 and f"{kind}.name_taken" in again.text
    async with engine.connect() as c:
        actions = (await c.execute(text("select action from audit_logs where target_id = :t"), {"t": made["id"]})).all()
    assert [a[0] for a in actions] == [f"{kind}.create"]


@pytest.mark.parametrize(("kind", "url", "table"), KINDS)
async def test_reference_names_need_permission_and_validate(client, issuer, world, kind, url, table):
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=H(issuer, world, "dave"))).status_code in (401, 403)  # pending user
    for who in ("alice", "quinn", "useradm"):
        r = await client.post(url, json={"name": uniq(PREFIX)}, headers=H(issuer, world, who))
        assert r.status_code == 403, who
    for bad in ({}, {"name": ""}, {"name": "   "}, {"name": "x" * 121}, {"name": uniq(PREFIX), "id": str(uuid.uuid4())}):
        assert (await client.post(url, json=bad, headers=H(issuer, world, "sysadm"))).status_code == 422, bad


async def test_create_stores_the_references_and_every_read_returns_their_names(client, issuer, world):
    domain = await add(client, issuer, world, "/api/v1/domains")
    tenant = await add(client, issuer, world, "/api/v1/tenants")
    manager = world.ids["users"]["alice"]
    r = await create(client, issuer, world, domainId=domain["id"], tenantId=tenant["id"], projectManagerId=manager)
    assert r.status_code == 201, r.text
    expected = {
        "domainId": domain["id"],
        "domainName": domain["name"],
        "tenantId": tenant["id"],
        "tenantName": tenant["name"],
        "projectManagerId": manager,
        "projectManagerName": "alice",
    }
    h = H(issuer, world, "sysadm")
    pid = r.json()["id"]
    for body in (r.json(), await read(client, h, pid)):
        assert {k: body[k] for k in expected} == expected
    # naming a manager grants no access to the project
    assert (await client.get(f"{PROJECTS}/{pid}", headers=H(issuer, world, "alice"))).status_code == 404


async def test_references_are_optional(client, issuer, world):
    body = (await create(client, issuer, world)).json()
    for field in ("domainId", "domainName", "tenantId", "tenantName", "projectManagerId", "projectManagerName"):
        assert body[field] is None, field


async def test_unknown_or_ineligible_references_are_refused_and_nothing_is_written(client, issuer, world, engine):
    h = H(issuer, world, "sysadm")
    name = uniq()
    for bad in (
        {"domainId": str(uuid.uuid4())},
        {"tenantId": str(uuid.uuid4())},
        {"projectManagerId": str(uuid.uuid4())},
        {"projectManagerId": world.ids["users"]["dave"]},  # pending
        {"domainId": "not-a-uuid"},
    ):
        r = await client.post(PROJECTS, json={"name": name, **bad}, headers=h)
        assert r.status_code == 422, (bad, r.text)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from projects where name = :n"), {"n": name})).scalar_one() == 0
    pid = (await create(client, issuer, world)).json()["id"]
    r = await client.patch(f"{PROJECTS}/{pid}", json={"domainId": str(uuid.uuid4())}, headers={**h, "If-Match": '"1"'})
    assert r.status_code == 422 and "domainId" in r.text
    assert (await client.get(f"{PROJECTS}/{pid}", headers=h)).headers["etag"] == '"1"'
    assert (await read(client, h, pid))["domainId"] is None


async def test_patch_sets_keeps_and_clears_references(client, issuer, world, engine):
    domain = await add(client, issuer, world, "/api/v1/domains")
    manager = world.ids["users"]["target"]
    pid = (await create(client, issuer, world)).json()["id"]
    h = H(issuer, world, "sysadm")
    url = f"{PROJECTS}/{pid}"
    r = await client.patch(url, json={"domainId": domain["id"], "projectManagerId": manager}, headers={**h, "If-Match": '"1"'})
    assert r.status_code == 200, r.text
    assert (r.json()["domainName"], r.json()["projectManagerName"]) == (domain["name"], "target")
    # omitted fields are left alone
    kept = await client.patch(url, json={"description": "d"}, headers={**h, "If-Match": '"2"'})
    assert (kept.json()["domainId"], kept.json()["projectManagerId"]) == (domain["id"], manager)
    # a manager disabled later does not block an edit that resends them unchanged
    async with engine.begin() as c:
        await c.execute(text("update users set status = 'disabled' where id = :u"), {"u": manager})
    resent = await client.patch(url, json={"description": "e", "projectManagerId": manager}, headers={**h, "If-Match": '"3"'})
    assert resent.status_code == 200, resent.text
    cleared = await client.patch(url, json={"domainId": None, "projectManagerId": None}, headers={**h, "If-Match": '"4"'})
    assert (cleared.json()["domainId"], cleared.json()["domainName"], cleared.json()["projectManagerId"]) == (None, None, None)
    again = await client.patch(url, json={"projectManagerId": manager}, headers={**h, "If-Match": '"5"'})
    assert again.status_code == 422  # choosing a disabled user anew is refused
    rows = await audit(engine, "project.update", uuid.UUID(pid))
    assert ["domain_id", "project_manager_id"] in [row[1]["fields"] for row in rows]


@pytest.mark.parametrize(("kind", "url", "table"), KINDS)
async def test_delete_removes_an_unused_entry(client, issuer, world, engine, kind, url, table):
    made = await add(client, issuer, world, url)
    one = f"{url}/{made['id']}"
    assert (await client.delete(one)).status_code == 401
    for who in ("alice", "quinn", "useradm"):
        assert (await client.delete(one, headers=H(issuer, world, who))).status_code == 403, who
    h = H(issuer, world, "sysadm")
    assert made in (await client.get(url, headers=h)).json()  # the refused calls removed nothing
    assert (await client.delete(one, headers=h)).status_code == 204
    assert made not in (await client.get(url, headers=h)).json()
    assert (await client.delete(one, headers=h)).status_code == 404
    assert (await client.delete(f"{url}/{uuid.uuid4()}", headers=h)).status_code == 404
    assert (await client.delete(f"{url}/not-a-uuid", headers=h)).status_code == 422
    async with engine.connect() as c:
        rows = (await c.execute(text("select action from audit_logs where target_id = :t order by id"), {"t": made["id"]})).all()
    assert [r[0] for r in rows] == [f"{kind}.create", f"{kind}.delete"]


@pytest.mark.parametrize(("kind", "url", "table"), KINDS)
async def test_delete_is_refused_while_a_project_uses_the_entry(client, issuer, world, engine, kind, url, table):
    made = await add(client, issuer, world, url)
    field = f"{kind}Id"
    pid = (await create(client, issuer, world, **{field: made["id"]})).json()["id"]
    h = H(issuer, world, "sysadm")
    one = f"{url}/{made['id']}"
    refused = await client.delete(one, headers=h)
    assert refused.status_code == 409 and f"{kind}.in_use" in refused.text
    # an archived project still shows its labels, so it counts too
    archived = await client.patch(f"{PROJECTS}/{pid}", json={"status": "archived"}, headers={**h, "If-Match": '"1"'})
    assert archived.status_code == 200
    assert (await client.delete(one, headers=h)).status_code == 409
    assert made in (await client.get(url, headers=h)).json()


@pytest.mark.parametrize(("kind", "url", "table"), KINDS)
async def test_a_deleted_project_does_not_block_the_delete(client, issuer, world, engine, kind, url, table):
    made = await add(client, issuer, world, url)
    pid = (await create(client, issuer, world, **{f"{kind}Id": made["id"]})).json()["id"]
    h = H(issuer, world, "sysadm")
    assert (await client.delete(f"{PROJECTS}/{pid}", headers={**h, "If-Match": '"1"'})).status_code == 204
    assert (await client.delete(f"{url}/{made['id']}", headers=h)).status_code == 204
    async with engine.connect() as c:
        left = (await c.execute(text(f"select {kind}_id from projects where id = :p"), {"p": pid})).scalar_one()
        details = (
            await c.execute(
                text("select details from audit_logs where target_id = :t and action = :a"),
                {"t": made["id"], "a": f"{kind}.delete"},
            )
        ).scalar_one()
    assert left is None and details["clearedFromDeletedProjects"] == [pid]


async def test_delete_waits_for_a_project_being_saved_with_the_entry(client, issuer, world, engine):
    """Deterministic: while a transaction that checked the entry is still open, deleting it must NOT complete."""
    made = await add(client, issuer, world, "/api/v1/domains")
    item = uuid.UUID(made["id"])
    actor = uuid.UUID(world.ids["users"]["sysadm"])
    async with engine.connect() as saver, engine.connect() as deleter:
        await project_service._check_references(saver, {"domain_id": item})
        task = asyncio.create_task(reference_data_service.delete(deleter, actor=actor, kind=ReferenceKind.DOMAIN, item_id=item))
        await asyncio.sleep(0.5)
        assert not task.done(), "the entry was deleted while a project save was relying on it"
        await saver.commit()
        await asyncio.wait_for(task, 5)
    async with engine.connect() as c:
        with pytest.raises(NotFoundError):
            await reference_data_service.delete(c, actor=actor, kind=ReferenceKind.DOMAIN, item_id=item)
