"""The audited defects (BUG-01..07, 14) and the database-driven engine's guarantees, each as a permanent regression test."""

import secrets
import uuid

from sqlalchemy import text

from nexus.authz import startup
from tests.api.conftest import ISS, TENANT

TAG = {"X-Request-Id": "test-remediation"}


def H(issuer, world, who):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who])}", **TAG}


def uid(world, n):
    return world.ids["users"][n]


def P(world, k="A"):
    return world.ids["projects"][k]


async def role_id(engine, name, scope):
    async with engine.connect() as c:
        return (
            await c.execute(text("select id from roles where name=:n and scope=:s and built_in"), {"n": name, "s": scope})
        ).scalar_one()


async def add_member(engine, world, name, *role_names):
    """A fresh approved user who is a member of project A with the given built-in project roles."""
    user, sub = str(uuid.uuid4()), f"rem-{uuid.uuid4().hex[:8]}"
    world.subs[name], world.ids["users"][name] = sub, user
    async with engine.begin() as c:
        await c.execute(text("insert into users (id, display_name, status) values (:i,:n,'approved')"), {"i": user, "n": name})
        await c.execute(
            text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u,:i,:s,:t)"),
            {"u": user, "i": ISS, "s": sub, "t": TENANT},
        )
        mid = str(uuid.uuid4())
        await c.execute(
            text("insert into project_memberships (id, project_id, user_id) values (:m,:p,:u)"),
            {"m": mid, "p": P(world), "u": user},
        )
        for r in role_names:
            await c.execute(
                text(
                    "insert into project_member_roles (membership_id, role_id, project_id) select :m, id, :p from roles where name=:n and scope='project' and built_in"
                ),
                {"m": mid, "p": P(world), "n": r},
            )
    return user


async def forget(engine, *users):
    async with engine.begin() as c:
        for u in users:
            await c.execute(text("update project_member_roles set assigned_by = null where assigned_by = :u"), {"u": u})
            await c.execute(
                text(
                    "delete from project_member_roles where membership_id in (select id from project_memberships where user_id = :u)"
                ),
                {"u": u},
            )
            await c.execute(text("delete from project_memberships where user_id = :u"), {"u": u})
            await c.execute(text("delete from user_identities where user_id = :u"), {"u": u})
            await c.execute(text("delete from users where id = :u"), {"u": u})


# ---- BUG-01 --------------------------------------------------------------------------------------------------------------
async def test_operator_can_start_a_run_viewer_cannot(client, issuer, world, engine):
    op = await add_member(engine, world, "rem_operator", "project_operator")
    body = {"workflowId": str(uuid.uuid4()), "instruction": "x"}
    url = f"/api/v1/projects/{P(world)}/runs"
    try:
        r = await client.post(url, json=body, headers=H(issuer, world, "rem_operator"))
        assert r.status_code != 403, r.text  # reaches the workflow lookup: authorization passed
        assert (await client.post(url, json=body, headers=H(issuer, world, "alice"))).status_code == 403  # a viewer still cannot
    finally:
        await forget(engine, op)


# ---- BUG-02: taking a role away is held to the rule of handing it out -------------------------------------------------------
async def test_role_assigner_cannot_remove_a_role_whose_authority_they_lack(client, issuer, world, engine):
    admin_role, builder_role = (
        await role_id(engine, "project_admin", "project"),
        await role_id(engine, "project_builder", "project"),
    )
    second = await add_member(engine, world, "rem_admin2", "project_admin")
    try:
        # `assigner` holds role:assign but not what project_admin / project_builder carry
        for target, role in ((second, admin_role), (uid(world, "builder"), builder_role)):
            r = await client.delete(
                f"/api/v1/projects/{P(world)}/members/{target}/roles/{role}", headers=H(issuer, world, "assigner")
            )
            assert r.status_code == 403, r.text
        async with engine.connect() as c:  # nothing was taken away
            n = (
                await c.execute(
                    text("select count(*) from project_member_roles where role_id in (:a,:b)"),
                    {"a": admin_role, "b": builder_role},
                )
            ).scalar_one()
        assert n >= 3
        # a project administrator holds all of it, so they may (two administrators exist, so it is not the last)
        r = await client.delete(
            f"/api/v1/projects/{P(world)}/members/{second}/roles/{admin_role}", headers=H(issuer, world, "quinn")
        )
        assert r.status_code == 204
    finally:
        await forget(engine, second)


async def test_the_last_project_governor_cannot_be_removed_through_role_removal(client, issuer, world, engine):
    admin_role = await role_id(engine, "project_admin", "project")
    r = await client.delete(
        f"/api/v1/projects/{P(world)}/members/{uid(world, 'quinn')}/roles/{admin_role}", headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 409 and "last project administrator" in r.json()["detail"]


# ---- BUG-03: editing or deleting a role is held to the same rule ------------------------------------------------------------
async def test_role_manager_cannot_strip_or_delete_a_role_carrying_authority_they_lack(client, issuer, world):
    made = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "system", "permissions": ["user:approve", "user:reject"]},
        headers=H(issuer, world, "sysadm"),
    )
    assert made.status_code == 201
    rid_, etag = made.json()["id"], made.headers["etag"]
    r = await client.patch(
        f"/api/v1/roles/{rid_}", json={"permissions": []}, headers={**H(issuer, world, "roleman"), "If-Match": etag}
    )
    assert r.status_code == 403  # `roleman` cannot take away user:approve / user:reject
    assert (await client.delete(f"/api/v1/roles/{rid_}", headers=H(issuer, world, "roleman"))).status_code == 403
    ok = await client.patch(
        f"/api/v1/roles/{rid_}", json={"permissions": ["user:approve"]}, headers={**H(issuer, world, "sysadm"), "If-Match": etag}
    )
    assert ok.status_code == 200  # a holder of the privileged-grant permission still can
    assert (await client.delete(f"/api/v1/roles/{rid_}", headers=H(issuer, world, "sysadm"))).status_code == 204


# ---- BUG-04 / BUG-05 -----------------------------------------------------------------------------------------------------------
async def test_a_user_admin_cannot_change_the_standing_of_an_administrator(client, issuer, world):
    assert (
        await client.post(f"/api/v1/admin/users/{uid(world, 'sysadm2')}/disable", headers=H(issuer, world, "useradm"))
    ).status_code == 403
    ok = await client.post(f"/api/v1/admin/users/{uid(world, 'useradm')}/disable", headers=H(issuer, world, "sysadm"))
    assert ok.status_code == 200 and ok.json()["status"] == "disabled"  # the administrator can act on a lesser account
    assert (
        await client.post(f"/api/v1/admin/users/{uid(world, 'useradm')}/enable", headers=H(issuer, world, "sysadm"))
    ).status_code == 200


async def test_nobody_can_disable_their_own_account(client, issuer, world):
    r = await client.post(f"/api/v1/admin/users/{uid(world, 'sysadm')}/disable", headers=H(issuer, world, "sysadm"))
    assert r.status_code == 409 and "own account" in r.json()["detail"]


# ---- BUG-06 / BUG-07 -----------------------------------------------------------------------------------------------------------
async def test_role_input_is_validated(client, issuer, world):
    ok = {"scope": "project", "permissions": []}
    for name in ("", "   ", "x" * 101, secrets.token_hex(2500)):
        r = await client.post("/api/v1/roles", json={**ok, "name": name}, headers=H(issuer, world, "sysadm"))
        assert r.status_code == 422, (len(name), r.status_code)  # never 201, never a 500
    r = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "galaxy", "permissions": []},
        headers=H(issuer, world, "sysadm"),
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", **ok, "description": "d" * 1001},
        headers=H(issuer, world, "sysadm"),
    )
    assert r.status_code == 422


# ---- BUG-14: every permission is enforced somewhere, or says why not ----------------------------------------------------------
async def test_input_answers_are_gated_by_their_own_action_and_audit_logs_are_readable_by_the_auditor(
    client, issuer, world, engine
):
    from nexus.api.main import create_app
    from tests.api.conftest import settings

    app = create_app(settings(), engine=engine)
    bound = {b.path: b.actions for b in startup.collect_bindings(app) if b.method == "POST"}
    assert bound["/api/v1/projects/{project_id}/runs/{run_id}/inputs/{request_id}"] == {"run.provide_input"}
    assert bound["/api/v1/projects/{project_id}/runs"] == {"run.start"}
    # the audit trail has a reader now: the platform auditor (audit_log:read) but not a user administrator
    auditor = await add_system_role_user(engine, world, "rem_auditor", "platform_auditor")
    try:
        assert (await client.get("/api/v1/admin/audit-logs?limit=5", headers=H(issuer, world, "rem_auditor"))).status_code == 200
        assert (await client.get("/api/v1/admin/audit-logs", headers=H(issuer, world, "useradm"))).status_code == 403
        assert (await client.get("/api/v1/admin/audit-logs", headers=H(issuer, world, "quinn"))).status_code == 403
    finally:
        await forget(engine, auditor)


async def add_system_role_user(engine, world, name, role_name):
    user, sub = str(uuid.uuid4()), f"rem-{uuid.uuid4().hex[:8]}"
    world.subs[name], world.ids["users"][name] = sub, user
    async with engine.begin() as c:
        await c.execute(text("insert into users (id, display_name, status) values (:i,:n,'approved')"), {"i": user, "n": name})
        await c.execute(
            text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u,:i,:s,:t)"),
            {"u": user, "i": ISS, "s": sub, "t": TENANT},
        )
        await c.execute(
            text(
                "insert into system_role_assignments (user_id, role_id) select :u, id from roles where name=:n and scope='system' and built_in"
            ),
            {"u": user, "n": role_name},
        )
    return user


# ---- the engine: a role built through the API drives the answers at once, with no code change -----------------------------------
async def test_a_custom_role_changes_capabilities_immediately(client, issuer, world, engine):
    made = await client.post(
        "/api/v1/roles",
        json={"name": f"tst-{uuid.uuid4().hex[:6]}", "scope": "project", "permissions": ["project:read", "workflow:read"]},
        headers=H(issuer, world, "sysadm"),
    )
    rid_, etag = made.json()["id"], made.headers["etag"]
    user = await add_member(engine, world, "rem_custom")
    try:
        assert (
            await client.put(
                f"/api/v1/admin/users/{user}/projects/{P(world)}", json={"roleIds": [rid_]}, headers=H(issuer, world, "sysadm")
            )
        ).status_code == 204

        async def caps():
            r = await client.get(f"/api/v1/me/capabilities?projectId={P(world)}", headers=H(issuer, world, "rem_custom"))
            return r.json()["project"]["actions"]

        before = await caps()
        assert before["workflow.read"] is True and before["workflow.delete"] is False and before["workflow.publish"] is False
        r = await client.patch(
            f"/api/v1/roles/{rid_}",
            json={"permissions": ["project:read", "workflow:read", "workflow:delete"]},
            headers={**H(issuer, world, "sysadm"), "If-Match": etag},
        )
        assert r.status_code == 200
        after = await caps()  # same token, next request
        assert after["workflow.delete"] is True and after["workflow.publish"] is False
        simulated = (
            await client.post("/api/v1/authz/simulate", json={"roleIds": [rid_]}, headers=H(issuer, world, "sysadm"))
        ).json()
        assert (
            simulated["project"]["workflow.delete"] is True and simulated["project"]["workflow.publish"] is False
        )  # same function as capabilities
    finally:
        await forget(engine, user)


async def test_policy_epoch_moves_on_any_catalogue_or_role_link_change(engine):
    async def epoch():
        async with engine.connect() as c:
            return (await c.execute(text("select last_value from authz_policy_epoch"))).scalar_one()

    before = await epoch()
    async with engine.begin() as c:
        await c.execute(
            text("update permissions set description = description where code = 'workflow:read'")
        )  # a direct SQL change
    assert await epoch() > before


async def test_row_actions_tell_the_ui_what_the_backend_would_refuse(client, issuer, world):
    users = (await client.get("/api/v1/admin/users?limit=200", headers=H(issuer, world, "useradm"))).json()["items"]
    by_id = {u["id"]: u for u in users}
    assert "user.disable" not in by_id[uid(world, "sysadm")]["allowedActions"]  # authority over the account is missing
    assert "user.disable" in by_id[uid(world, "alice")]["allowedActions"]
    mine = (await client.get("/api/v1/admin/users?limit=200", headers=H(issuer, world, "sysadm"))).json()["items"]
    me = next(u for u in mine if u["id"] == uid(world, "sysadm"))
    assert "user.disable" not in me["allowedActions"] and me["isPlatformAdmin"] is True  # never one's own account
    roles = (await client.get("/api/v1/roles?limit=200", headers=H(issuer, world, "roleman"))).json()["items"]
    admin_role = next(r for r in roles if r["builtIn"] and "platform:administer" in r["permissions"])
    assert admin_role["allowedActions"] == []  # roleman lacks authority the administrator role carries
    mine_roles = (await client.get("/api/v1/roles?limit=200", headers=H(issuer, world, "sysadm"))).json()["items"]
    assert all("role.manage" in r["allowedActions"] for r in mine_roles if r["builtIn"])  # built-in roles are editable too


async def test_me_exposes_the_platform_flag_and_hides_deleted_projects(client, issuer, world, engine):
    me = (await client.get("/api/v1/me", headers=H(issuer, world, "sysadm"))).json()
    assert me["isPlatformAdmin"] is True
    assert (await client.get("/api/v1/me", headers=H(issuer, world, "useradm"))).json()["isPlatformAdmin"] is False
    async with engine.begin() as c:
        await c.execute(text("update projects set deleted_at = now() where id = :p"), {"p": P(world, "B")})
    try:
        m = (await client.get("/api/v1/me", headers=H(issuer, world, "bob"))).json()  # bob's only project is B
        assert m["memberships"] == []
    finally:
        async with engine.begin() as c:
            await c.execute(text("update projects set deleted_at = null where id = :p"), {"p": P(world, "B")})


async def test_only_a_platform_administrator_gets_project_actions_without_a_project(client, issuer, world):
    admin = (await client.get("/api/v1/me/capabilities", headers=H(issuer, world, "sysadm"))).json()
    assert admin["project"] is None and admin["implicitProject"]["agent.create"] is True
    for who in (
        "useradm",
        "quinn",
    ):  # a user administrator and a project administrator have no project rights outside a membership
        assert (await client.get("/api/v1/me/capabilities", headers=H(issuer, world, who))).json()["implicitProject"] is None
