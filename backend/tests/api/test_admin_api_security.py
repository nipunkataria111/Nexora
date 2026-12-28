"""Security properties of the project / membership / directory APIs (real API + DB)."""

import uuid

import pytest
from sqlalchemy import text

from tests.api.test_members_api import M, role_id, uid
from tests.api.test_tools_api import H, P

PROJ = "/api/v1/projects"
ATTACK = ["'; drop table users; --", "' or '1'='1", "%' or 1=1 --", "\\", "_", "\x00", "a" * 100]


@pytest.mark.parametrize("payload", ATTACK)
async def test_search_parameters_are_inert(client, issuer, world, engine, payload):
    for url, who in (
        (f"{PROJ}?search=", "alice"),
        (f"{M(world)}?search=", "alice"),
        ("/api/v1/admin/users?search=", "useradm"),
        ("/api/v1/roles?search=", "roleman"),
    ):
        r = await client.get(url + payload.replace("\x00", ""), headers=H(issuer, world, who))
        assert r.status_code == 200, (url, payload, r.text)
        if payload in ("'; drop table users; --", "' or '1'='1", "%' or 1=1 --", "\\"):
            assert r.json()["items"] == [], (url, payload)  # nothing matched, nothing leaked
        if payload == "_":  # a LITERAL underscore: only names that contain one
            for item in r.json()["items"]:
                assert "_" in (item.get("name") or item.get("displayName") or ""), (url, item)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from users"))).scalar_one() > 0  # the table is still there


async def test_every_mutating_endpoint_rejects_missing_or_wrong_credentials(client, issuer, world):
    calls = [
        ("POST", PROJ, {"name": "x"}),
        ("PATCH", f"{PROJ}/{P(world)}", {"description": "x"}),
        ("DELETE", f"{PROJ}/{P(world)}", None),
        ("POST", M(world), {"userId": uid(world, "carol")}),
        ("PUT", f"{M(world)}/{uid(world, 'carol')}", {"roleIds": []}),
        ("DELETE", f"{M(world)}/{uid(world, 'alice')}", None),
    ]
    for method, url, body in calls:
        r = await client.request(method, url, json=body)
        assert r.status_code == 401, (method, url)
        r = await client.request(method, url, json=body, headers={"Authorization": "Bearer not-a-token"})
        assert r.status_code == 401, (method, url)
    # a valid user with NO membership gets 404 (existence is not revealed), never 403, on project-scoped mutations
    for method, url, body in calls[1:]:
        r = await client.request(method, url, json=body, headers={**H(issuer, world, "carol"), "If-Match": '"1"'})
        assert r.status_code == 404, (method, url, r.status_code)


async def test_cross_project_ids_are_never_honoured(client, issuer, world, engine):
    """quinn administers A only. B's members/roles must be unreachable through A's URLs, and A's admin cannot touch B."""
    q = H(issuer, world, "quinn")
    assert (await client.get(M(world, "B"), headers=q)).status_code == 404
    assert (await client.delete(f"{M(world, 'B')}/{uid(world, 'bob')}", headers=q)).status_code == 404
    assert (await client.put(f"{M(world, 'B')}/{uid(world, 'quinn')}", json={"roleIds": []}, headers=q)).status_code == 404
    # bob (member of B only) is not removable via A's URL: the membership lookup is project-scoped
    assert (await client.delete(f"{M(world)}/{uid(world, 'bob')}", headers=q)).status_code == 404
    async with engine.connect() as c:
        assert (
            await c.execute(
                text("select count(*) from project_memberships where project_id=:p and user_id=:u"),
                {"p": P(world, "B"), "u": uid(world, "bob")},
            )
        ).scalar_one() == 1


async def test_no_privilege_escalation_through_member_apis(client, issuer, world, engine):
    admin = await role_id(engine, "project_admin")
    # a viewer cannot make themselves (or anyone) admin, whatever route they try
    a = H(issuer, world, "alice")
    assert (await client.put(f"{M(world)}/{uid(world, 'alice')}", json={"roleIds": [admin]}, headers=a)).status_code == 403
    assert (await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [admin]}, headers=a)).status_code == 403
    async with engine.connect() as c:
        assert (
            await c.execute(
                text(
                    "select count(*) from project_member_roles mr join project_memberships m on m.id=mr.membership_id "
                    "where m.user_id=:u and mr.role_id=:r"
                ),
                {"u": uid(world, "alice"), "r": admin},
            )
        ).scalar_one() == 0
    # a suspended member keeps no access and cannot act
    assert (await client.get(M(world), headers=H(issuer, world, "erin"))).status_code == 404
    # a system-scope role can never be attached to a project member
    sysrole = await role_id(engine, "system_admin", "system")
    assert (
        await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": [sysrole]}, headers=H(issuer, world, "quinn"))
    ).status_code == 422


async def test_project_creation_does_not_grant_anyone_else_anything(client, issuer, world, engine):
    r = await client.post(PROJ, json={"name": f"sec-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, "sysadm"))
    pid = r.json()["id"]
    async with engine.connect() as c:
        users = {
            str(x[0])
            for x in (await c.execute(text("select user_id from project_memberships where project_id=:p"), {"p": pid})).all()
        }
    assert users == {uid(world, "sysadm")}  # only the creator, nobody else (not other admins)
    assert (
        await client.get(f"{PROJ}/{pid}", headers=H(issuer, world, "sysadm2"))
    ).status_code == 200  # another system admin reaches it (N-58) without becoming a member
    assert (await client.get(f"{PROJ}/{pid}", headers=H(issuer, world, "useradm"))).status_code == 404


async def test_responses_never_contain_secrets_or_internals(client, issuer, world):
    bodies = [
        (await client.get(PROJ, headers=H(issuer, world, "alice"))).text,
        (await client.get(M(world), headers=H(issuer, world, "alice"))).text,
        (await client.get("/api/v1/admin/users", headers=H(issuer, world, "useradm"))).text,
        (await client.get("/api/v1/roles", headers=H(issuer, world, "roleman"))).text,
    ]
    for i, b in enumerate(bodies):
        for forbidden in ("password", "authz_epoch", "authzepoch", "row_version", "legacy", *(("secret",) if i != 3 else ())):
            assert forbidden not in b.lower(), forbidden  # (role bodies list permission CODES such as secret:manage)


async def test_malformed_ids_and_cursors_are_422_not_500(client, issuer, world):
    h = H(issuer, world, "quinn")
    assert (await client.get(f"{M(world)}/not-a-uuid/roles", headers=h)).status_code == 422
    assert (await client.put(f"{M(world)}/not-a-uuid", json={"roleIds": []}, headers=h)).status_code == 422
    assert (await client.delete(f"{M(world)}/not-a-uuid", headers=h)).status_code == 422
    assert (await client.get(f"{M(world)}?cursor=%%%", headers=h)).status_code == 422
    assert (await client.get(f"{PROJ}/not-a-uuid", headers=h)).status_code in (404, 422)
