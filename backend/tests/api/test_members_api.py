"""Project membership through the real API + Postgres: grant-subset, last-admin, atomic upsert, isolation, audit."""

import asyncio
import uuid

from sqlalchemy import text

from tests.api.test_tools_api import H, P


def M(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/members"


def uid(world, name):
    return world.ids["users"][name]


async def role_id(engine, name, scope="project"):
    async with engine.connect() as c:
        return str(
            (
                await c.execute(text("select id from roles where name=:n and scope=:s and built_in"), {"n": name, "s": scope})
            ).scalar_one()
        )


async def audit(engine, action, project_id, target):
    async with engine.connect() as c:
        return (
            await c.execute(
                text("select actor_user_id, details from audit_logs where action=:a and project_id=:p and target_id=:t"),
                {"a": action, "p": project_id, "t": target},
            )
        ).all()


async def epoch(engine, world):
    async with engine.connect() as c:
        return (await c.execute(text("select authz_epoch from projects where id=:p"), {"p": P(world)})).scalar_one()


# -- list ----------------------------------------------------------------------------------------------------------------
async def test_list_members_needs_member_read_and_shows_roles(client, issuer, world):
    r = await client.get(M(world), headers=H(issuer, world, "alice"))  # a plain viewer can see the team (member:read)
    assert r.status_code == 200
    items = {i["userId"]: i for i in r.json()["items"]}
    assert uid(world, "quinn") in items and [x["name"] for x in items[uid(world, "quinn")]["roles"]] == ["project_admin"]
    assert items[uid(world, "erin")]["status"] == "suspended"
    assert uid(world, "bob") not in items  # project B's member
    assert (await client.get(M(world), headers=H(issuer, world, "frank"))).status_code == 403  # custom role without member:read
    assert (await client.get(M(world), headers=H(issuer, world, "bob"))).status_code == 404  # not a member of A
    assert (await client.get(M(world))).status_code == 401


async def test_list_members_paging_and_search(client, issuer, world):
    h = H(issuer, world, "alice")
    first = (await client.get(f"{M(world)}?limit=3", headers=h)).json()
    assert len(first["items"]) == 3 and first["page"]["nextCursor"]
    rest = (await client.get(f"{M(world)}?limit=50&cursor={first['page']['nextCursor']}", headers=h)).json()["items"]
    seen = [i["userId"] for i in first["items"]] + [i["userId"] for i in rest]
    assert len(seen) == len(set(seen)) == 7  # alice, erin, frank, quinn, assigner, target, builder
    assert [i["displayName"] for i in (await client.get(f"{M(world)}?search=quin", headers=h)).json()["items"]] == ["quinn"]
    assert (await client.get(f"{M(world)}?search=%25", headers=h)).json()["items"] == []  # wildcard is literal


# -- add -----------------------------------------------------------------------------------------------------------------
async def test_add_member_with_roles_audits_and_bumps_the_epoch(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    before = await epoch(engine, world)
    r = await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer]}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 201, r.text
    assert r.json()["userId"] == uid(world, "carol") and [x["name"] for x in r.json()["roles"]] == ["project_viewer"]
    assert r.headers["location"].endswith(uid(world, "carol"))
    assert await epoch(engine, world) == before + 1
    assert (
        await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "carol"))
    ).status_code == 200  # takes effect now
    rows = await audit(engine, "member.add", P(world), uid(world, "carol"))
    assert len(rows) == 1 and str(rows[0][0]) == uid(world, "quinn") and rows[0][1]["roles"] == ["project_viewer"]


async def test_add_member_rules(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    q = H(issuer, world, "quinn")
    assert (
        await client.post(M(world), json={"userId": uid(world, "alice"), "roleIds": []}, headers=q)
    ).status_code == 409  # already a member
    assert (
        await client.post(M(world), json={"userId": uid(world, "dave"), "roleIds": []}, headers=q)
    ).status_code == 404  # pending user
    assert (await client.post(M(world), json={"userId": str(uuid.uuid4())}, headers=q)).status_code == 404  # unknown user
    sysrole = await role_id(engine, "system_admin", "system")
    assert (await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [sysrole]}, headers=q)).status_code == 422
    assert (
        await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [str(uuid.uuid4())]}, headers=q)
    ).status_code == 422
    assert (
        await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer, viewer]}, headers=q)
    ).status_code == 422
    assert (await client.post(M(world), json={"email": "a@b.c"}, headers=q)).status_code == 422  # e-mail add: N-26
    assert (await client.post(M(world), json={"userId": "not-a-uuid"}, headers=q)).status_code == 422
    # carol was never added by any of the failures above
    assert uid(world, "carol") not in [i["userId"] for i in (await client.get(M(world), headers=q)).json()["items"]]


async def test_add_member_permissions(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    body = {"userId": uid(world, "carol"), "roleIds": [viewer]}
    assert (
        await client.post(M(world), json=body, headers=H(issuer, world, "alice"))
    ).status_code == 403  # viewer: no member:manage
    assert (
        await client.post(M(world), json=body, headers=H(issuer, world, "assigner"))
    ).status_code == 403  # role:assign but no member:manage
    assert (await client.post(M(world), json=body, headers=H(issuer, world, "bob"))).status_code == 404  # other project
    assert (await client.post(M(world), json=body, headers=H(issuer, world, "dave"))).status_code in (401, 403)


async def test_grant_subset_rule_applies_to_adding_members(client, issuer, world, engine):
    """builder has member:manage? No: use a project role that has member:manage + role:assign but lacks other permissions."""
    admin = await role_id(engine, "project_admin")
    # builder lacks member:manage in the seeded catalogue, so give them a custom narrow manager role for this test
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text("insert into roles (name, normalized_name, scope) values ('tst-mgr','tst-mgr','project') returning id")
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'project',id,'project' "
                "from permissions where code in ('member:manage','role:assign','member:read','project:read')"
            ),
            {"r": rid},
        )
        mid = (
            await c.execute(
                text("select id from project_memberships where project_id=:p and user_id=:u"),
                {"p": P(world), "u": uid(world, "target")},
            )
        ).scalar_one()
        await c.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id) values (:m,:r,:p)"),
            {"m": mid, "r": rid, "p": P(world)},
        )
    h = H(issuer, world, "target")  # now: viewer + tst-mgr (cannot grant project_admin's permissions)
    r = await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [admin]}, headers=h)
    assert r.status_code == 403 and "cannot grant permissions you do not hold" in r.text
    assert uid(world, "carol") not in [
        i["userId"] for i in (await client.get(M(world), headers=h)).json()["items"]
    ]  # nothing half-done
    viewer = await role_id(engine, "project_viewer")
    assert (await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer]}, headers=h)).status_code == 201


async def test_adding_with_roles_needs_role_assign_but_a_bare_member_does_not(client, issuer, world, engine):
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text(
                    "insert into roles (name, normalized_name, scope) values ('tst-only-manage','tst-only-manage','project') returning id"
                )
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'project',id,'project' "
                "from permissions where code in ('member:manage','project:read')"
            ),
            {"r": rid},
        )
        mid = (
            await c.execute(
                text("select id from project_memberships where project_id=:p and user_id=:u"),
                {"p": P(world), "u": uid(world, "target")},
            )
        ).scalar_one()
        await c.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id) values (:m,:r,:p)"),
            {"m": mid, "r": rid, "p": P(world)},
        )
    h = H(issuer, world, "target")
    viewer = await role_id(engine, "project_viewer")
    assert (await client.post(M(world), json={"userId": uid(world, "carol"), "roleIds": [viewer]}, headers=h)).status_code == 403
    assert (await client.post(M(world), json={"userId": uid(world, "carol")}, headers=h)).status_code == 201
    assert (
        await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": [viewer]}, headers=h)
    ).status_code == 403  # PUT always needs role:assign


# -- put (atomic upsert) -------------------------------------------------------------------------------------------------
async def test_put_replaces_the_whole_role_set_atomically(client, issuer, world, engine):
    viewer, builder = await role_id(engine, "project_viewer"), await role_id(engine, "project_builder")
    q, url = H(issuer, world, "quinn"), f"{M(world)}/{uid(world, 'carol')}"
    created = await client.put(url, json={"roleIds": [viewer]}, headers=q)
    assert created.status_code == 201 and [x["name"] for x in created.json()["roles"]] == ["project_viewer"]
    swapped = await client.put(url, json={"roleIds": [builder], "status": "active"}, headers=q)
    assert swapped.status_code == 200 and [x["name"] for x in swapped.json()["roles"]] == ["project_builder"]  # viewer REMOVED
    same = await client.put(url, json={"roleIds": [builder]}, headers=q)
    assert same.status_code == 200
    e = await epoch(engine, world)
    await client.put(url, json={"roleIds": [builder]}, headers=q)
    assert await epoch(engine, world) == e  # a no-op changes nothing (no epoch churn, no audit)
    assert len(await audit(engine, "member.update", P(world), uid(world, "carol"))) == 1
    susp = await client.put(url, json={"roleIds": [builder], "status": "suspended"}, headers=q)
    assert susp.json()["status"] == "suspended"
    assert (
        await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "carol"))
    ).status_code == 404  # suspended = no access
    assert (await client.put(url, json={"roleIds": [], "status": "weird"}, headers=q)).status_code == 422
    assert (await client.put(url, json={"status": "active"}, headers=q)).status_code == 422  # roleIds is required (complete set)
    assert (
        await client.put(f"{M(world)}/{uid(world, 'dave')}", json={"roleIds": []}, headers=q)
    ).status_code == 404  # pending user


async def test_put_cannot_take_away_permissions_the_caller_lacks(client, issuer, world, engine):
    """A manager who is not a project admin must not be able to demote one."""
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text("insert into roles (name, normalized_name, scope) values ('tst-mgr2','tst-mgr2','project') returning id")
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'project',id,'project' "
                "from permissions where code in ('member:manage','role:assign','member:read','project:read')"
            ),
            {"r": rid},
        )
        mid = (
            await c.execute(
                text("select id from project_memberships where project_id=:p and user_id=:u"),
                {"p": P(world), "u": uid(world, "target")},
            )
        ).scalar_one()
        await c.execute(
            text("insert into project_member_roles (membership_id, role_id, project_id) values (:m,:r,:p)"),
            {"m": mid, "r": rid, "p": P(world)},
        )
    viewer = await role_id(engine, "project_viewer")
    h = H(issuer, world, "target")
    r = await client.put(f"{M(world)}/{uid(world, 'quinn')}", json={"roleIds": [viewer]}, headers=h)  # quinn is the project admin
    assert r.status_code == 403
    assert [x["name"] for x in (await client.get(f"{M(world)}/{uid(world, 'quinn')}/roles", headers=h)).json()["items"]] == [
        "project_admin"
    ]
    assert (await client.delete(f"{M(world)}/{uid(world, 'quinn')}", headers=h)).status_code == 403


# -- last administrator --------------------------------------------------------------------------------------------------
async def test_the_last_project_admin_cannot_be_removed_demoted_or_suspended(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    q, url = H(issuer, world, "quinn"), f"{M(world)}/{uid(world, 'quinn')}"
    assert (await client.delete(url, headers=q)).status_code == 409
    r = await client.put(url, json={"roleIds": [viewer]}, headers=q)
    assert r.status_code == 409 and "project.last_admin" in r.text
    admin = await role_id(engine, "project_admin")
    assert (await client.put(url, json={"roleIds": [admin], "status": "suspended"}, headers=q)).status_code == 409
    assert [x["name"] for x in (await client.get(f"{url}/roles", headers=q)).json()["items"]] == ["project_admin"]  # unchanged
    # with a second admin the first may step down
    assert (await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": [admin]}, headers=q)).status_code == 201
    assert (await client.put(url, json={"roleIds": [viewer]}, headers=q)).status_code == 200
    # ...and now carol is the last one
    c = H(issuer, world, "carol")
    assert (await client.delete(f"{M(world)}/{uid(world, 'carol')}", headers=c)).status_code == 409


async def test_two_admins_removing_each_other_concurrently_leave_one(client, issuer, world, engine):
    admin = await role_id(engine, "project_admin")
    q = H(issuer, world, "quinn")
    assert (await client.put(f"{M(world)}/{uid(world, 'carol')}", json={"roleIds": [admin]}, headers=q)).status_code == 201
    barrier = asyncio.Barrier(2)

    async def rm(by, victim):
        await barrier.wait()
        return await client.delete(f"{M(world)}/{uid(world, victim)}", headers=H(issuer, world, by))

    a, b = await asyncio.gather(rm("quinn", "carol"), rm("carol", "quinn"))
    assert sorted([a.status_code, b.status_code]) in ([204, 404], [204, 403], [204, 409]), (a.status_code, b.status_code)
    async with engine.connect() as c:
        left = (
            await c.execute(
                text("select count(*) from project_member_roles where project_id=:p and role_id=:r"), {"p": P(world), "r": admin}
            )
        ).scalar_one()
    assert left == 1  # never zero


# -- remove --------------------------------------------------------------------------------------------------------------
async def test_remove_member_deletes_membership_roles_and_access(client, issuer, world, engine):
    q = H(issuer, world, "quinn")
    before = await epoch(engine, world)
    assert (await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=q)).status_code == 204
    assert await epoch(engine, world) == before + 1
    assert (await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "target"))).status_code == 404
    assert (await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=q)).status_code == 404  # already gone
    async with engine.connect() as c:
        assert (
            await c.execute(
                text(
                    "select count(*) from project_member_roles mr join project_memberships m on m.id=mr.membership_id "
                    "where m.user_id=:u"
                ),
                {"u": uid(world, "target")},
            )
        ).scalar_one() == 0
    rows = await audit(engine, "member.remove", P(world), uid(world, "target"))
    assert len(rows) == 1 and rows[0][1]["roles"] == ["project_viewer"]
    assert (
        await client.delete(f"{M(world)}/{uid(world, 'alice')}", headers=H(issuer, world, "alice"))
    ).status_code == 403  # viewer cannot even remove self


async def test_a_removed_members_in_flight_work_fails_closed(client, issuer, world, engine):
    from nexus.application import rbac_service

    q = H(issuer, world, "quinn")
    async with engine.connect() as c:
        assert await rbac_service.active_project_permissions(c, uuid.UUID(P(world)), uuid.UUID(uid(world, "target"))) is not None
    await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=q)
    async with engine.connect() as c:
        assert await rbac_service.active_project_permissions(c, uuid.UUID(P(world)), uuid.UUID(uid(world, "target"))) is None


# -- roles of one member -------------------------------------------------------------------------------------------------
async def test_member_roles_read(client, issuer, world):
    h = H(issuer, world, "alice")
    r = await client.get(f"{M(world)}/{uid(world, 'quinn')}/roles", headers=h)
    assert r.status_code == 200 and [x["name"] for x in r.json()["items"]] == ["project_admin"]
    assert (await client.get(f"{M(world)}/{uid(world, 'bob')}/roles", headers=h)).status_code == 404  # not a member of A
    assert (await client.get(f"{M(world)}/{uid(world, 'quinn')}/roles", headers=H(issuer, world, "bob"))).status_code == 404
    assert (await client.get(f"{M(world)}/{uid(world, 'quinn')}/roles", headers=H(issuer, world, "frank"))).status_code == 403


# -- administrator onboarding: add a PENDING user to any project, then approve ---------------------------------------------
def AU(world, user, k="A"):
    return f"/api/v1/admin/users/{uid(world, user)}/projects/{P(world, k)}"


async def test_system_admin_adds_a_pending_user_to_a_project_then_approves(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    sa = H(issuer, world, "sysadm")  # NOT a member of project A
    before = await epoch(engine, world)
    r = await client.put(AU(world, "dave"), json={"roleIds": [viewer]}, headers=sa)  # dave is pending
    assert r.status_code == 204, r.text
    assert await epoch(engine, world) == before + 1
    rows = await audit(engine, "member.add", P(world), uid(world, "dave"))
    assert len(rows) == 1 and str(rows[0][0]) == uid(world, "sysadm")
    assert rows[0][1]["added"] == ["project_viewer"] and rows[0][1]["userStatus"] == "pending" and rows[0][1]["via"] == "admin"
    # approving afterwards makes the membership take effect
    assert (await client.post(f"/api/v1/admin/users/{uid(world, 'dave')}/approve", headers=sa)).status_code == 200
    assert (await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "dave"))).status_code == 200


async def test_system_admin_adds_a_rejected_user_to_a_project_then_approves(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    sa = H(issuer, world, "sysadm")
    dave = uid(world, "dave")
    rej = await client.post(f"/api/v1/admin/users/{dave}/reject", json={"reason": "x"}, headers=sa)
    assert rej.json()["status"] == "rejected"
    assert (await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "dave"))).status_code == 403
    r = await client.put(AU(world, "dave"), json={"roleIds": [viewer]}, headers=sa)  # N-59: a rejected user can be onboarded
    assert r.status_code == 204, r.text
    rows = await audit(engine, "member.add", P(world), dave)
    assert len(rows) == 1 and rows[0][1]["userStatus"] == "rejected"
    assert (await client.post(f"/api/v1/admin/users/{dave}/approve", headers=sa)).json()["status"] == "approved"
    assert (await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "dave"))).status_code == 200


async def test_admin_assign_is_additive_and_idempotent(client, issuer, world, engine):
    viewer, builder = await role_id(engine, "project_viewer"), await role_id(engine, "project_builder")
    sa = H(issuer, world, "sysadm")
    assert (await client.put(AU(world, "dave"), json={"roleIds": [viewer]}, headers=sa)).status_code == 204
    assert (
        await client.put(AU(world, "dave"), json={"roleIds": [viewer]}, headers=sa)
    ).status_code == 204  # nothing new: no audit
    assert len(await audit(engine, "member.add", P(world), uid(world, "dave"))) == 1
    assert await audit(engine, "member.update", P(world), uid(world, "dave")) == []
    assert (await client.put(AU(world, "dave"), json={"roleIds": [builder]}, headers=sa)).status_code == 204
    r = await client.get(f"{M(world)}/{uid(world, 'dave')}/roles", headers=H(issuer, world, "alice"))
    assert sorted(x["name"] for x in r.json()["items"]) == ["project_builder", "project_viewer"]  # viewer was kept
    assert len(await audit(engine, "member.update", P(world), uid(world, "dave"))) == 1


async def test_admin_assign_is_for_system_administrators_only(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    body = {"roleIds": [viewer]}
    for who in ("useradm", "quinn", "alice", "roleman", "bob"):  # user_admin, project admin, viewer, role manager, other project
        assert (await client.put(AU(world, "dave"), json=body, headers=H(issuer, world, who))).status_code == 403, who
    assert (await client.put(AU(world, "dave"), json=body)).status_code == 401


async def test_admin_assign_refuses_ineligible_targets_and_bad_roles(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    sa = H(issuer, world, "sysadm")
    async with engine.begin() as c:
        await c.execute(text("update users set status = 'disabled' where id = :u"), {"u": uid(world, "carol")})
    assert (await client.put(AU(world, "carol"), json={"roleIds": [viewer]}, headers=sa)).status_code == 404  # disabled
    assert (
        await client.put(f"/api/v1/admin/users/{uuid.uuid4()}/projects/{P(world)}", json={"roleIds": [viewer]}, headers=sa)
    ).status_code == 404
    assert (
        await client.put(
            f"/api/v1/admin/users/{uid(world, 'dave')}/projects/{uuid.uuid4()}", json={"roleIds": [viewer]}, headers=sa
        )
    ).status_code == 404  # unknown project
    sysrole = await role_id(engine, "system_admin", "system")
    assert (await client.put(AU(world, "dave"), json={"roleIds": [sysrole]}, headers=sa)).status_code == 422  # not a project role
    assert (await client.put(AU(world, "dave"), json={}, headers=sa)).status_code == 422  # roleIds is required


async def test_system_admin_removes_a_user_from_a_project_it_is_not_a_member_of(client, issuer, world, engine):
    sa = H(issuer, world, "sysadm")  # NOT a member of project A
    before = await epoch(engine, world)
    assert (await client.delete(AU(world, "target"), headers=sa)).status_code == 204
    assert await epoch(engine, world) == before + 1
    rows = await audit(engine, "member.remove", P(world), uid(world, "target"))
    assert len(rows) == 1 and str(rows[0][0]) == uid(world, "sysadm") and rows[0][1]["roles"] == ["project_viewer"]
    assert (await client.get(f"/api/v1/projects/{P(world)}", headers=H(issuer, world, "target"))).status_code == 404
    assert (await client.delete(AU(world, "target"), headers=sa)).status_code == 404  # no longer a member


async def test_admin_remove_keeps_the_last_project_admin_rule(client, issuer, world):
    sa = H(issuer, world, "sysadm")
    assert (await client.delete(AU(world, "quinn"), headers=sa)).status_code == 409  # quinn is project A's only administrator


async def test_system_admin_removes_one_role_from_any_project(client, issuer, world, engine):
    viewer, builder = await role_id(engine, "project_viewer"), await role_id(engine, "project_builder")
    sa = H(issuer, world, "sysadm")
    assert (await client.put(AU(world, "dave"), json={"roleIds": [viewer, builder]}, headers=sa)).status_code == 204
    assert (await client.delete(f"{AU(world, 'dave')}/roles/{viewer}", headers=sa)).status_code == 204
    r = await client.get(f"{M(world)}/{uid(world, 'dave')}/roles", headers=H(issuer, world, "alice"))
    assert [x["name"] for x in r.json()["items"]] == ["project_builder"]
    assert len(await audit(engine, "project_role.remove", P(world), uid(world, "dave"))) == 1
    admin = await role_id(engine, "project_admin")
    assert (await client.delete(f"{AU(world, 'quinn')}/roles/{admin}", headers=sa)).status_code == 409  # last project admin


async def test_admin_remove_endpoints_are_for_system_administrators_only(client, issuer, world, engine):
    viewer = await role_id(engine, "project_viewer")
    for who in ("useradm", "quinn", "alice", "roleman", "bob"):
        h = H(issuer, world, who)
        assert (await client.delete(AU(world, "target"), headers=h)).status_code == 403, who
        assert (await client.delete(f"{AU(world, 'target')}/roles/{viewer}", headers=h)).status_code == 403, who
    assert (await client.delete(AU(world, "target"))).status_code == 401
