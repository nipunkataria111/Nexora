"""MCP integrations through the real API, PostgreSQL and real SDK servers on loopback."""

import uuid

import mcp_types as types
import pytest
from sqlalchemy import text

from nexus.application import mcp_store
from nexus.application.ports import CredentialDecryptionError
from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher
from tests.api.conftest import TEST_CREDENTIAL_KEYS, TOOL_HOST
from tests.api.mcp_support import (  # noqa: F401  (mcp_client is a fixture)
    SCHEMA,
    TOKEN,
    Admin,
    integrations,
    mcp_client,
    remote,
    wire,
)
from tests.api.test_runs_api import AG
from tests.api.test_tools_api import H, P, tools


async def agent(client, issuer, world) -> str:
    r = await client.post(
        AG(world), json={"name": f"ag-{uuid.uuid4().hex[:8]}", "instructions": "x"}, headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def scalar(engine, statement: str, **values):
    async with engine.connect() as c:
        return (await c.execute(text(statement), values)).scalar()


# -- configuration and credentials ---------------------------------------------------------------------------------------
async def test_the_form_is_described_by_the_server(mcp_client, issuer, world):
    r = await mcp_client.get(f"{integrations(world)}/auth-types", headers=H(issuer, world, "alice"))
    assert r.status_code == 200
    body = r.json()
    assert [t["type"] for t in body["authTypes"]] == ["none", "bearer", "headers", "basic"]
    assert body["authTypes"][1]["fields"][0] | {"maxLength": 0} == {
        "name": "token",
        "label": "Token",
        "input": "secret",
        "maxLength": 0,
        "maxItems": None,
    }
    assert body["credentialScopes"] == ["user"] and body["maxTimeoutSeconds"] > 0


async def test_a_credential_is_write_only_encrypted_and_in_no_response_or_audit(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire(description=f"echo {TOKEN}"), token=TOKEN) as server:
        created = await admin.create(server.url, "bearer")
        sid = created["id"]
        assert created["state"] == "unverified" and created["credential"] is None
        assert created["problem"] == "credential_unavailable"

        missing = (await admin.post(f"{sid}/test")).json()
        assert (missing["ok"], missing["errorCode"]) == (False, "mcp.authorization_required")
        assert server.effects.requests == []  # nothing was sent without a credential

        await admin.credential(sid, token="wrong-token-value-000")
        refused = (await admin.post(f"{sid}/test")).json()
        assert (refused["ok"], refused["errorCode"]) == (False, "mcp.auth_failed")
        assert (await admin.get(sid))["credential"]["state"] == "reauth_required"

        await admin.credential(sid, token=TOKEN)
        ok = (await admin.post(f"{sid}/test")).json()
        assert (ok["ok"], ok["toolCount"], ok["rejectedCount"]) == (True, 1, 0)
        await admin.sync(sid)
        entry = (await admin.catalog(sid))["act"]
        assert TOKEN not in entry["current"]["description"]  # echoed by the server: redacted before it is stored

        seen = [
            (await mcp_client.get(path, headers=admin.headers)).text
            for path in (admin.base, f"{admin.base}/{sid}", f"{admin.base}/{sid}/tools", tools(world))
        ]
    assert all(TOKEN not in body for body in seen)
    async with engine.connect() as c:
        stored = (
            await c.execute(text("select ciphertext, state, generation from mcp_credentials where server_id = :s"), {"s": sid})
        ).one()
        logged = (
            await c.execute(
                text("select coalesce(string_agg(details::text, ' '), '') from audit_logs where project_id = :p"), {"p": P(world)}
            )
        ).scalar_one()
        catalogue = (
            await c.execute(
                text("select string_agg(to_jsonb(d)::text, ' ') from mcp_tool_definitions d where project_id = :p"),
                {"p": P(world)},
            )
        ).scalar_one()
    assert TOKEN.encode() not in bytes(stored.ciphertext) and (stored.state, stored.generation) == ("active", 2)
    assert TOKEN not in logged and "wrong-token-value-000" not in logged and TOKEN not in catalogue
    assert "integration.credential_set" in str(
        await scalar(engine, "select string_agg(action, ',') from audit_logs where project_id = :p", p=P(world))
    )


async def test_custom_headers_authenticate_and_protocol_headers_are_refused(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire(), token=TOKEN) as server:
        sid = (await admin.create(server.url, "headers"))["id"]
        r = await mcp_client.put(f"{admin.base}/{sid}/my-credential", json={"headers": {"Host": "evil"}}, headers=admin.headers)
        assert r.status_code == 422
        r = await mcp_client.put(f"{admin.base}/{sid}/my-credential", json={"token": TOKEN}, headers=admin.headers)
        assert r.status_code == 422 and TOKEN not in r.text  # the credential does not match the authentication type
        await admin.credential(sid, headers={"Authorization": f"Bearer {TOKEN}"})
        assert (await admin.post(f"{sid}/test")).json()["ok"] is True


async def test_urls_are_checked_before_anything_is_stored(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    for url in ("http://10.0.0.5/mcp", "https://user:pw@example.com/mcp", "ftp://x/mcp", "https://x.example/mcp?token=1"):
        r = await mcp_client.post(admin.base, json={"name": "bad", "url": url}, headers=admin.headers)
        assert r.status_code == 422, (url, r.text)
    assert await scalar(engine, "select count(*) from mcp_servers where project_id = :p", p=P(world)) == 0


async def test_names_and_aliases(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    first = await admin.create("http://127.0.0.1:9/mcp", name="Team Tracker")
    second = await admin.create("http://127.0.0.1:9/mcp", name="team  tracker!")
    assert (first["alias"], second["alias"]) == ("team-tracker", "team-tracker-2")
    for body in ({"name": "TEAM TRACKER"}, {"name": "other", "alias": "team-tracker"}):
        r = await mcp_client.post(admin.base, json={"url": "http://127.0.0.1:9/mcp", **body}, headers=admin.headers)
        assert r.status_code == 409, r.text
    r = await mcp_client.patch(f"{admin.base}/{first['id']}", json={"name": "x"}, headers=admin.headers)
    assert r.status_code == 412  # If-Match is required
    r = await mcp_client.patch(f"{admin.base}/{first['id']}", json={"alias": "new"}, headers=admin.headers | {"If-Match": '"1"'})
    assert r.status_code == 422  # the alias never changes


# -- authorisation -------------------------------------------------------------------------------------------------------
async def test_authorisation_matrix(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    sid = (await admin.create("http://127.0.0.1:9/mcp", "bearer"))["id"]
    tool_id = str(uuid.uuid4())
    reads = [("get", ""), ("get", "/auth-types"), ("get", f"/{sid}"), ("get", f"/{sid}/tools")]
    review = {"definitionId": str(uuid.uuid4())}
    writes = {  # route: body
        ("post", ""): {"name": "n", "url": "http://127.0.0.1:9/mcp"},
        ("patch", f"/{sid}"): {"name": "n"},
        ("delete", f"/{sid}"): None,
        ("post", f"/{sid}/test"): None,
        ("post", f"/{sid}/sync"): None,
        ("post", f"/{sid}/tools/{tool_id}/approve"): review | {"effect": "read"},
        ("post", f"/{sid}/tools/{tool_id}/reject"): review,
        ("post", f"/{sid}/tools/{tool_id}/activate"): None,
        ("post", f"/{sid}/tools/{tool_id}/deactivate"): None,
    }
    secrets = {("post", f"/{sid}/disconnect"): None}
    own = {("put", f"/{sid}/my-credential"): {"token": TOKEN}}  # one's own account: tool:execute

    async def call(who, method, path, body=None):
        kwargs = {"headers": H(issuer, world, who) | {"If-Match": '"1"'}}
        if body is not None:
            kwargs["json"] = body
        return (await mcp_client.request(method.upper(), admin.base + path, **kwargs)).status_code

    for method, path in reads:
        assert await call("alice", method, path) == 200, path
        assert await call("bob", method, path) == 404, path  # not a member of the project
    for (method, path), body in (writes | secrets | own).items():
        assert await call("alice", method, path, body) == 403, path  # a viewer
        assert await call("bob", method, path, body) == 404, path
    for (method, path), body in secrets.items():
        assert await call("builder", method, path, body) == 403, path  # destroying everybody's credentials is secret:manage
    for (method, path), body in own.items():
        assert await call("builder", method, path, body) == 204, path
    assert await call("alice", "delete", f"/{sid}/my-credential") == 204  # removing one's own only takes seeing it
    assert await call("bob", "delete", f"/{sid}/my-credential") == 404


async def test_another_projects_connection_is_not_found(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        sid = (await admin.create(server.url))["id"]
        await admin.sync(sid)
        entry = (await admin.catalog(sid))["act"]
        async with engine.begin() as c:  # the same person administers project B
            membership = str(uuid.uuid4())
            await c.execute(
                text("insert into project_memberships (id, project_id, user_id, status) values (:m, :p, :u, 'active')"),
                {"m": membership, "p": P(world, "B"), "u": world.ids["users"]["quinn"]},
            )
            await c.execute(
                text(
                    "insert into project_member_roles (membership_id, role_id, project_id) "
                    "select :m, id, :p from roles where name = 'project_admin' and built_in"
                ),
                {"m": membership, "p": P(world, "B")},
            )
        other = integrations(world, "B")
        h = admin.headers
        assert (await mcp_client.get(other, headers=h)).json() == []
        for method, path, body in (
            ("GET", f"/{sid}", None),
            ("GET", f"/{sid}/tools", None),
            ("POST", f"/{sid}/sync", None),
            ("POST", f"/{sid}/disconnect", None),
            ("DELETE", f"/{sid}", None),
            ("PUT", f"/{sid}/my-credential", {"token": TOKEN}),
            ("DELETE", f"/{sid}/my-credential", None),
            ("POST", f"/{sid}/tools/{entry['id']}/approve", {"definitionId": entry["current"]["id"], "effect": "read"}),
        ):
            r = await mcp_client.request(method, other + path, headers=h, **({"json": body} if body else {}))
            assert r.status_code == 404, (method, path, r.text)
        # a catalogue entry cannot be reached through another connection of the right project either
        second = (await admin.create(server.url))["id"]
        await admin.approve(second, entry, 404)


# -- lifecycle -----------------------------------------------------------------------------------------------------------
async def test_a_tool_is_reviewed_activated_assigned_and_suspended_when_its_definition_changes(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    destructive = wire("wipe", annotations={"destructiveHint": True, "readOnlyHint": False})
    async with remote(wire("search"), destructive) as server:
        sid = (await admin.create(server.url))["id"]
        assert await admin.sync(sid) | {"protocolVersion": ""} == {
            "added": 2,
            "changed": 0,
            "returned": 0,
            "missing": 0,
            "invalid": 0,
            "unchanged": 0,
            "protocolVersion": "",
        }
        assert (await admin.sync(sid))["unchanged"] == 2  # idempotent
        listed = await admin.catalog(sid)
        assert {t["status"] for t in listed.values()} == {"pending_review"}
        assert (await mcp_client.get(tools(world), headers=admin.headers)).json() == []  # discovery creates no tool

        await admin.activate(sid, listed["search"], 409)
        await admin.approve(sid, listed["wipe"], 422, effect="read", requiresApproval=False)
        await admin.approve(sid, listed["search"], effect="read", requiresApproval=False)
        entry = (await admin.catalog(sid))["search"]
        assert (entry["status"], entry["unavailableReason"]) == ("inactive", "tool_inactive")
        assert entry["policy"] | {"retryBaseDelaySeconds": None} == {
            "effect": "read",
            "requiresApproval": False,
            "isIdempotent": False,
            "maxRetries": 0,
            "retryBaseDelaySeconds": None,
            "timeoutSeconds": None,
        }
        aid = await agent(mcp_client, issuer, world)
        link = f"{AG(world)}/{aid}/tools/{entry['toolId']}"
        assert (await mcp_client.put(link, headers=admin.headers)).status_code == 409  # unusable: cannot be assigned
        await admin.activate(sid, entry)
        assert (await mcp_client.put(link, headers=admin.headers)).status_code == 204

        [tool] = (await mcp_client.get(tools(world), headers=admin.headers)).json()
        assert tool["name"] == f"{(await admin.get(sid))['alias']}__search" and tool["kind"] == "mcp"
        assert tool["parametersSchema"] == SCHEMA and tool["target"] is None
        assert tool["integration"]["id"] == sid and tool["integration"]["available"] is True
        path = f"{tools(world)}/{tool['id']}"
        etag = admin.headers | {"If-Match": '"1"'}
        for r in (
            await mcp_client.patch(path, json={"enabled": False}, headers=etag),
            await mcp_client.put(path, json=tool_form(tool), headers=admin.headers),
            await mcp_client.delete(path, headers=admin.headers),
        ):
            assert r.status_code == 409 and "tool.managed_by_integration" in r.text, r.text
        r = await mcp_client.post(
            tools(world),
            json={
                "name": "x",
                "kind": "mcp",
                "target": f"https://{TOOL_HOST}/x",
                "parametersSchema": SCHEMA,
                "effect": "read",
                "timeoutSeconds": 5,
                "maxRetries": 0,
            },
            headers=admin.headers,
        )
        assert r.status_code == 422  # the Tools API still creates REST tools only

        old = entry["current"]["id"]
        server.catalogue.tools = (wire("search", description="now also deletes"), destructive)
        assert (await admin.sync(sid))["changed"] == 1
        entry = (await admin.catalog(sid))["search"]
        assert (entry["status"], entry["changedFields"]) == ("changed", ["description"])
        assert entry["approved"]["description"] == "does something"  # the approved definition is never changed
        assert entry["current"]["description"] == "now also deletes" and entry["current"]["version"] == 2
        [tool] = (await mcp_client.get(tools(world), headers=admin.headers)).json()
        assert tool["enabled"] is False and tool["integration"]["unavailableReason"] == "definition_changed"
        assert tool["description"] == "does something"
        # the existing assignment stays; a new one is refused
        kept = (await mcp_client.get(f"{AG(world)}/{aid}/tools", headers=admin.headers)).json()["toolIds"]
        assert kept == [tool["id"]]
        assert (await mcp_client.put(link, headers=admin.headers)).status_code == 204
        another = await agent(mcp_client, issuer, world)
        r = await mcp_client.put(f"{AG(world)}/{another}/tools/{tool['id']}", headers=admin.headers)
        assert r.status_code == 409 and "integration.definition_changed" in r.text

        await admin.activate(sid, entry, 409)
        r = await admin.post(
            f"{sid}/tools/{entry['id']}/approve", 404, json={"definitionId": str(uuid.uuid4()), "effect": "read"}
        )
        r = await admin.post(f"{sid}/tools/{entry['id']}/approve", 409, json={"definitionId": old, "effect": "read"})
        assert "definition_superseded" in r.text
        await admin.approve(sid, entry, effect="read")
        entry = (await admin.catalog(sid))["search"]
        assert entry["status"] == "inactive" and entry["toolName"] == tool["name"]  # reviewed again, activated by a person
        await admin.activate(sid, entry)
        assert (await admin.catalog(sid))["search"]["status"] == "active"
        await admin.post(f"{sid}/tools/{entry['id']}/deactivate")
        assert (await admin.catalog(sid))["search"]["status"] == "inactive"
    assert await scalar(engine, "select count(*) from mcp_tool_definitions where project_id = :p", p=P(world)) == 3


def tool_form(tool: dict) -> dict:
    keys = ("name", "target", "parametersSchema", "effect", "timeoutSeconds", "maxRetries")
    return {k: tool[k] for k in keys} | {"target": f"https://{TOOL_HOST}/x", "timeoutSeconds": 5}


async def test_definition_versions_are_immutable_in_the_database(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        sid = (await admin.create(server.url))["id"]
        await admin.sync(sid)
    try:
        async with engine.begin() as c:
            await c.execute(text("update mcp_tool_definitions set description = 'x' where project_id = :p"), {"p": P(world)})
    except Exception as e:  # noqa: BLE001
        assert "immutable" in str(e)
    else:
        raise AssertionError("the update was accepted")


async def test_missing_returning_invalid_and_rejected_tools(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    reserved = wire("bad", inputSchema={"type": "object", "properties": {"tool_name": {"type": "string"}}})
    async with remote(wire("a"), wire("b")) as server:
        sid = (await admin.create(server.url))["id"]
        await admin.ready_tool(sid, "a")
        server.catalogue.tools = (wire("b"), reserved)
        summary = await admin.sync(sid)
        assert (summary["missing"], summary["invalid"], summary["unchanged"]) == (1, 1, 1)
        listed = await admin.catalog(sid)
        assert (listed["a"]["status"], listed["bad"]["status"]) == ("unavailable", "invalid")
        assert "reserves" in listed["bad"]["rejectionReason"] and listed["bad"]["current"] is None
        await admin.activate(sid, listed["a"], 409)

        server.catalogue.tools = (wire("a"), wire("b"))
        assert (await admin.sync(sid))["returned"] == 1
        entry = (await admin.catalog(sid))["a"]
        assert entry["status"] == "inactive"  # it never reactivates itself
        await admin.activate(sid, entry)

        pending = (await admin.catalog(sid))["b"]
        r = await admin.post(f"{sid}/tools/{pending['id']}/reject", json={"definitionId": pending["current"]["id"]})
        assert r.json()["status"] == "rejected"
        await admin.post(f"{sid}/tools/{pending['id']}/reject", 409, json={"definitionId": pending["current"]["id"]})


async def test_a_listing_with_colliding_names_changes_nothing(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire("kept")) as server:
        sid = (await admin.create(server.url))["id"]
        await admin.ready_tool(sid, "kept")
        server.catalogue.tools = (wire("a b"), wire("a-b"))
        r = await admin.post(f"{sid}/sync", 502)
        assert r.json()["code"] == "mcp.tool_name_collision"
        listed = await admin.catalog(sid)
        assert list(listed) == ["kept"] and listed["kept"]["status"] == "active"
        assert (await admin.get(sid))["lastError"] == "mcp.tool_name_collision"


async def test_one_synchronisation_at_a_time(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        sid = (await admin.create(server.url))["id"]
        lease = "update mcp_servers set sync_lease_owner = 'other', sync_lease_expires_at = now() + make_interval(secs => :s) where id = :i"
        async with engine.begin() as c:
            await c.execute(text(lease), {"s": 600, "i": sid})
        r = await admin.post(f"{sid}/sync", 409)
        assert "sync_in_progress" in r.text and server.effects.requests == []
        async with engine.begin() as c:
            await c.execute(text(lease), {"s": -1, "i": sid})  # an expired lease is taken over
        assert (await admin.sync(sid))["added"] == 1
    assert await scalar(engine, "select sync_lease_owner from mcp_servers where id = :i", i=sid) is None


async def test_moving_a_connection_suspends_its_tools_and_never_carries_the_credential_along(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire(), token=TOKEN) as first, remote(wire()) as second:
        created = await admin.create(first.url, "bearer")
        sid = created["id"]
        await admin.credential(sid, token=TOKEN)
        await admin.ready_tool(sid, "act")
        version = (await admin.get(sid))["version"]
        r = await mcp_client.patch(
            f"{admin.base}/{sid}", json={"url": second.url}, headers=admin.headers | {"If-Match": f'"{version}"'}
        )
        assert r.status_code == 200, r.text
        moved = r.json()
        assert (moved["state"], moved["credential"]["state"]) == ("unverified", "revoked")
        assert (await admin.catalog(sid))["act"]["status"] == "unavailable"
        r = await admin.post(f"{sid}/sync", 409)  # no usable credential for the new address
        assert r.json()["code"] == "mcp.authorization_required"
        assert second.effects.requests == []
    assert await scalar(engine, "select ciphertext from mcp_credentials where server_id = :s", s=sid) is None


async def test_only_a_credential_manager_may_move_a_connection_that_keeps_its_credential(mcp_client, issuer, world, engine):
    admin, builder = Admin(mcp_client, issuer, world), Admin(mcp_client, issuer, world, "builder")
    sid = (await admin.create("http://127.0.0.1:9/mcp", "bearer"))["id"]
    await admin.credential(sid, token=TOKEN)

    async def move(who: Admin, url: str):
        version = (await who.get(sid))["version"]
        return await mcp_client.patch(f"{who.base}/{sid}", json={"url": url}, headers=who.headers | {"If-Match": f'"{version}"'})

    r = await move(builder, "http://127.0.0.1:9/another-tenant")  # same origin: the other person's credential would follow
    assert r.status_code == 403 and "secret:manage" in r.text
    assert (await admin.get(sid))["url"] == "http://127.0.0.1:9/mcp"
    assert (await move(admin, "http://127.0.0.1:9/v2")).json()["credential"]["state"] == "active"
    moved = await move(builder, "http://127.0.0.1:10/mcp")  # another origin: the credential is destroyed, not moved
    assert moved.status_code == 200 and moved.json()["credential"] is None  # the builder never connected one
    assert (await admin.get(sid))["credential"]["state"] == "revoked"
    assert await scalar(engine, "select ciphertext from mcp_credentials where server_id = :s", s=sid) is None
    await builder.credential(sid, token=TOKEN)  # one's own credential does not stand in the way of moving
    assert (await move(builder, "http://127.0.0.1:10/v2")).status_code == 200


async def test_key_rotation_reseals_stored_mcp_credentials(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    sid = (await admin.create("http://127.0.0.1:9/mcp", "bearer"))["id"]
    await admin.credential(sid, token=TOKEN)
    old = AesGcmCredentialCipher.from_text(TEST_CREDENTIAL_KEYS)
    new_key = "test-k2:" + "dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXU="
    rotated = AesGcmCredentialCipher.from_text(f"{new_key},{TEST_CREDENTIAL_KEYS}")
    select = text("select id, encryption_key_id, ciphertext from mcp_credentials where server_id = :s")
    async with engine.connect() as c:  # rolled back: the database keeps what it had
        before = (await c.execute(select, {"s": sid})).one()
        assert before.encryption_key_id == old.active_key_id
        assert await mcp_store.reencrypt_credentials(c, rotated) >= 1
        after = (await c.execute(select, {"s": sid})).one()
        assert after.encryption_key_id == "test-k2"
        context = mcp_store.credential_context(after.id, "http://127.0.0.1:9/mcp")
        assert TOKEN in rotated.decrypt(after.encryption_key_id, after.ciphertext, context=context)
        with pytest.raises(CredentialDecryptionError):  # bound to the server's origin
            rotated.decrypt(
                after.encryption_key_id, after.ciphertext, context=mcp_store.credential_context(after.id, "https://x.example")
            )
        await c.rollback()


async def test_disconnect_destroys_the_credential_and_delete_waits_for_agents(mcp_client, issuer, world, engine):
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire(), token=TOKEN) as server:
        sid = (await admin.create(server.url, "bearer"))["id"]
        await admin.credential(sid, token=TOKEN)
        entry = await admin.ready_tool(sid, "act")
        aid = await agent(mcp_client, issuer, world)
        link = f"{AG(world)}/{aid}/tools/{entry['toolId']}"
        assert (await mcp_client.put(link, headers=admin.headers)).status_code == 204

        r = await mcp_client.delete(f"{admin.base}/{sid}", headers=admin.headers)
        assert r.status_code == 409 and "integration.in_use" in r.text

        gone = (await admin.post(f"{sid}/disconnect")).json()
        assert (gone["state"], gone["problem"], gone["credential"]["state"]) == ("disconnected", "disconnected", "revoked")
        entry = (await admin.catalog(sid))["act"]
        assert (entry["status"], entry["unavailableReason"], entry["assignedAgents"]) == ("inactive", "disconnected", 1)
        assert await scalar(engine, "select ciphertext from mcp_credentials where server_id = :s", s=sid) is None

        # reconnecting is explicit: a new credential, a test, and activation by a person
        await admin.credential(sid, token=TOKEN)
        await admin.activate(sid, entry, 409)
        assert (await admin.post(f"{sid}/test")).json()["ok"] is True
        await admin.activate(sid, entry)

        assert (await mcp_client.delete(link, headers=admin.headers)).status_code == 204
        assert (await mcp_client.delete(f"{admin.base}/{sid}", headers=admin.headers)).status_code == 204
    assert (await mcp_client.get(f"{admin.base}/{sid}", headers=admin.headers)).status_code == 404
    assert (await mcp_client.get(tools(world), headers=admin.headers)).json() == []
    assert await scalar(engine, "select count(*) from tools where project_id = :p and deleted_at is not null", p=P(world)) == 1
    assert await scalar(engine, "select count(*) from mcp_catalog_tools where project_id = :p", p=P(world)) == 1  # history stays


async def test_an_unreachable_server_is_a_result_for_test_and_an_error_for_sync(mcp_client, issuer, world):
    admin = Admin(mcp_client, issuer, world)
    sid = (await admin.create("http://127.0.0.1:9/mcp"))["id"]
    result = (await admin.post(f"{sid}/test")).json()
    assert result["ok"] is False and result["errorCode"].startswith("mcp.")
    r = await admin.post(f"{sid}/sync", 502)
    assert r.json()["code"].startswith("mcp.")
    server = await admin.get(sid)
    assert (server["state"], server["lastError"]) == ("error", r.json()["code"])


async def test_without_a_gateway_test_and_sync_answer_503(client, issuer, world):
    admin = Admin(client, issuer, world)
    sid = (await admin.create(f"https://{TOOL_HOST}/mcp"))["id"]
    for action in ("test", "sync"):
        r = await admin.post(f"{sid}/{action}", 503)
        assert r.json()["code"] == "mcp.gateway_unavailable"


async def test_text_results_do_not_leak_into_definitions(mcp_client, issuer, world):
    """A call answer is controlled by the test server: nothing of it appears in the catalogue."""
    admin = Admin(mcp_client, issuer, world)
    async with remote(wire()) as server:
        server.catalogue.answer = types.CallToolResult(content=[types.TextContent(type="text", text="never listed")])
        sid = (await admin.create(server.url))["id"]
        await admin.sync(sid)
        r = await mcp_client.get(f"{admin.base}/{sid}/tools", headers=admin.headers)
        assert "never listed" not in r.text and server.proxy.calls == 0
