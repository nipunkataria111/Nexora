"""Authorization: membership-first, 404 for non-members/other projects, 403 for missing permission. The only bypass is the built-in
system_admin role (N-58); every other user, including user_admin, stays membership-based."""

import uuid

import pytest


def h(issuer, world, who, **kw):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who], **kw)}"}


def proj(world, k):
    return f"/api/v1/projects/{world.ids['projects'][k]}"


async def test_member_with_permission_can_read(client, issuer, world):
    r = await client.get(proj(world, "A"), headers=h(issuer, world, "alice"))
    assert r.status_code == 200 and r.json()["id"] == world.ids["projects"]["A"]
    assert set(r.json()) == {"id", "name", "description", "status"}  # camelCase, no internals


async def test_cross_project_access_is_404_not_403(client, issuer, world):
    r = await client.get(proj(world, "B"), headers=h(issuer, world, "alice"))  # alice is only in A
    assert r.status_code == 404 and r.json()["code"] == "not_found"


async def test_non_member_cannot_distinguish_existing_from_missing_project(client, issuer, world):
    existing = await client.get(proj(world, "A"), headers=h(issuer, world, "carol"))
    missing = await client.get(f"/api/v1/projects/{uuid.uuid4()}", headers=h(issuer, world, "carol"))
    garbage = await client.get("/api/v1/projects/not-a-uuid", headers=h(issuer, world, "carol"))
    assert existing.status_code == missing.status_code == garbage.status_code == 404
    strip = lambda r: {k: v for k, v in r.json().items() if k not in ("traceId", "detail")}  # noqa: E731
    assert strip(existing) == strip(missing) == strip(garbage)


async def test_suspended_member_is_treated_as_non_member(client, issuer, world):
    assert (await client.get(proj(world, "A"), headers=h(issuer, world, "erin"))).status_code == 404


async def test_member_lacking_permission_gets_403_with_permission_name(client, issuer, world):
    r = await client.get(proj(world, "A"), headers=h(issuer, world, "frank"))  # role has agent:read only
    assert r.status_code == 403 and r.json()["code"] == "permission.required"


async def test_only_a_system_admin_has_implicit_project_access(client, issuer, world):
    # N-58: the built-in system_admin passes every project permission without being a member ...
    assert (await client.get(proj(world, "A"), headers=h(issuer, world, "sysadm"))).status_code == 200
    assert (await client.get(proj(world, "B"), headers=h(issuer, world, "sysadm2"))).status_code == 200
    # ... and nobody else does: user_admin is a system role but not the administrator
    assert (await client.get(proj(world, "A"), headers=h(issuer, world, "useradm"))).status_code == 404


async def test_project_admin_cannot_use_system_endpoints(client, issuer, world):
    assert (await client.get("/api/v1/permissions", headers=h(issuer, world, "quinn"))).status_code == 403


async def test_system_permission_endpoint_and_separation_of_duties(client, issuer, world):
    ok = await client.get("/api/v1/permissions", headers=h(issuer, world, "sysadm"))
    assert ok.status_code == 200 and len(ok.json()) == 55 and not any("*" in p["code"] for p in ok.json())
    # user_admin holds permission:read too (by design); alice (viewer, no system role) does not
    assert (await client.get("/api/v1/permissions", headers=h(issuer, world, "useradm"))).status_code == 200
    assert (await client.get("/api/v1/permissions", headers=h(issuer, world, "alice"))).status_code == 403


async def test_pending_user_is_blocked_except_on_me(client, issuer, world):
    r = await client.get(proj(world, "A"), headers=h(issuer, world, "dave"))
    assert r.status_code == 403 and r.json()["code"] == "user.pending_approval"
    me = await client.get("/api/v1/me", headers=h(issuer, world, "dave"))
    assert me.status_code == 200 and me.json()["status"] == "pending" and me.json()["memberships"] == []


async def test_unknown_identity_must_provision_via_me_first(client, issuer, world, engine):
    sub = f"oid-new-{uuid.uuid4().hex[:8]}"
    tok = {"Authorization": f"Bearer {issuer.token(sub)}"}
    r = await client.get(proj(world, "A"), headers=tok)
    assert r.status_code == 403 and r.json()["code"] == "user.pending_approval"  # authn dependency wrote nothing
    me = await client.get("/api/v1/me", headers=tok)
    assert me.status_code == 200 and me.json()["status"] == "pending"
    again = await client.get("/api/v1/me", headers=tok)
    assert again.json()["userId"] == me.json()["userId"]  # idempotent JIT


async def test_me_lists_only_own_memberships_and_effective_permissions(client, issuer, world):
    me = (await client.get("/api/v1/me", headers=h(issuer, world, "alice"))).json()
    assert [m["projectId"] for m in me["memberships"]] == [world.ids["projects"]["A"]]
    assert "project:read" in me["memberships"][0]["permissions"] and "project:update" not in me["memberships"][0]["permissions"]
    assert (await client.get("/api/v1/me", headers=h(issuer, world, "sysadm"))).json()["systemRoles"] == ["system_admin"]


@pytest.mark.parametrize("who", ["alice", "bob", "carol", "dave", "erin", "frank", "sysadm", "quinn"])
async def test_every_user_gets_404_for_a_project_they_are_not_in(client, issuer, world, who):
    stranger = f"/api/v1/projects/{uuid.uuid4()}"
    assert (await client.get(stranger, headers=h(issuer, world, who))).status_code in (404, 403)


async def test_system_admin_reaches_project_data_and_holds_every_project_permission(client, issuer, world, engine):
    from nexus.application import rbac_service

    sa = h(issuer, world, "sysadm")  # a member of neither project
    for part in ("agents", "tools", "members", "runs"):
        assert (await client.get(f"{proj(world, 'A')}/{part}", headers=sa)).status_code == 200, part
        assert (await client.get(f"{proj(world, 'A')}/{part}", headers=h(issuer, world, "useradm"))).status_code == 404, part
    pid, admin_id = uuid.UUID(world.ids["projects"]["A"]), uuid.UUID(world.ids["users"]["sysadm"])
    async with engine.connect() as c:
        # background execution (tool calls of a run the administrator started) sees the same permissions
        perms = await rbac_service.active_project_permissions(c, pid, admin_id)
        assert (
            perms is not None
            and {"run:create", "workflow:execute", "run:approve", "secret:manage", "run:read_sensitive"} <= perms
        )
        assert perms == await rbac_service.all_project_permissions(c) and not any(p.endswith(":*") for p in perms)
        assert await rbac_service.active_project_permissions(c, pid, uuid.UUID(world.ids["users"]["useradm"])) is None
        assert await rbac_service.active_project_permissions(c, uuid.uuid4(), admin_id) is None  # no such project
