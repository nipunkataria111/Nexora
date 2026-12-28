"""Skill duplicate, non-executing test, and per-agent skill detail."""

import uuid

from sqlalchemy import text

from nexus.application import skill_service
from nexus.domain.skill_contract import parse_skill_ref
from tests.api.test_agents_api import agents, mk
from tests.api.test_skills_api import LIB, active_skill, cleanup, mk_skill, update_body  # noqa: F401  (cleanup is autouse)
from tests.api.test_tools_api import H


def _uuid(skill_id: str) -> str:
    """GET /skills returns the C# id (skill-<hex>); raw SQL needs the UUID."""
    return str(parse_skill_ref(skill_id))


# -- duplicate -----------------------------------------------------------------------------------------------------------
async def test_duplicate_copies_content_and_is_reviewed_automatically(client, issuer, world, engine):
    src = await active_skill(client, issuer, world, body="THE-BODY", category="ops")
    r = await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-1"}, headers=H(issuer, world, "sysadm"))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"] != src["id"] and d["name"] == "tst-skill-dup-1" and d["status"] == "draft" and d["category"] == "ops"
    assert r.headers["location"].endswith(d["id"]) and "etag" in r.headers
    async with engine.connect() as c:
        v = await skill_service.get_version(c, uuid.UUID(d["id"]), 1)
    assert v["body"] == "THE-BODY" and v["reviewed"] is True and v["reviewed_by"] == uuid.UUID(world.ids["users"]["sysadm"])
    assert v["provenance"] == f"duplicated from skill {src['id']} v1"
    assert d["currentVersion"] == 1  # current at once: there is no review step
    async with engine.connect() as c:
        assert (
            await c.execute(
                text("select count(*) from audit_logs where action='skill.duplicate' and target_id=:t"), {"t": d["id"]}
            )
        ).scalar_one() == 1
    got = (await client.get(f"{LIB}/{d['id']}", headers=H(issuer, world, "sysadm"))).json()
    assert got["reviewed"] is True


async def test_duplicate_uses_the_current_version(client, issuer, world, engine):
    src = await active_skill(client, issuer, world, body="V1")
    await update_body(client, issuer, world, src["id"], "V2-LATEST")
    d = (
        await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-2"}, headers=H(issuer, world, "sysadm"))
    ).json()
    async with engine.connect() as c:
        v = await skill_service.get_version(c, uuid.UUID(d["id"]), 1)
    assert (v["body"], v["provenance"]) == ("V2-LATEST", f"duplicated from skill {src['id']} v2")


async def test_duplicate_rules(client, issuer, world):
    src = await mk_skill(client, issuer, world)
    h = H(issuer, world, "sysadm")
    ok = await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-3"}, headers=h)
    assert ok.status_code == 201  # a draft (never activated) source can be duplicated
    assert (await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-3"}, headers=h)).status_code == 409
    assert (await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": ""}, headers=h)).status_code == 422
    assert (await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "x" * 121}, headers=h)).status_code == 422
    assert (await client.post(f"{LIB}/{src['id']}/duplicate", json={}, headers=h)).status_code == 422
    assert (
        await client.post(f"{LIB}/00000000-0000-0000-0000-000000000009/duplicate", json={"name": "tst-skill-dup-4"}, headers=h)
    ).status_code == 404
    for who in ("alice", "quinn", "useradm"):
        assert (
            await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-5"}, headers=H(issuer, world, who))
        ).status_code == 403, who
    assert (await client.post(f"{LIB}/{src['id']}/duplicate", json={"name": "tst-skill-dup-5"})).status_code == 401


# -- test (non-executing validation) -------------------------------------------------------------------------------------
async def test_skill_test_reports_validity_and_integrity_without_executing(client, issuer, world, engine):
    s = await mk_skill(client, issuer, world, body="# fine\nbody")
    h = H(issuer, world, "sysadm")
    r = await client.post(f"{LIB}/{s['id']}/test", headers=h)
    assert r.status_code == 200
    out = r.json()
    assert (
        out["valid"] is True
        and out["issues"] == []
        and out["hashMatches"] is True
        and out["version"] == 1
        and out["chars"] == len("# fine\nbody")
    )
    # tamper with stored content behind the API's back: integrity failure is reported
    async with engine.begin() as c:
        await c.execute(text("alter table skill_versions disable trigger user"))
        try:
            await c.execute(text("update skill_versions set body = 'tampered' where skill_id = :s"), {"s": _uuid(s["id"])})
        finally:
            await c.execute(text("alter table skill_versions enable trigger user"))
    bad = (await client.post(f"{LIB}/{s['id']}/test", headers=h)).json()
    assert bad["valid"] is False and bad["hashMatches"] is False and any("integrity" in i for i in bad["issues"])


async def test_skill_test_selects_versions_and_checks_permissions(client, issuer, world):
    s = await mk_skill(client, issuer, world)
    h = H(issuer, world, "sysadm")
    await update_body(client, issuer, world, s["id"], "second")
    assert (await client.post(f"{LIB}/{s['id']}/test?version=1", headers=h)).json()["version"] == 1
    assert (await client.post(f"{LIB}/{s['id']}/test", headers=h)).json()["version"] == 2  # current = latest
    assert (await client.post(f"{LIB}/{s['id']}/test?version=9", headers=h)).status_code == 404
    assert (await client.post(f"{LIB}/{s['id']}/test?version=0", headers=h)).status_code == 422
    assert (await client.post(f"{LIB}/00000000-0000-0000-0000-000000000009/test", headers=h)).status_code == 404
    assert (await client.post(f"{LIB}/{s['id']}/test", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.post(f"{LIB}/{s['id']}/test")).status_code == 401


# -- agent skill detail --------------------------------------------------------------------------------------------------
async def test_agent_skill_detail_shows_the_effective_version_only_to_readers_of_that_project(client, issuer, world):
    h = H(issuer, world, "quinn")
    aid = (await mk(client, issuer, world)).json()["id"]
    s = await active_skill(client, issuer, world, body="EFFECTIVE-BODY")
    url = f"{agents(world)}/{aid}/skills"
    assert (await client.get(f"{url}/{s['id']}", headers=h)).status_code == 404  # not attached yet
    await client.put(url, json={"skillId": s["id"]}, headers=h)
    r = await client.get(f"{url}/{s['id']}", headers=H(issuer, world, "alice"))  # viewer has agent:read
    assert r.status_code == 200
    d = r.json()
    assert (
        d["body"] == "EFFECTIVE-BODY"
        and d["effectiveVersion"] == 1
        and d["effectiveReviewed"] is True
        and len(d["bodySha256"]) == 64
    )
    # an update is current immediately, so the detail (what the agent uses) follows it
    await update_body(client, issuer, world, s["id"], "NEWER-BODY")
    d = (await client.get(f"{url}/{s['id']}", headers=h)).json()
    assert (d["body"], d["effectiveVersion"], d["effectiveReviewed"]) == ("NEWER-BODY", 2, True)
    assert (await client.get(f"{url}/{s['id']}", headers=H(issuer, world, "bob"))).status_code == 404  # other project
    assert (await client.get(f"{url}/{s['id']}", headers=H(issuer, world, "assigner"))).status_code == 403  # no agent:read
    other = (await mk(client, issuer, world)).json()["id"]
    assert (
        await client.get(f"{agents(world)}/{other}/skills/{s['id']}", headers=h)
    ).status_code == 404  # attached to a DIFFERENT agent


async def test_agent_skill_detail_follows_a_pinned_version(client, issuer, world):
    h = H(issuer, world, "quinn")
    aid = (await mk(client, issuer, world)).json()["id"]
    s = await active_skill(client, issuer, world, body="V1")
    await update_body(client, issuer, world, s["id"], "V2")
    url = f"{agents(world)}/{aid}/skills"
    await client.put(url, json={"skillId": s["id"]}, headers=h)
    assert (await client.get(f"{url}/{s['id']}", headers=h)).json()["body"] == "V2"  # follows current
    await client.put(url, json={"skillId": s["id"], "pinnedVersion": 1}, headers=h)
    d = (await client.get(f"{url}/{s['id']}", headers=h)).json()
    assert (d["body"], d["effectiveVersion"]) == ("V1", 1)  # pinned


async def test_duplicate_needs_manage_not_just_read(client, issuer, world, engine):
    s = await mk_skill(client, issuer, world)
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text(
                    "insert into roles (name, normalized_name, scope) values ('tst-skillread','tst-skillread','system') returning id"
                )
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'system',id,'system' "
                "from permissions where code='skill:read'"
            ),
            {"r": rid},
        )
        await c.execute(
            text("insert into system_role_assignments (user_id, role_id) values (:u,:r)"),
            {"u": world.ids["users"]["carol"], "r": rid},
        )
    reader = H(issuer, world, "carol")
    assert (await client.post(f"{LIB}/{s['id']}/test", headers=reader)).status_code == 200  # may read / test
    assert (await client.post(f"{LIB}/{s['id']}/duplicate", json={"name": "tst-skill-dup-9"}, headers=reader)).status_code == 403


async def test_skill_test_flags_content_that_breaks_the_rules_even_if_the_hash_matches(client, issuer, world, engine):
    import hashlib

    s = await mk_skill(client, issuer, world)
    bad = "line\x01with a control character"
    async with engine.begin() as c:
        await c.execute(text("alter table skill_versions disable trigger user"))
        try:
            await c.execute(
                text("update skill_versions set body=:b, body_sha256=:h where skill_id=:s"),
                {"b": bad, "h": hashlib.sha256(bad.encode()).hexdigest(), "s": _uuid(s["id"])},
            )
        finally:
            await c.execute(text("alter table skill_versions enable trigger user"))
    out = (await client.post(f"{LIB}/{s['id']}/test", headers=H(issuer, world, "sysadm"))).json()
    assert out["valid"] is False and out["hashMatches"] is True and any("control characters" in i for i in out["issues"])
