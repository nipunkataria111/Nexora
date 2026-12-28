import uuid

import pytest
from sqlalchemy import text

from nexus.application import skill_service
from nexus.core.errors import NotFoundError
from nexus.domain.skill_contract import parse_skill_ref
from nexus.maf.skills import load_agent_skill_records
from tests.api.test_agents_api import agents, mk
from tests.api.test_tools_api import H

LIB = "/api/v1/skills"


def sbody(**kw):
    return {"name": f"tst-skill-{uuid.uuid4().hex[:8]}", "description": "d", "body": "# Steps\nDo the thing.", **kw}


def multipart(fields: dict, files: list | None = None) -> list:
    """httpx multipart parts for the C# contract: PascalCase text fields + optional `documents` files."""
    parts: list = []
    for k, v in fields.items():
        for item in v if isinstance(v, list) else [v]:
            parts.append((k, (None, str(item).lower() if isinstance(item, bool) else str(item))))
    return parts + list(files or [])


def cs_fields(**kw) -> dict:
    """sbody() keys mapped to the C# CreateSkillRequest field names."""
    return {k[:1].upper() + k[1:]: v for k, v in sbody(**kw).items()}


@pytest.fixture(autouse=True)
async def cleanup(engine, world):  # depends on world: torn down before users are deleted
    yield
    async with engine.begin() as c:
        await c.execute(text("delete from agent_skills where project_id in (select id from projects where name like 'proj-%')"))
        await c.execute(text("update skills set current_version_id = null where name like 'tst-skill-%'"))
        await c.execute(text("delete from skills where scope = 'agent_copy' and name like 'tst-skill-%'"))
        await c.execute(text("delete from skills where name like 'tst-skill-%'"))


async def mk_skill(client, issuer, world, **kw):
    """Creates through the C# contract (POST multipart), returns the Python library view used by the other endpoints."""
    r = await client.post(LIB, files=multipart(cs_fields(**kw)), headers=H(issuer, world, "sysadm"))
    assert r.status_code == 201, r.text
    got = await client.get(f"{LIB}/{r.json()['id']}", headers=H(issuer, world, "sysadm"))
    assert got.status_code == 200, got.text
    return got.json()


async def etag(client, issuer, world, skill_id) -> str:
    return (await client.get(f"{LIB}/{skill_id}", headers=H(issuer, world, "sysadm"))).headers["ETag"]


async def active_skill(client, issuer, world, **kw):
    """A library skill ready to attach: created (reviewed automatically) and activated. No review step exists."""
    s = await mk_skill(client, issuer, world, **kw)
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, s["id"])}
    r = await client.patch(f"{LIB}/{s['id']}", json={"status": "active"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def update_body(client, issuer, world, skill_id, body: str):
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, skill_id)}
    r = await client.patch(f"{LIB}/{skill_id}", json={"body": body}, headers=h)
    assert r.status_code == 200, r.text
    return r


async def effective(engine, agent_id):
    async with engine.connect() as c:
        return [r.body for r in await load_agent_skill_records(c, uuid.UUID(agent_id))]


# -- library -------------------------------------------------------------------------------------------------------------
async def test_library_requires_system_permissions(client, issuer, world):
    for who in ("alice", "quinn", "useradm", "dave"):
        assert (await client.post(LIB, json=sbody(), headers=H(issuer, world, who))).status_code in (401, 403), who
        assert (await client.get(LIB, headers=H(issuer, world, who))).status_code in (401, 403), who
    s = await mk_skill(client, issuer, world)
    assert (await client.get(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm2"))).status_code == 200


async def test_read_only_role_cannot_manage(client, issuer, world, engine):
    """skill:read != skill:manage: a reader can read but not create, update content or delete."""
    async with engine.begin() as c:
        rid = str(uuid.uuid4())
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i, :n, :n, 'system')"),
            {"i": rid, "n": "tst-skillreader"},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r, 'system', id, "
                "'system' from permissions where code = 'skill:read'"
            ),
            {"r": rid},
        )
        await c.execute(
            text("insert into system_role_assignments (user_id, role_id) values (:u, :r)"),
            {"u": world.ids["users"]["target"], "r": rid},
        )
    s = await mk_skill(client, issuer, world)
    h = H(issuer, world, "target")
    assert (await client.get(f"{LIB}/{s['id']}", headers=h)).status_code == 200
    assert (await client.post(LIB, json=sbody(), headers=h)).status_code == 403
    assert (await client.patch(f"{LIB}/{s['id']}", json={"body": "x"}, headers={**h, "If-Match": '"1"'})).status_code == 403
    assert (await client.delete(f"{LIB}/{s['id']}", headers=h)).status_code == 403


async def test_new_skill_is_reviewed_and_current_without_any_review_step(client, issuer, world, engine):
    s = await mk_skill(client, issuer, world)
    assert s["status"] == "Draft" and s["reviewed"] is True and s["hasCode"] is False
    async with engine.connect() as c:
        v = await skill_service.get_version(c, parse_skill_ref(s["id"]), 1)
        sk = await skill_service.get_skill(c, parse_skill_ref(s["id"]))
    assert v["reviewed"] is True and v["reviewed_by"] == uuid.UUID(world.ids["users"]["sysadm"]) and v["reviewed_at"]
    assert sk["current_version"] == 1
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, s["id"])}
    r = await client.patch(f"{LIB}/{s['id']}", json={"status": "active"}, headers=h)
    assert r.status_code == 200 and r.json()["currentVersion"] == 1  # activatable at once: nothing awaits review


async def test_review_and_version_endpoints_are_not_registered(client, issuer, world):
    s = await mk_skill(client, issuer, world)
    sid, base = s["id"], f"/api/v1/projects/{uuid.uuid4()}/agents/{uuid.uuid4()}/skills/{s['id']}"
    for who in ("sysadm", "sysadm2"):
        h = H(issuer, world, who)
        assert (await client.post(f"{LIB}/{sid}/versions/1/review", headers=h)).status_code == 404
        assert (await client.get(f"{LIB}/{sid}/versions", headers=h)).status_code == 404
        assert (await client.post(f"{LIB}/{sid}/versions", json={"body": "x"}, headers=h)).status_code == 404
        assert (await client.get(f"{LIB}/{sid}/versions/1", headers=h)).status_code == 404
        assert (await client.post(f"{base}/versions", json={"body": "x"}, headers=h)).status_code == 404
        assert (await client.get(f"{base}/versions", headers=h)).status_code == 404
        assert (await client.post(f"{base}/versions/1/review", headers=h)).status_code == 404
    paths = (await client.get("/api/v1/openapi.json")).json()["paths"]
    skill_paths = [p for p in paths if "/skills" in p]
    assert skill_paths and not [p for p in skill_paths if "/versions" in p or "review" in p]
    assert not [
        n for n in (await client.get("/api/v1/openapi.json")).json()["components"]["schemas"] if n in ("VersionIn", "VersionOut")
    ]


async def test_update_appends_internal_versions_and_keeps_history(client, issuer, world, engine):
    s = await active_skill(client, issuer, world)
    sid = uuid.UUID(s["id"])
    await update_body(client, issuer, world, s["id"], "v2 text")
    got = await client.get(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm"))
    assert (got.json()["body"], got.json()["reviewed"], got.json()["version"]) == ("v2 text", True, "2.0.0")
    # metadata-only update and an unchanged body create no version
    h = {**H(issuer, world, "sysadm"), "If-Match": got.headers["ETag"]}
    assert (await client.patch(f"{LIB}/{s['id']}", json={"description": "new", "body": "v2 text"}, headers=h)).status_code == 200
    async with engine.connect() as c:
        assert (await skill_service.get_skill(c, sid))["current_version"] == 2  # the new version is current at once
        history = await skill_service.list_versions(c, sid)
        v1 = await skill_service.get_version(c, sid, 1)
        v2 = await skill_service.get_version(c, sid, 2)
    assert [v["version"] for v in history] == [2, 1] and all(v["reviewed"] for v in history)
    assert v1["body"].startswith("# Steps") and v2["body"] == "v2 text"  # history stays readable internally
    async with engine.connect() as c:
        with pytest.raises(NotFoundError):
            await skill_service.get_version(c, sid, 9)
    async with engine.begin() as c:
        with pytest.raises(Exception, match="immutable"):
            await c.execute(
                text("update skill_versions set body = 'tampered' where skill_id = :s and version = 1"), {"s": s["id"]}
            )


async def test_frontmatter_rules_still_apply_to_updates(client, issuer, world):
    s = await mk_skill(client, issuer, world)
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, s["id"])}
    r = await client.patch(f"{LIB}/{s['id']}", json={"frontmatter": {"allowed-tools": ["x"]}}, headers=h)
    assert r.status_code == 422  # a skill cannot grant tools, with or without review


async def test_names_unique_case_insensitively_and_stale_etag_rejected(client, issuer, world):
    s = await mk_skill(client, issuer, world, name="tst-skill-Dup")
    dup = await client.post(LIB, files=multipart(cs_fields(name="TST-SKILL-dup")), headers=H(issuer, world, "sysadm"))
    assert dup.status_code == 409  # Python-only rule (unique library names); C# accepts duplicate names
    h = H(issuer, world, "sysadm")
    assert (await client.patch(f"{LIB}/{s['id']}", json={"description": "x"}, headers=h)).status_code == 412
    assert (
        await client.patch(f"{LIB}/{s['id']}", json={"description": "x"}, headers={**h, "If-Match": '"7"'})
    ).status_code == 412
    assert (
        await client.patch(f"{LIB}/{s['id']}", json={"description": "x"}, headers={**h, "If-Match": '"1"'})
    ).status_code == 200


async def test_concurrent_content_updates_never_duplicate_version_numbers(client, issuer, world, engine):
    import asyncio

    s = await mk_skill(client, issuer, world)
    h = {**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, s["id"])}
    res = await asyncio.gather(*[client.patch(f"{LIB}/{s['id']}", json={"body": f"b{i}"}, headers=h) for i in range(6)])
    assert sorted(r.status_code for r in res) == [200] + [412] * 5  # the row lock + If-Match serialise writers
    async with engine.connect() as c:
        assert [v["version"] for v in await skill_service.list_versions(c, parse_skill_ref(s["id"]))] == [2, 1]


# -- agent attachment ----------------------------------------------------------------------------------------------------
async def test_active_library_skills_reach_the_agent_without_review(client, issuer, world, engine):
    h = H(issuer, world, "quinn")
    aid = (await mk(client, issuer, world)).json()["id"]
    url = f"{agents(world)}/{aid}/skills"
    draft = await mk_skill(client, issuer, world)
    assert (await client.put(url, json={"skillId": draft["id"]}, headers=h)).status_code == 404  # draft: not active yet
    ok = await active_skill(client, issuer, world, body="V1-BODY")
    assert (await client.put(url, json={"skillId": ok["id"]}, headers=h)).status_code == 204
    assert await effective(engine, aid) == ["V1-BODY"]
    # an update is live for the agent immediately (no review gate); a pinned agent stays on its version
    await update_body(client, issuer, world, ok["id"], "V2-BODY")
    assert await effective(engine, aid) == ["V2-BODY"]
    assert (await client.put(url, json={"skillId": ok["id"], "pinnedVersion": 1}, headers=h)).status_code == 204
    assert await effective(engine, aid) == ["V1-BODY"]
    assert (await client.put(url, json={"skillId": ok["id"], "pinnedVersion": 9}, headers=h)).status_code == 422
    listed = (await client.get(url, headers=h)).json()["items"]
    assert [(i["effectiveVersion"], i["effectiveReviewed"]) for i in listed] == [(1, True)]
    # inactive library skill disappears from the agent
    await client.patch(
        f"{LIB}/{ok['id']}",
        json={"status": "inactive"},
        headers={**H(issuer, world, "sysadm"), "If-Match": await etag(client, issuer, world, ok["id"])},
    )
    assert await effective(engine, aid) == []


async def test_agent_skill_permissions_and_isolation(client, issuer, world):
    s = await active_skill(client, issuer, world)
    aid = (await mk(client, issuer, world)).json()["id"]
    url = f"{agents(world)}/{aid}/skills"
    assert (await client.put(url, json={"skillId": s["id"]}, headers=H(issuer, world, "alice"))).status_code == 403  # viewer
    assert (await client.put(url, json={"skillId": s["id"]}, headers=H(issuer, world, "bob"))).status_code == 404  # other project
    assert (await client.put(url, json={"skillId": s["id"], "extra": 1}, headers=H(issuer, world, "quinn"))).status_code == 422
    assert (await client.get(url, headers=H(issuer, world, "alice"))).status_code == 200
    assert (await client.get(url, headers=H(issuer, world, "bob"))).status_code == 404


async def test_library_skill_in_use_cannot_be_deleted(client, issuer, world):
    s = await active_skill(client, issuer, world)
    aid = (await mk(client, issuer, world)).json()["id"]
    await client.put(f"{agents(world)}/{aid}/skills", json={"skillId": s["id"]}, headers=H(issuer, world, "quinn"))
    assert (await client.delete(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm"))).status_code == 409
    await client.delete(f"{agents(world)}/{aid}/skills/{s['id']}", headers=H(issuer, world, "quinn"))
    assert (await client.delete(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm"))).status_code == 204
    assert (await client.get(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm"))).status_code == 404


# -- copies --------------------------------------------------------------------------------------------------------------
async def test_copy_is_reviewed_and_current_with_internal_history(client, issuer, world, engine):
    s = await active_skill(client, issuer, world, body="ORIGINAL")
    aid = (await mk(client, issuer, world)).json()["id"]
    q = H(issuer, world, "quinn")
    c = await client.post(f"{agents(world)}/{aid}/skills/copies", json={"skillId": s["id"]}, headers=q)
    assert c.status_code == 201
    cid = uuid.UUID(c.json()["skillId"])
    assert await effective(engine, aid) == ["ORIGINAL"]
    assert (await client.post(f"{agents(world)}/{aid}/skills/copies", json={"skillId": s["id"]}, headers=q)).status_code == 409
    detail = (await client.get(f"{agents(world)}/{aid}/skills/{cid}", headers=q)).json()
    assert (detail["effectiveVersion"], detail["effectiveReviewed"], detail["body"]) == (1, True, "ORIGINAL")
    async with engine.connect() as conn:
        pid = (await conn.execute(text("select project_id from skills where id = :i"), {"i": cid})).scalar_one()
        vs = await skill_service.list_versions(conn, cid, project_id=pid, agent_id=uuid.UUID(aid))
        with pytest.raises(NotFoundError):  # a copy's history is only reachable through its own project + agent
            await skill_service.list_versions(conn, cid)
    assert [(v["version"], v["reviewed"]) for v in vs] == [(1, True)]
    assert vs[0]["provenance"].startswith("copied from skill") and vs[0]["reviewed_by"] == uuid.UUID(world.ids["users"]["quinn"])


async def test_a_copy_is_invisible_outside_its_agent_and_project(client, issuer, world):
    s = await active_skill(client, issuer, world)
    aid = (await mk(client, issuer, world)).json()["id"]
    q = H(issuer, world, "quinn")
    cid = (await client.post(f"{agents(world)}/{aid}/skills/copies", json={"skillId": s["id"]}, headers=q)).json()["skillId"]
    assert (await client.get(f"{LIB}/{cid}", headers=H(issuer, world, "sysadm"))).status_code == 404  # not a library skill
    other = (await mk(client, issuer, world)).json()["id"]
    assert (await client.get(f"{agents(world)}/{other}/skills/{cid}", headers=q)).status_code == 404  # other agent
    assert (await client.get(f"{agents(world)}/{aid}/skills/{cid}", headers=H(issuer, world, "bob"))).status_code == 404
    lst = (await client.get(LIB, headers=H(issuer, world, "sysadm"))).json()["items"]
    assert f"skill-{uuid.UUID(cid).hex}" not in [i["id"] for i in lst]
    # detaching the copy removes it from the agent
    assert (await client.delete(f"{agents(world)}/{aid}/skills/{cid}", headers=q)).status_code == 204
    assert (await client.delete(f"{LIB}/{s['id']}", headers=H(issuer, world, "sysadm"))).status_code == 204


async def test_audit_rows_exist_for_create_update_and_internal_versions(client, issuer, world, engine):
    s = await active_skill(client, issuer, world)
    await update_body(client, issuer, world, s["id"], "audited v2")
    async with engine.connect() as c:
        acts = {r[0] for r in (await c.execute(text("select action from audit_logs where target_id = :t"), {"t": s["id"]})).all()}
    assert {"skill.create", "skill.update", "skill.version_create"} <= acts and "skill.version_review" not in acts
