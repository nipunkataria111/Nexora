"""Project API keys through the real API + Postgres (N-39..N-41)."""

import uuid

import pytest
from sqlalchemy import text

from nexus.domain import api_keys as rules
from tests.api.test_human_input_e2e import publish
from tests.api.test_members_api import M, role_id, uid
from tests.api.test_runs_api import RUNS, cfg, run_body  # noqa: F401
from tests.api.test_sse_e2e import tune  # noqa: F401
from tests.api.test_tools_api import H, P

PEPPER_NAME = "api-key-pepper"

FORBIDDEN = [
    "api_key:manage",
    "member:manage",
    "project:delete",
    "project:update",
    "role:assign",
]  # hard-coded on purpose: never derive expectations from the thing under test


@pytest.fixture(autouse=True)
def pepper(secret_store):
    secret_store.values[PEPPER_NAME] = "test-pepper-" + "x" * 24
    return secret_store


def K(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/api-keys"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def make(client, issuer, world, *, who="quinn", scopes=("run:read", "workflow:read"), days=30, name=None, k="A"):
    return await client.post(
        K(world, k),
        json={"name": name or f"ci-{uuid.uuid4().hex[:6]}", "scopes": list(scopes), "expiresInDays": days},
        headers=H(issuer, world, who),
    )


async def audit(engine, action, key_id):
    async with engine.connect() as c:
        return (
            await c.execute(text("select details from audit_logs where action=:a and target_id=:t"), {"a": action, "t": key_id})
        ).all()


# ------------------------------------------------------------------------------------------------ creation and secrecy
async def test_create_returns_the_token_once_and_stores_only_a_keyed_hash(client, issuer, world, engine, pepper):
    r = await make(client, issuer, world)
    assert r.status_code == 201, r.text
    j = r.json()
    assert r.headers["cache-control"] == "no-store" and j["status"] == "active" and j["scopes"] == ["run:read", "workflow:read"]
    token = j["token"]
    prefix, secret = rules.parse(token)
    assert j["prefix"] == prefix and j["createdBy"] == uid(world, "quinn")
    # the secret is nowhere: not in any table, not in audit, not in the list, not in a re-read
    async with engine.connect() as c:
        row = (await c.execute(text("select secret_hmac, scopes from api_keys where id=:i"), {"i": j["id"]})).one()
        assert bytes(row[0]) == rules.digest(pepper.values[PEPPER_NAME], secret) and secret.encode() not in bytes(row[0])
        for table in ("api_keys", "audit_logs", "users", "user_identities", "roles", "project_memberships"):
            assert (
                await c.execute(text(f"select count(*) from {table} t where t::text like :s"), {"s": f"%{secret}%"})
            ).scalar_one() == 0, table  # noqa: S608
    lst = await client.get(K(world), headers=H(issuer, world, "quinn"))
    assert (
        secret not in lst.text
        and "token" not in lst.json()["items"][0]
        and "secret" not in lst.text.lower()
        and "hmac" not in lst.text.lower()
    )
    rows = await audit(engine, "api_key.create", j["id"])
    assert len(rows) == 1 and secret not in str(rows) and rows[0][0]["prefix"] == prefix


async def test_creation_validation_and_mandatory_expiry(client, issuer, world):
    h = H(issuer, world, "quinn")
    ok = {"name": "n", "scopes": ["run:read"], "expiresInDays": 1}
    for bad in (
        {**ok, "name": ""},
        {**ok, "scopes": []},
        {**ok, "scopes": ["nope:x"]},
        {**ok, "expiresInDays": 0},
        {**ok, "expiresInDays": 366},
        {k: v for k, v in ok.items() if k != "expiresInDays"},
        {**ok, "extra": 1},
        {**ok, "expiresInDays": "30"},
        {**ok, "scopes": "run:read"},
        {**ok, "scopes": ["user:approve"]},  # a SYSTEM permission is not a project scope
    ):
        assert (await client.post(K(world), json=bad, headers=h)).status_code == 422, bad
    assert (await client.post(K(world), json={**ok, "expiresInDays": 365}, headers=h)).status_code == 201


@pytest.mark.parametrize("scope", FORBIDDEN)
async def test_a_key_can_never_be_issued_identity_or_lifecycle_power(client, issuer, world, scope):
    r = await make(client, issuer, world, scopes=("run:read", scope))
    assert r.status_code == 422 and "may not hold" in r.text


async def test_a_key_never_exceeds_its_creator_and_there_is_no_privileged_bypass(client, issuer, world, engine):
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text("insert into roles (name, normalized_name, scope) values ('tst-keymgr','tst-keymgr','project') returning id")
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'project',id,'project' "
                "from permissions where code in ('api_key:manage','run:read','project:read')"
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
    r = await make(client, issuer, world, who="target", scopes=("run:read", "run:create"))  # target lacks run:create
    assert r.status_code == 403 and "do not hold" in r.text and "run:create" in r.text
    assert (await make(client, issuer, world, who="target", scopes=("run:read",))).status_code == 201
    async with engine.connect() as c:  # the refusal left nothing behind
        assert (await c.execute(text("select count(*) from api_keys where project_id=:p"), {"p": P(world)})).scalar_one() == 1


async def test_only_api_key_managers_of_that_project_can_touch_keys(client, issuer, world):
    assert (await make(client, issuer, world, who="alice")).status_code == 403  # viewer
    assert (await client.get(K(world), headers=H(issuer, world, "alice"))).status_code == 403
    assert (await make(client, issuer, world, who="bob")).status_code == 404  # member of another project
    assert (await client.get(K(world), headers=H(issuer, world, "bob"))).status_code == 404
    assert (await client.post(K(world), json={"name": "x", "scopes": ["run:read"], "expiresInDays": 1})).status_code == 401
    assert (await make(client, issuer, world, who="useradm")).status_code == 404  # a system role is not a project role


# ------------------------------------------------------------------------------------------------------- using a key
async def test_a_key_acts_as_exactly_its_scopes_inside_exactly_its_project(client, issuer, world, engine):
    token = (await make(client, issuer, world, scopes=("run:read", "workflow:read", "project:read"))).json()["token"]
    kb = bearer(token)
    base = f"/api/v1/projects/{P(world)}"
    assert (await client.get(f"{base}/runs", headers=kb)).status_code == 200
    assert (await client.get(f"{base}/workflows", headers=kb)).status_code == 200
    assert (await client.get(base, headers=kb)).status_code == 200
    assert (await client.get(f"{base}/agents", headers=kb)).status_code == 403  # agent:read was not granted
    assert (
        await client.post(f"{base}/runs", json={"workflowId": str(uuid.uuid4()), "instruction": "x"}, headers=kb)
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/projects/{P(world, 'B')}/runs", headers=kb)
    ).status_code == 404  # another project: invisible
    assert [p["id"] for p in (await client.get("/api/v1/projects", headers=kb)).json()["items"]] == [P(world)]
    for url in ("/api/v1/admin/users", "/api/v1/roles", "/api/v1/permissions"):  # no system power at all
        assert (await client.get(url, headers=kb)).status_code == 403, url
    assert (await client.post("/api/v1/projects", json={"name": f"k-{uuid.uuid4().hex[:6]}"}, headers=kb)).status_code == 403
    assert (await client.get(f"{base}/api-keys", headers=kb)).status_code == 403  # cannot manage keys
    assert (await client.get(f"{base}/members", headers=kb)).status_code == 403  # nor see members (not granted)


async def test_a_key_can_start_a_run_which_is_owned_by_its_own_service_principal(client, issuer, world, cfg, engine):
    wid = await publish(client, issuer, world)
    scopes = ("run:create", "run:read", "workflow:execute", "workflow:read")
    # a key has its own identity and role, so a role-assigned workflow is not its own unless it may see them all
    without = (await make(client, issuer, world, scopes=scopes)).json()
    r = await client.post(f"/api/v1/projects/{P(world)}/runs", json=run_body(wid), headers=bearer(without["token"]))
    assert r.status_code == 404, r.text
    j = (await make(client, issuer, world, scopes=(*scopes, "workflow:read_all"))).json()
    r = await client.post(f"/api/v1/projects/{P(world)}/runs", json=run_body(wid), headers=bearer(j["token"]))
    assert r.status_code == 202, r.text
    async with engine.connect() as c:
        owner, kind, name = (
            await c.execute(
                text("select u.id, u.kind, u.display_name from runs r join users u on u.id=r.initiated_by where r.id=:i"),
                {"i": r.json()["id"]},
            )
        ).one()
    assert kind == "service" and name.startswith("api-key: ") and str(owner) != uid(world, "quinn")  # not the creator
    from nexus.application import rbac_service

    async with engine.connect() as c:  # the tool gate's live check sees exactly the scopes
        perms = await rbac_service.active_project_permissions(c, uuid.UUID(P(world)), owner)
    assert perms == {"run:create", "run:read", "workflow:execute", "workflow:read", "workflow:read_all"}


async def test_last_used_is_recorded_but_not_on_every_request(client, issuer, world, engine):
    j = (await make(client, issuer, world)).json()
    kb = bearer(j["token"])
    assert (await client.get(K(world), headers=H(issuer, world, "quinn"))).json()["items"][0]["lastUsedAt"] is None
    await client.get(f"/api/v1/projects/{P(world)}/runs", headers=kb)
    first = (await client.get(K(world), headers=H(issuer, world, "quinn"))).json()["items"][0]["lastUsedAt"]
    assert first is not None
    for _ in range(3):
        await client.get(f"/api/v1/projects/{P(world)}/runs", headers=kb)
    assert (await client.get(K(world), headers=H(issuer, world, "quinn"))).json()["items"][0]["lastUsedAt"] == first  # throttled


# -------------------------------------------------------------------------------------- every failure looks the same
async def test_every_authentication_failure_is_the_same_401(client, issuer, world, engine, pepper):
    j = (await make(client, issuer, world)).json()
    prefix, secret = rules.parse(j["token"])
    url = f"/api/v1/projects/{P(world)}/runs"
    cases = {
        "wrong secret": f"nxs_{prefix}_{'A' * 43}",
        "unknown prefix": f"nxs_{'z' * 8}_{secret}" if prefix != "z" * 8 else f"nxs_{'y' * 8}_{secret}",
        "malformed": "nxs_nope",
        "truncated": j["token"][:-1],
        "empty after marker": "nxs_",
        "uppercase prefix": j["token"].replace(prefix, prefix.upper()) if prefix.upper() != prefix else "nxs_ABCDEFGH_" + secret,
    }
    bodies = set()
    for name, t in cases.items():
        r = await client.get(url, headers=bearer(t))
        assert r.status_code == 401, (name, r.status_code)
        bodies.add((r.json()["code"], r.json()["detail"]))
    assert len(bodies) == 1, bodies  # no failure mode is distinguishable from another
    # expired
    async with engine.begin() as c:
        await c.execute(text("update api_keys set expires_at = now() - interval '1 second' where id=:i"), {"i": j["id"]})
    r = await client.get(url, headers=bearer(j["token"]))
    assert r.status_code == 401 and (r.json()["code"], r.json()["detail"]) in bodies
    assert (await client.get(K(world), headers=H(issuer, world, "quinn"))).json()["items"][0]["status"] == "expired"


async def test_without_a_pepper_nothing_is_created_and_nothing_authenticates(client, issuer, world, pepper):
    j = (await make(client, issuer, world)).json()
    del pepper.values[PEPPER_NAME]
    r = await make(client, issuer, world)
    assert r.status_code == 503 and r.json()["code"] == "api_key.unavailable"
    assert (await client.get(f"/api/v1/projects/{P(world)}/runs", headers=bearer(j["token"]))).status_code == 401  # fails closed


async def test_rotating_the_pepper_invalidates_every_key(client, issuer, world, pepper):
    j = (await make(client, issuer, world)).json()
    url = f"/api/v1/projects/{P(world)}/runs"
    assert (await client.get(url, headers=bearer(j["token"]))).status_code == 200
    pepper.values[PEPPER_NAME] = "a-different-pepper-" + "y" * 20
    assert (await client.get(url, headers=bearer(j["token"]))).status_code == 401


# ----------------------------------------------------------------------------------------------------------- revoke
async def test_revocation_is_immediate_idempotent_and_project_scoped(client, issuer, world, engine):
    j = (await make(client, issuer, world)).json()
    q, url = H(issuer, world, "quinn"), f"/api/v1/projects/{P(world)}/runs"
    assert (await client.get(url, headers=bearer(j["token"]))).status_code == 200
    assert (await client.delete(f"{K(world)}/{j['id']}", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.delete(f"{K(world)}/{j['id']}", headers=q)).status_code == 204
    assert (await client.get(url, headers=bearer(j["token"]))).status_code == 401  # at once
    assert (await client.delete(f"{K(world)}/{j['id']}", headers=q)).status_code == 204  # idempotent
    assert (await client.get(K(world), headers=q)).json()["items"][0]["status"] == "revoked"
    assert len(await audit(engine, "api_key.revoke", j["id"])) == 1  # audited once
    assert (await client.delete(f"{K(world)}/{uuid.uuid4()}", headers=q)).status_code == 404
    other_pid = (
        await client.post("/api/v1/projects", json={"name": f"ak-{uuid.uuid4().hex[:8]}"}, headers=H(issuer, world, "sysadm"))
    ).json()["id"]
    other = (
        await client.post(
            f"/api/v1/projects/{other_pid}/api-keys",
            json={"name": "o", "scopes": ["run:read"], "expiresInDays": 5},
            headers=H(issuer, world, "sysadm"),
        )
    ).json()
    assert (
        await client.delete(f"{K(world)}/{other['id']}", headers=q)
    ).status_code == 404  # another project's key through A's URL
    assert (
        await client.get(f"/api/v1/projects/{other_pid}/runs", headers=bearer(other["token"]))
    ).status_code == 200  # and it is untouched


async def test_the_service_principal_is_disabled_on_revoke(client, issuer, world, engine):
    j = (await make(client, issuer, world)).json()
    await client.delete(f"{K(world)}/{j['id']}", headers=H(issuer, world, "quinn"))
    async with engine.connect() as c:
        st = (
            await c.execute(
                text(
                    "select u.status from users u join user_identities i on i.user_id=u.id where i.issuer='nexus:api-key' and i.subject=:s"
                ),
                {"s": j["id"]},
            )
        ).scalar_one()
    assert st == "disabled"


# --------------------------------------------------------------------------- the key's identity cannot be tampered with
async def test_key_roles_and_service_principals_cannot_be_edited_through_the_ordinary_apis(client, issuer, world, engine):
    j = (await make(client, issuer, world)).json()
    q = H(issuer, world, "quinn")
    async with engine.connect() as c:
        svc = str(
            (
                await c.execute(
                    text("select user_id from user_identities where issuer='nexus:api-key' and subject=:s"), {"s": j["id"]}
                )
            ).scalar_one()
        )
        key_role = str(
            (await c.execute(text("select id from roles where name=:n"), {"n": rules.role_name(j["id"])})).scalar_one()
        )
    builder = await role_id(engine, "project_builder")
    # nobody can hand the service principal more, take from it, or remove it through member/role endpoints
    assert (await client.put(f"{M(world)}/{svc}/roles/{builder}", headers=q)).status_code == 409
    assert (await client.put(f"{M(world)}/{svc}", json={"roleIds": [builder]}, headers=q)).status_code == 409
    assert (await client.post(M(world), json={"userId": svc, "roleIds": [builder]}, headers=q)).status_code == 409
    assert (await client.delete(f"{M(world)}/{svc}", headers=q)).status_code == 409
    assert (await client.delete(f"{M(world)}/{svc}/roles/{key_role}", headers=q)).status_code == 409
    # nor can the key's own role be given to a human or rewritten
    assert (await client.put(f"{M(world)}/{uid(world, 'alice')}/roles/{key_role}", headers=q)).status_code == 409
    assert (await client.put(f"{M(world)}/{uid(world, 'alice')}", json={"roleIds": [key_role]}, headers=q)).status_code == 409
    sysh = H(issuer, world, "sysadm")
    assert (
        await client.patch(f"/api/v1/roles/{key_role}", json={"permissions": ["agent:read"]}, headers={**sysh, "If-Match": '"1"'})
    ).status_code == 409
    assert (
        await client.post(
            "/api/v1/roles", json={"name": "apikey-forged", "scope": "project", "permissions": ["run:read"]}, headers=sysh
        )
    ).status_code == 409
    # and those roles stay out of the role catalogue
    names = [r["name"] for r in (await client.get("/api/v1/roles?limit=200", headers=sysh)).json()["items"]]
    assert not [n for n in names if n.startswith("apikey-")]
    # the key still has exactly its scopes
    assert (await client.get(f"/api/v1/projects/{P(world)}/agents", headers=bearer(j["token"]))).status_code == 403


# ------------------------------------------------------------------------------------------------- project lifecycle
async def test_keys_follow_the_project_lifecycle(client, issuer, world, cfg, engine):
    from tests.api.test_project_lifecycle_api import set_status

    scopes = ("run:read", "run:create", "workflow:execute", "workflow:read", "workflow:read_all")
    j = (await make(client, issuer, world, scopes=scopes)).json()
    wid = await publish(client, issuer, world)
    assert (await set_status(client, issuer, world, "inactive")).status_code == 200
    assert (await make(client, issuer, world)).status_code == 409  # no new keys while inactive
    assert (
        await client.get(f"/api/v1/projects/{P(world)}/runs", headers=bearer(j["token"]))
    ).status_code == 200  # reads still work
    r = await client.post(f"/api/v1/projects/{P(world)}/runs", json=run_body(wid), headers=bearer(j["token"]))
    assert r.status_code == 409 and "project.inactive" in r.text  # the key cannot run workflows
    assert (
        await client.delete(f"{K(world)}/{j['id']}", headers=H(issuer, world, "quinn"))
    ).status_code == 204  # revoke ALWAYS works
    assert (await set_status(client, issuer, world, "archived")).status_code == 200
    k2 = await client.delete(f"{K(world)}/{uuid.uuid4()}", headers=H(issuer, world, "quinn"))
    assert k2.status_code == 404  # (only a missing id is refused)


async def test_a_key_outlives_its_creators_membership_by_design(client, issuer, world, engine):
    """Pins decision N-40 so it is explicit, not accidental: scopes are checked against the creator when the key is ISSUED only."""
    async with engine.begin() as c:
        rid = (
            await c.execute(
                text(
                    "insert into roles (name, normalized_name, scope) values ('tst-keymgr2','tst-keymgr2','project') returning id"
                )
            )
        ).scalar_one()
        await c.execute(
            text(
                "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) select :r,'project',id,'project' "
                "from permissions where code in ('api_key:manage','run:read','project:read')"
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
    j = (await make(client, issuer, world, who="target", scopes=("run:read",))).json()
    assert (await client.delete(f"{M(world)}/{uid(world, 'target')}", headers=H(issuer, world, "quinn"))).status_code == 204
    assert (await client.get(f"/api/v1/projects/{P(world)}/runs", headers=bearer(j["token"]))).status_code == 200  # still valid
