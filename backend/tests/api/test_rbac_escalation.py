"""Escalation and last-administrator criteria from 04-rbac-security.md section 6 (#2, #3, #8) plus lifecycle rules.
Audited operations leave append-only audit rows in the dev DB by design (the trigger forbids deletion)."""

import asyncio
import uuid

from sqlalchemy import text

from tests.api.conftest import ISS

TAG = {"X-Request-Id": "test-rbac"}


def H(issuer, world, who):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who])}", **TAG}


async def rid(engine, name, scope):
    async with engine.connect() as c:
        return (
            await c.execute(text("select id from roles where name=:n and scope=:s and built_in"), {"n": name, "s": scope})
        ).scalar_one()


def uid(world, n):
    return world.ids["users"][n]


def pid(world, k="A"):
    return world.ids["projects"][k]


# ---- criterion 2: user:approve is not system_admin:grant -------------------------------------------------------
async def test_user_approver_cannot_make_an_administrator(client, issuer, world, engine):
    admin_role = await rid(engine, "system_admin", "system")
    r = await client.put(
        f"/api/v1/admin/users/{uid(world, 'carol')}/system-roles/{admin_role}", headers=H(issuer, world, "useradm")
    )
    assert r.status_code == 403 and r.json()["code"] == "permission.required"
    r2 = await client.put(
        f"/api/v1/admin/users/{uid(world, 'carol')}/system-roles/{admin_role}", headers=H(issuer, world, "sysadm")
    )
    assert r2.status_code == 204  # only system_admin:grant holders can


# ---- criterion 3: role:manage cannot mint or assign a role with permissions the caller lacks ------------------------
async def test_role_manager_cannot_create_role_with_permissions_they_lack(client, issuer, world):
    body = {"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["user:approve"]}
    r = await client.post("/api/v1/roles", json=body, headers=H(issuer, world, "roleman"))
    assert r.status_code == 403 and "user:approve" in r.json()["detail"]
    r = await client.post(
        "/api/v1/roles",
        json={**body, "name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "project", "permissions": ["run:approve"]},
        headers=H(issuer, world, "roleman"),
    )
    assert r.status_code == 403  # holds no project permissions anywhere


async def test_role_manager_can_create_role_within_their_own_permissions(client, issuer, world):
    r = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["role:read"]},
        headers=H(issuer, world, "roleman"),
    )
    assert r.status_code == 201 and r.json()["permissions"] == ["role:read"] and r.headers["etag"] == '"1"'


async def test_privileged_holder_may_create_any_role_but_scope_mismatch_is_422(client, issuer, world):
    ok = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "project", "permissions": ["run:approve", "agent:read"]},
        headers=H(issuer, world, "sysadm"),
    )
    assert ok.status_code == 201
    bad = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "project", "permissions": ["user:approve"]},
        headers=H(issuer, world, "sysadm"),
    )
    assert bad.status_code == 422 and bad.json()["code"] == "validation.failed"
    unknown = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["root:everything"]},
        headers=H(issuer, world, "sysadm"),
    )
    assert unknown.status_code == 422


async def test_role_assigner_cannot_assign_roles_exceeding_their_own_permissions(client, issuer, world, engine):
    admin_role = await rid(engine, "project_admin", "project")
    url = lambda r: f"/api/v1/projects/{pid(world)}/members/{uid(world, 'target')}/roles/{r}"  # noqa: E731
    r = await client.put(url(admin_role), headers=H(issuer, world, "assigner"))
    assert r.status_code == 403 and "cannot grant permissions you do not hold" in r.json()["detail"]
    viewer = await rid(engine, "project_viewer", "project")  # viewer needs agent:read etc. which assigner lacks
    assert (await client.put(url(viewer), headers=H(issuer, world, "assigner"))).status_code == 403
    mk = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "project", "permissions": ["project:read"]},
        headers=H(issuer, world, "sysadm"),
    )
    assert (await client.put(url(mk.json()["id"]), headers=H(issuer, world, "assigner"))).status_code == 204  # subset: ok


async def test_project_admin_can_assign_within_their_permissions_and_not_cross_project(client, issuer, world, engine):
    viewer = await rid(engine, "project_viewer", "project")
    ok = await client.put(
        f"/api/v1/projects/{pid(world)}/members/{uid(world, 'target')}/roles/{viewer}", headers=H(issuer, world, "quinn")
    )
    assert ok.status_code == 204
    other = await client.put(
        f"/api/v1/projects/{pid(world, 'B')}/members/{uid(world, 'bob')}/roles/{viewer}", headers=H(issuer, world, "quinn")
    )
    assert other.status_code == 404  # quinn is not a member of B
    stranger = await client.put(
        f"/api/v1/projects/{pid(world)}/members/{uid(world, 'carol')}/roles/{viewer}", headers=H(issuer, world, "quinn")
    )
    assert stranger.status_code == 404  # carol is not a member of A


# ---- criterion 8: last administrator cannot be removed, even concurrently --------------------------------------------
async def test_last_project_admin_cannot_be_removed(client, issuer, world, engine):
    admin = await rid(engine, "project_admin", "project")
    r = await client.delete(
        f"/api/v1/projects/{pid(world)}/members/{uid(world, 'quinn')}/roles/{admin}", headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 409 and "last project administrator" in r.json()["detail"]


async def test_concurrent_removal_of_each_others_project_admin_leaves_exactly_one(client, issuer, world, engine):
    admin = await rid(engine, "project_admin", "project")
    base = f"/api/v1/projects/{pid(world)}/members"
    assert (await client.put(f"{base}/{uid(world, 'alice')}/roles/{admin}", headers=H(issuer, world, "quinn"))).status_code == 204
    results = await asyncio.gather(
        client.delete(f"{base}/{uid(world, 'alice')}/roles/{admin}", headers=H(issuer, world, "quinn")),
        client.delete(f"{base}/{uid(world, 'quinn')}/roles/{admin}", headers=H(issuer, world, "alice")),
    )
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 204 and codes[1] in (403, 409)  # 403: loser already lost the role; 409: lock path
    async with engine.connect() as c:
        n = (
            await c.execute(
                text("select count(*) from project_member_roles where project_id=:p and role_id=:r"),
                {"p": pid(world), "r": admin},
            )
        ).scalar_one()
    assert n == 1


async def test_concurrent_removal_of_system_admins_never_leaves_zero(client, issuer, world, engine):
    admin = await rid(engine, "system_admin", "system")
    base = "/api/v1/admin/users"
    assert (
        await client.put(f"{base}/{uid(world, 'sysadm')}/system-roles/{admin}", headers=H(issuer, world, "sysadm"))
    ).status_code == 204
    results = await asyncio.gather(
        client.delete(f"{base}/{uid(world, 'sysadm2')}/system-roles/{admin}", headers=H(issuer, world, "sysadm")),
        client.delete(f"{base}/{uid(world, 'sysadm')}/system-roles/{admin}", headers=H(issuer, world, "sysadm2")),
    )
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 204 and codes[1] in (403, 409)
    async with engine.connect() as c:
        n = (
            await c.execute(
                text(
                    "select count(*) from system_role_assignments sa join users u on u.id=sa.user_id "
                    "where sa.role_id=:r and u.id = any(:u) and u.status='approved'"
                ),
                {"r": admin, "u": [uid(world, "sysadm"), uid(world, "sysadm2")]},
            )
        ).scalar_one()
    assert n == 1


# Service-level races. Both callers are held after they have COUNTED the remaining administrators (so both see "1 other"
# unless the lock keeps the second one out). With the locks working, the second caller is blocked, the barrier times out
# for the first, and the loser then sees 0 others. Mutation-checked: with the locks removed these tests fail.
class Interleave:
    def __init__(self, monkeypatch, *targets):
        self.barrier = asyncio.Barrier(2)
        for module, name in targets:
            original = getattr(module, name)

            async def wrapped(*a, _orig=original, **k):
                n = await _orig(*a, **k)
                try:
                    await asyncio.wait_for(self.barrier.wait(), 1.0)
                except (TimeoutError, asyncio.BrokenBarrierError):
                    pass
                return n

            monkeypatch.setattr(module, name, wrapped)


async def test_service_race_project_admins_exactly_one_removal_wins(world, engine, monkeypatch):
    from nexus.application import rbac_service
    from nexus.authz import engine as authz_engine
    from nexus.core.errors import ConflictError

    Interleave(monkeypatch, (authz_engine, "project_governors"))  # the "is anyone else able to govern?" count
    admin = await rid(engine, "project_admin", "project")
    p, q, a = pid(world), uuid.UUID(uid(world, "quinn")), uuid.UUID(uid(world, "alice"))
    async with engine.begin() as c:
        await c.execute(
            text(
                "insert into project_member_roles (membership_id, role_id, project_id) select m.id, :r, :p "
                "from project_memberships m where m.project_id=:p and m.user_id=:u"
            ),
            {"r": admin, "p": p, "u": a},
        )

    async def remove(actor, target):
        async with engine.connect() as c:
            try:
                held = await rbac_service.all_project_permissions(
                    c
                )  # both actors are project administrators: they hold everything
                await rbac_service.remove_project_role(
                    c, actor=actor, project_id=uuid.UUID(p), actor_permissions=held, target=target, role_id=admin
                )
                return "ok"
            except ConflictError:
                return "conflict"

    assert sorted(await asyncio.gather(remove(q, a), remove(a, q))) == ["conflict", "ok"]
    async with engine.connect() as c:
        left = (
            await c.execute(
                text("select count(*) from project_member_roles where project_id=:p and role_id=:r"), {"p": p, "r": admin}
            )
        ).scalar_one()
    assert left == 1


async def test_service_race_system_admins_exactly_one_removal_wins(world, engine, monkeypatch):
    from nexus.application import identity_service, rbac_service
    from nexus.core.errors import ConflictError

    Interleave(monkeypatch, (identity_service, "other_active_system_admins"), (rbac_service, "other_active_system_admins"))
    admin = await rid(engine, "system_admin", "system")
    s1, s2 = uuid.UUID(uid(world, "sysadm")), uuid.UUID(uid(world, "sysadm2"))

    async def remove(actor, target):
        async with engine.connect() as c:
            try:
                await rbac_service.remove_system_role(c, actor=actor, target=target, role_id=admin)
                return "ok"
            except ConflictError:
                return "conflict"

    assert sorted(await asyncio.gather(remove(s1, s2), remove(s2, s1))) == ["conflict", "ok"]


async def test_service_race_disabling_both_system_admins_leaves_one(world, engine, monkeypatch):
    from nexus.application import identity_service
    from nexus.core.errors import ConflictError

    Interleave(monkeypatch, (identity_service, "other_active_system_admins"))
    s1, s2 = uuid.UUID(uid(world, "sysadm")), uuid.UUID(uid(world, "sysadm2"))

    async def disable(actor, target):
        async with engine.connect() as c:
            try:
                await identity_service.transition_user(c, actor=actor, target=target, action="disable")
                return "ok"
            except ConflictError:
                return "conflict"

    assert sorted(await asyncio.gather(disable(s1, s2), disable(s2, s1))) == ["conflict", "ok"]
    async with engine.connect() as c:
        approved = (
            await c.execute(text("select count(*) from users where id = any(:u) and status='approved'"), {"u": [s1, s2]})
        ).scalar_one()
    assert approved == 1


async def test_cannot_disable_the_only_system_administrator(client, issuer, world, engine):
    admin = await rid(engine, "system_admin", "system")
    assert (
        await client.delete(
            f"/api/v1/admin/users/{uid(world, 'sysadm2')}/system-roles/{admin}", headers=H(issuer, world, "sysadm")
        )
    ).status_code == 204
    # a user administrator has LESS authority than the administrator: refused outright (the standing of a more privileged account), long before
    # the last-administrator rule is reached
    r = await client.post(f"/api/v1/admin/users/{uid(world, 'sysadm')}/disable", headers=H(issuer, world, "useradm"))
    assert r.status_code == 403
    # a caller who does hold the authority (the privileged-grant permission) still cannot remove the LAST administrator
    role = str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(
            text("insert into roles (id, name, normalized_name, scope) values (:i,'tst-disabler','tst-disabler','system')"),
            {"i": role},
        )
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                "select :r, 'system', id, 'system' from permissions where code in ('user:disable','role:assign_privileged')"
            ),
            {"r": role},
        )
        await c.execute(
            text("insert into system_role_assignments (user_id, role_id) values (:u, :r)"), {"u": uid(world, "quinn"), "r": role}
        )
    r = await client.post(f"/api/v1/admin/users/{uid(world, 'sysadm')}/disable", headers=H(issuer, world, "quinn"))
    assert r.status_code == 409 and "last system administrator" in r.json()["detail"]


# ---- lifecycle / state machine / built-ins / concurrency control -----------------------------------------------------
async def test_user_state_machine_and_effect_on_access(client, issuer, world):
    a = uid(world, "alice")
    assert (
        await client.post(f"/api/v1/admin/users/{a}/approve", headers=H(issuer, world, "useradm"))
    ).status_code == 409  # already approved
    d = await client.post(f"/api/v1/admin/users/{a}/disable", headers=H(issuer, world, "useradm"))
    assert d.status_code == 200 and d.json()["status"] == "disabled"
    blocked = await client.get(f"/api/v1/projects/{pid(world)}", headers=H(issuer, world, "alice"))
    assert blocked.status_code == 403 and blocked.json()["code"] == "user.disabled"
    assert (await client.post(f"/api/v1/admin/users/{a}/enable", headers=H(issuer, world, "useradm"))).json()[
        "status"
    ] == "approved"
    assert (await client.get(f"/api/v1/projects/{pid(world)}", headers=H(issuer, world, "alice"))).status_code == 200


async def test_pending_can_be_approved_or_rejected_and_a_rejection_can_be_reversed(client, issuer, world, engine):
    dv = uid(world, "dave")
    ua = H(issuer, world, "useradm")
    rej = await client.post(f"/api/v1/admin/users/{dv}/reject", json={"reason": "no"}, headers=ua)
    assert rej.json()["status"] == "rejected"
    assert (await client.post(f"/api/v1/admin/users/{dv}/reject", json={}, headers=ua)).status_code == 409  # not twice
    assert (await client.post(f"/api/v1/admin/users/{dv}/enable", headers=ua)).status_code == 409  # enable is for disabled
    ok = await client.post(f"/api/v1/admin/users/{dv}/approve", headers=ua)  # N-59: approving reverses the rejection
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    async with engine.connect() as c:
        reason = (await c.execute(text("select status_reason from users where id = :u"), {"u": dv})).scalar()
        details = (
            await c.execute(
                text("select details from audit_logs where action = 'user.approve' and target_id = :u"), {"u": str(dv)}
            )
        ).scalar_one()
    assert reason is None and (details["from"], details["to"]) == ("rejected", "approved")
    assert (await client.post(f"/api/v1/admin/users/{dv}/approve", headers=ua)).status_code == 409  # already approved
    assert (
        await client.post(f"/api/v1/admin/users/{uuid.uuid4()}/approve", headers=H(issuer, world, "useradm"))
    ).status_code == 404


async def test_user_admin_endpoints_need_their_permission(client, issuer, world):
    assert (
        await client.post(f"/api/v1/admin/users/{uid(world, 'dave')}/approve", headers=H(issuer, world, "alice"))
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/admin/users/{uid(world, 'dave')}/approve", headers=H(issuer, world, "roleman"))
    ).status_code == 403


async def test_built_in_roles_can_be_edited_but_never_leave_the_platform_without_an_administrator(client, issuer, world, engine):
    viewer = await rid(engine, "project_viewer", "project")
    got = await client.get(f"/api/v1/roles/{viewer}", headers=H(issuer, world, "sysadm"))
    assert got.status_code == 200 and got.json()["builtIn"] is True
    listed = (await client.get("/api/v1/roles?limit=200", headers=H(issuer, world, "sysadm"))).json()["items"]
    original = next(r for r in listed if r["id"] == str(viewer))["description"]
    ok = await client.patch(
        f"/api/v1/roles/{viewer}",
        json={"description": "edited by test"},
        headers={**H(issuer, world, "sysadm"), "If-Match": got.headers["etag"]},
    )
    assert ok.status_code == 200
    await client.patch(  # put the shared built-in back
        f"/api/v1/roles/{viewer}",
        json={"description": original},
        headers={**H(issuer, world, "sysadm"), "If-Match": ok.headers["etag"]},
    )

    admin = await rid(engine, "system_admin", "system")
    held = await client.get(f"/api/v1/roles/{admin}", headers=H(issuer, world, "sysadm"))
    # removing the platform-administration permission from the administrator role would lock everyone out
    stripped = [p for p in held.json()["permissions"] if p != "platform:administer"]
    assert (
        await client.patch(
            f"/api/v1/roles/{admin}",
            json={"permissions": stripped},
            headers={**H(issuer, world, "sysadm"), "If-Match": held.headers["etag"]},
        )
    ).status_code == 409
    # and the role new administrators receive can never be deleted
    assert (await client.delete(f"/api/v1/roles/{admin}", headers=H(issuer, world, "sysadm"))).status_code == 409


async def test_role_patch_requires_if_match_and_detects_lost_updates(client, issuer, world):
    mk = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["role:read"]},
        headers=H(issuer, world, "sysadm"),
    )
    rid_, etag = mk.json()["id"], mk.headers["etag"]
    assert (
        await client.patch(f"/api/v1/roles/{rid_}", json={"description": "a"}, headers=H(issuer, world, "sysadm"))
    ).status_code == 412
    ok = await client.patch(
        f"/api/v1/roles/{rid_}", json={"description": "a"}, headers={**H(issuer, world, "sysadm"), "If-Match": etag}
    )
    assert ok.status_code == 200 and ok.headers["etag"] == '"2"'
    stale = await client.patch(
        f"/api/v1/roles/{rid_}", json={"description": "b"}, headers={**H(issuer, world, "sysadm"), "If-Match": etag}
    )
    assert stale.status_code == 412 and stale.json()["code"] == "precondition.failed"
    # grant-subset also applies when editing: roleman may not add a permission they lack
    mk2 = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["role:read"]},
        headers=H(issuer, world, "roleman"),
    )
    esc = await client.patch(
        f"/api/v1/roles/{mk2.json()['id']}",
        json={"permissions": ["role:read", "user:approve"]},
        headers={**H(issuer, world, "roleman"), "If-Match": mk2.headers["etag"]},
    )
    assert esc.status_code == 403


async def test_duplicate_role_name_and_in_use_role_conflicts(client, issuer, world, engine):
    name = f"tst-{uuid.uuid4().hex[:6]}"
    body = {"name": name, "scope": "project", "permissions": ["project:read"]}
    first = await client.post("/api/v1/roles", json=body, headers=H(issuer, world, "sysadm"))
    assert first.status_code == 201
    assert (
        await client.post("/api/v1/roles", json={**body, "name": name.upper()}, headers=H(issuer, world, "sysadm"))
    ).status_code == 409
    assert (
        await client.put(
            f"/api/v1/projects/{pid(world)}/members/{uid(world, 'target')}/roles/{first.json()['id']}",
            headers=H(issuer, world, "quinn"),
        )
    ).status_code == 204
    assert (await client.delete(f"/api/v1/roles/{first.json()['id']}", headers=H(issuer, world, "sysadm"))).status_code == 409


async def test_unknown_request_fields_rejected_422(client, issuer, world):
    r = await client.post(
        "/api/v1/roles",
        json={"name": "x", "scope": "system", "permissions": [], "isAdmin": True},
        headers=H(issuer, world, "sysadm"),
    )
    assert r.status_code == 422


async def test_audit_rows_written_for_privileged_operations(client, issuer, world, engine):
    admin = await rid(engine, "system_admin", "system")
    await client.put(f"/api/v1/admin/users/{uid(world, 'carol')}/system-roles/{admin}", headers=H(issuer, world, "sysadm"))
    async with engine.connect() as c:
        row = (
            await c.execute(
                text(
                    "select action, outcome, request_id, actor_user_id from audit_logs where target_id=:t "
                    "order by id desc limit 1"
                ),
                {"t": uid(world, "carol")},
            )
        ).one()
    assert row[:3] == ("system_role.assign", "success", "test-rbac") and str(row[3]) == uid(world, "sysadm")


async def test_audit_log_cannot_be_modified(engine):
    async with engine.connect() as c:
        for stmt in ("update audit_logs set action = 'x'", "delete from audit_logs"):
            try:
                await c.execute(text(stmt))
            except Exception as e:  # noqa: BLE001
                assert "append-only" in str(e)
                await c.rollback()
            else:
                raise AssertionError(f"{stmt!r} was allowed")


async def test_bootstrap_admin_is_by_subject_idempotent_and_audited(engine):
    from nexus.cli import bootstrap_admin, main

    sub = f"oid-boot-{uuid.uuid4().hex[:8]}"
    async with engine.connect() as c:
        uid1, changed1 = await bootstrap_admin(c, issuer=ISS, subject=sub, tenant="tenant-1", display_name="boot")
    async with engine.connect() as c:
        uid2, changed2 = await bootstrap_admin(c, issuer=ISS, subject=sub, tenant="tenant-1", display_name="boot")
        row = (
            await c.execute(text("select action, actor_kind, actor_user_id from audit_logs where target_id=:t"), {"t": str(uid1)})
        ).all()
        st = (await c.execute(text("select status from users where id=:u"), {"u": uid1})).scalar_one()
    assert (uid1, changed1, changed2) == (uid2, True, False) and st == "approved"
    assert row == [("admin.bootstrap", "system", None)]
    assert main(["admin", "bootstrap", "--issuer", ISS, "--subject", "someone@example.com"]) == 2  # e-mail refused
    async with engine.begin() as c:
        await c.execute(text("delete from users where id = :u"), {"u": uid1})
