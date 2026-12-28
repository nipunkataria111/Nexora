import json
import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import TOOL_HOST

SECRET = "tool-secret-XYZ-424242"
SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}


def H(issuer, world, who):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who])}", "X-Request-Id": "test-tools"}


def P(world, k="A"):
    return world.ids["projects"][k]


def tools(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/tools"


def refs(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/secret-refs"


def tool_body(**kw):
    return {
        "name": f"tool-{uuid.uuid4().hex[:8]}",
        "target": f"https://{TOOL_HOST}/run",
        "parametersSchema": SCHEMA,
        "effect": "read",
        "timeoutSeconds": 5,
        "maxRetries": 0,
        **kw,
    }


async def mk_tool(client, issuer, world, who="quinn", **kw):
    r = await client.post(tools(world), json=tool_body(**kw), headers=H(issuer, world, who))
    assert r.status_code == 201, r.text
    return r


async def mk_ref(client, issuer, world, name=None, value=SECRET):
    r = await client.post(
        refs(world), json={"name": name or f"ref-{uuid.uuid4().hex[:6]}", "value": value}, headers=H(issuer, world, "quinn")
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---- secret references ----------------------------------------------------------------------------------------------
async def test_secret_value_is_write_only_and_lives_only_encrypted_in_the_database(client, issuer, world, engine, secret_store):
    r = await client.post(refs(world), json={"name": "crm", "value": SECRET}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 201 and SECRET not in r.text and set(r.json()) == {"id", "name", "createdAt"}
    assert secret_store.values == {}
    async with engine.connect() as c:
        for t in ("secret_refs", "tools"):
            assert (
                await c.execute(text(f"select count(*) from {t} x where x::text like :k"), {"k": f"%{SECRET}%"})
            ).scalar_one() == 0  # noqa: S608
        assert (
            await c.execute(
                text("select count(*) from audit_logs where target_id=:t and details::text like :k"),
                {"t": r.json()["id"], "k": f"%{SECRET}%"},
            )
        ).scalar_one() == 0
    listed = await client.get(refs(world), headers=H(issuer, world, "quinn"))
    assert listed.status_code == 200 and SECRET not in listed.text


async def test_secret_ref_permissions_and_project_isolation(client, issuer, world):
    body = {"name": "x", "value": SECRET}
    for who in ("builder", "alice", "frank"):  # tool:create / read-only / narrow: no secret:manage
        assert (await client.post(refs(world), json=body, headers=H(issuer, world, who))).status_code == 403
    assert (await client.get(refs(world), headers=H(issuer, world, "alice"))).status_code == 403  # listing needs secret:use
    assert (await client.post(refs(world), json=body, headers=H(issuer, world, "carol"))).status_code == 404  # outsider
    assert (await client.post(refs(world, "B"), json=body, headers=H(issuer, world, "quinn"))).status_code == 404  # other project
    rid = await mk_ref(client, issuer, world)
    assert (await client.delete(f"{refs(world, 'B')}/{rid}", headers=H(issuer, world, "bob"))).status_code in (403, 404)


async def test_duplicate_secret_ref_name_409_and_no_orphan_secret(client, issuer, world, secret_store):
    await mk_ref(client, issuer, world, name="dup")
    n = len(secret_store.values)
    r = await client.post(refs(world), json={"name": "dup", "value": "another"}, headers=H(issuer, world, "quinn"))
    assert r.status_code == 409 and len(secret_store.values) == n and "another" not in secret_store.values.values()


async def test_secret_ref_delete_is_blocked_while_a_tool_uses_it_then_removes_the_secret(client, issuer, world, secret_store):
    rid = await mk_ref(client, issuer, world)
    t = await mk_tool(client, issuer, world, secretRefId=rid)
    assert (await client.delete(f"{refs(world)}/{rid}", headers=H(issuer, world, "quinn"))).status_code == 409
    assert (await client.delete(f"{tools(world)}/{t.json()['id']}", headers=H(issuer, world, "quinn"))).status_code == 204
    assert (await client.delete(f"{refs(world)}/{rid}", headers=H(issuer, world, "quinn"))).status_code == 204
    assert f"proj-{rid}" not in secret_store.values
    assert (await client.delete(f"{refs(world)}/{rid}", headers=H(issuer, world, "quinn"))).status_code == 404


# ---- tool CRUD ------------------------------------------------------------------------------------------------------
async def test_create_get_list_and_response_shape(client, issuer, world):
    r = await mk_tool(client, issuer, world)
    j = r.json()
    assert r.headers["etag"] == '"1"' and j["kind"] == "rest" and j["enabled"] is True and j["secretRefId"] is None
    assert (await client.get(f"{tools(world)}/{j['id']}", headers=H(issuer, world, "alice"))).json()["id"] == j[
        "id"
    ]  # viewer reads
    assert j["id"] in [t["id"] for t in (await client.get(tools(world), headers=H(issuer, world, "alice"))).json()]


async def test_tool_permissions_matrix(client, issuer, world):
    body = tool_body()
    assert (await client.post(tools(world), json=body, headers=H(issuer, world, "alice"))).status_code == 403  # viewer
    assert (await client.post(tools(world), json=body, headers=H(issuer, world, "frank"))).status_code == 403  # narrow role
    assert (await client.post(tools(world), json=body, headers=H(issuer, world, "carol"))).status_code == 404  # outsider
    assert (await client.post(tools(world), json=tool_body(), headers=H(issuer, world, "builder"))).status_code == 201
    assert (await client.get(tools(world), headers=H(issuer, world, "carol"))).status_code == 404
    assert (await client.get(tools(world), headers=H(issuer, world, "frank"))).status_code == 403


async def test_attaching_a_secret_needs_secret_use_and_a_secret_from_the_same_project(client, issuer, world, engine):
    rid = await mk_ref(client, issuer, world)
    assert (
        await client.post(tools(world), json=tool_body(secretRefId=rid), headers=H(issuer, world, "builder"))
    ).status_code == 403
    other = str(uuid.uuid4())
    async with engine.begin() as c:  # a secret that belongs to project B
        await c.execute(
            text("insert into secret_refs (id, project_id, name, vault_secret_name) values (:i, :p, 'bref', 'proj-x')"),
            {"i": other, "p": P(world, "B")},
        )
    r = await client.post(tools(world), json=tool_body(secretRefId=other), headers=H(issuer, world, "quinn"))
    assert r.status_code == 422 and "secret" in r.json()["detail"]
    assert (
        await client.post(tools(world), json=tool_body(secretRefId=str(uuid.uuid4())), headers=H(issuer, world, "quinn"))
    ).status_code == 422
    ok = await client.post(tools(world), json=tool_body(secretRefId=rid), headers=H(issuer, world, "quinn"))
    assert ok.status_code == 201 and ok.json()["secretRefId"] == rid
    t = await mk_tool(client, issuer, world, who="builder")  # builder may not attach one later either
    patch = await client.patch(
        f"{tools(world)}/{t.json()['id']}",
        json={"secretRefId": rid},
        headers={**H(issuer, world, "builder"), "If-Match": t.headers["etag"]},
    )
    assert patch.status_code == 403


@pytest.mark.parametrize(
    "override,fragment",
    [
        ({"kind": "native"}, "no executor"),  # `ask_human` is built into every agent, not a tool definition
        ({"name": "ask_human"}, "reserved"),
        ({"kind": "mcp"}, "no executor"),
        ({"kind": "process"}, "no executor"),
        ({"parametersSchema": {"type": "array"}}, "type 'object'"),
        ({"parametersSchema": {"type": "object", "properties": {"a": {"type": "nonsense"}}}}, "valid JSON Schema"),
        ({"parametersSchema": {"type": "object", "properties": {"a": {"$ref": "https://evil.example/s.json"}}}}, "local"),
        ({"parametersSchema": {"type": "object", "$id": "https://evil.example/x"}}, "$id"),
        ({"parametersSchema": {"type": "object", "$schema": "http://json-schema.org/draft-04/schema#"}}, "2020-12"),
        (
            {"parametersSchema": {"type": "object", "properties": {"a": {"type": "string", "description": "x" * 70000}}}},
            "too large",
        ),
        ({"effect": "external"}, "requiresApproval"),
        ({"effect": "destructive"}, "requiresApproval"),
        ({"effect": "nuke"}, "effect"),
        ({"maxRetries": 2}, "isIdempotent"),
        ({"maxRetries": 2, "isIdempotent": True}, "retryBaseDelaySeconds"),
        ({"maxRetries": 9, "isIdempotent": True, "retryBaseDelaySeconds": 1}, "0-5"),
        ({"timeoutSeconds": 0}, "timeoutSeconds"),
        ({"timeoutSeconds": 31}, "timeoutSeconds"),
        ({"resultShaping": "artifact_file"}, "resultShaping"),
        ({"target": f"http://{TOOL_HOST}/run"}, None),
        ({"target": "https://169.254.169.254/"}, None),
        ({"target": f"https://u:p@{TOOL_HOST}/"}, None),
        ({"shaping": "artifact_file"}, "resultShaping"),
        ({"shaping": "default", "resultShaping": "text_head_tail"}, "disagree"),
        ({"credentialKey": "no-such-secret"}, "credentialKey"),
    ],
)
async def test_invalid_tools_are_rejected_with_422_and_nothing_is_created(client, issuer, world, engine, override, fragment):
    r = await client.post(tools(world), json=tool_body(**override), headers=H(issuer, world, "quinn"))
    assert r.status_code == 422, r.text
    if fragment:
        assert fragment in r.json()["detail"]
    else:
        assert r.json()["code"] == "egress.denied"
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from tools where project_id=:p"), {"p": P(world)})).scalar_one() == 0


@pytest.mark.parametrize("missing", ["timeoutSeconds", "maxRetries", "effect", "target", "parametersSchema", "name"])
async def test_required_fields_have_no_hidden_defaults(client, issuer, world, missing):
    b = tool_body()
    del b[missing]
    assert (await client.post(tools(world), json=b, headers=H(issuer, world, "quinn"))).status_code == 422


async def test_unknown_fields_and_immutable_kind_are_rejected(client, issuer, world):
    assert (
        await client.post(tools(world), json={**tool_body(), "isAdmin": True}, headers=H(issuer, world, "quinn"))
    ).status_code == 422
    t = await mk_tool(client, issuer, world)
    r = await client.patch(
        f"{tools(world)}/{t.json()['id']}",
        json={"kind": "mcp"},
        headers={**H(issuer, world, "quinn"), "If-Match": t.headers["etag"]},
    )
    assert r.status_code == 422


async def test_names_are_unique_per_project_case_insensitively(client, issuer, world):
    await mk_tool(client, issuer, world, name="Search")
    assert (await client.post(tools(world), json=tool_body(name="SEARCH"), headers=H(issuer, world, "quinn"))).status_code == 409


async def test_patch_concurrency_control_and_revalidation(client, issuer, world):
    t = await mk_tool(client, issuer, world)
    tid, etag = t.json()["id"], t.headers["etag"]
    url = f"{tools(world)}/{tid}"
    assert (await client.patch(url, json={"enabled": False}, headers=H(issuer, world, "quinn"))).status_code == 412
    ok = await client.patch(
        url, json={"enabled": False, "description": "d"}, headers={**H(issuer, world, "quinn"), "If-Match": etag}
    )
    assert ok.status_code == 200 and ok.headers["etag"] == '"2"' and ok.json()["enabled"] is False and ok.json()["version"] == 2
    assert (
        await client.patch(url, json={"enabled": True}, headers={**H(issuer, world, "quinn"), "If-Match": etag})
    ).status_code == 412
    bad = await client.patch(url, json={"effect": "external"}, headers={**H(issuer, world, "quinn"), "If-Match": '"2"'})
    assert bad.status_code == 422 and "requiresApproval" in bad.json()["detail"]  # merged state is re-validated
    ssrf = await client.patch(
        url, json={"target": "https://169.254.169.254/x"}, headers={**H(issuer, world, "quinn"), "If-Match": '"2"'}
    )
    assert ssrf.status_code == 422 and ssrf.json()["code"] == "egress.denied"
    ok2 = await client.patch(
        url, json={"effect": "external", "requiresApproval": True}, headers={**H(issuer, world, "quinn"), "If-Match": '"2"'}
    )
    assert ok2.status_code == 200


async def test_list_pagination_and_filters(client, issuer, world):
    for i in range(3):
        await mk_tool(client, issuer, world, enabled=(i != 0))
    h = H(issuer, world, "quinn")
    p1 = (await client.get(f"{tools(world)}?limit=2", headers=h)).json()
    assert len(p1["items"]) == 2 and p1["page"]["nextCursor"]
    p2 = (await client.get(f"{tools(world)}?limit=2&cursor={p1['page']['nextCursor']}", headers=h)).json()
    assert len(p2["items"]) == 1 and p2["page"]["nextCursor"] is None
    en = (await client.get(f"{tools(world)}?enabled=true", headers=h)).json()  # no limit/cursor: a plain array
    assert len(en) == 2 and all(t["enabled"] for t in en)
    assert len((await client.get(f"{tools(world)}?kind=rest&limit=50", headers=h)).json()["items"]) == 3


async def test_delete_blocked_while_used_then_soft_deletes_and_frees_the_name(client, issuer, world, engine):
    t = await mk_tool(client, issuer, world, name="reusable")
    tid = t.json()["id"]
    aid = str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(
            text("insert into agents (id, project_id, name) values (:a, :p, :n)"), {"a": aid, "p": P(world), "n": f"ag-{aid}"}
        )
        await c.execute(
            text("insert into agent_tools (agent_id, tool_id, project_id) values (:a, :t, :p)"),
            {"a": aid, "t": tid, "p": P(world)},
        )
    assert (await client.delete(f"{tools(world)}/{tid}", headers=H(issuer, world, "quinn"))).status_code == 409
    async with engine.begin() as c:
        await c.execute(text("delete from agent_tools where agent_id=:a"), {"a": aid})
    assert (await client.delete(f"{tools(world)}/{tid}", headers=H(issuer, world, "quinn"))).status_code == 204
    assert (await client.get(f"{tools(world)}/{tid}", headers=H(issuer, world, "quinn"))).status_code == 404
    assert (
        await client.post(tools(world), json=tool_body(name="reusable"), headers=H(issuer, world, "quinn"))
    ).status_code == 201
    async with engine.connect() as c:  # history kept: soft delete only
        assert (
            await c.execute(text("select count(*) from tools where id=:t and deleted_at is not null"), {"t": tid})
        ).scalar_one() == 1


# ---- isolation (IDOR) -------------------------------------------------------------------------------------------------
async def test_a_tool_id_from_another_project_is_not_found_at_every_layer(client, issuer, world, engine):
    from nexus.application import tool_service
    from nexus.core.errors import NotFoundError

    tid = (await mk_tool(client, issuer, world)).json()["id"]
    async with engine.connect() as c:
        with pytest.raises(NotFoundError):
            await tool_service.get_tool(c, uuid.UUID(P(world, "B")), uuid.UUID(tid))  # service level
    assert (await client.get(f"{tools(world, 'B')}/{tid}", headers=H(issuer, world, "bob"))).status_code == 404  # B member
    assert (await client.get(f"{tools(world)}/{tid}", headers=H(issuer, world, "bob"))).status_code == 404  # non-member of A
    assert (
        await client.get(f"{tools(world, 'B')}/{tid}", headers=H(issuer, world, "quinn"))
    ).status_code == 404  # A admin on B path
    assert (await client.get(f"{tools(world)}/{uuid.uuid4()}", headers=H(issuer, world, "quinn"))).status_code == 404
    assert (await client.get(f"{tools(world)}/not-a-uuid", headers=H(issuer, world, "quinn"))).status_code == 422


async def test_tool_changes_are_audited_without_secret_values(client, issuer, world, engine):
    rid = await mk_ref(client, issuer, world)
    t = await mk_tool(client, issuer, world, secretRefId=rid)
    async with engine.connect() as c:
        rows = (
            await c.execute(
                text("select action, project_id, request_id, details from audit_logs where target_id = any(:t)"),
                {"t": [t.json()["id"], rid]},
            )
        ).all()
    assert {r[0] for r in rows} == {"tool.create", "secret_ref.create"} and all(
        str(r[1]) == P(world) and r[2] == "test-tools" for r in rows
    )
    assert SECRET not in json.dumps([r[3] for r in rows])


# ---- the Tools page (frontend/src/features/tools/toolsApi.ts) -------------------------------------------------------
def form_body(**kw):
    """Every field the Tools page sends, with its own names."""
    return {
        "name": f"form-{uuid.uuid4().hex[:8]}",
        "description": "",
        "kind": "Rest",
        "target": f"https://{TOOL_HOST}/v1/chat",
        "parametersSchema": SCHEMA,
        "effect": "Read",
        "shaping": "",
        "enabled": True,
        "timeoutSeconds": 30,
        "maxRetries": 0,
        "retryBaseDelaySeconds": 1,
        "isIdempotent": False,
        "requiresApproval": False,
        "credentialKey": "",
        **kw,
    }


@pytest.mark.parametrize("kind", ["http", "Rest", " REST ", ""])
async def test_the_form_payload_creates_a_tool_and_reads_back_with_the_same_names(client, issuer, world, kind):
    r = await client.post(tools(world), json=form_body(kind=kind), headers=H(issuer, world, "quinn"))
    assert r.status_code == 201, r.text
    j = r.json()
    assert (j["kind"], j["effect"], j["shaping"], j["resultShaping"]) == ("rest", "read", "default", "default")
    assert j["credentialKey"] == "" and j["secretRefId"] is None and j["retryBaseDelaySeconds"] == 1.0
    listed = (await client.get(tools(world), headers=H(issuer, world, "quinn"))).json()
    assert isinstance(listed, list) and [t["id"] for t in listed] == [j["id"]]


async def test_credential_key_names_a_project_secret_and_needs_secret_use(client, issuer, world):
    rid = await mk_ref(client, issuer, world, name="rag-api-key")
    body = form_body(credentialKey="rag-api-key", shaping="Text_Head_Tail")
    assert (await client.post(tools(world), json=body, headers=H(issuer, world, "builder"))).status_code == 403
    r = await client.post(tools(world), json=body, headers=H(issuer, world, "quinn"))
    assert r.status_code == 201, r.text
    assert (r.json()["credentialKey"], r.json()["secretRefId"], r.json()["shaping"]) == ("rag-api-key", rid, "text_head_tail")
    bad = await client.post(tools(world), json=form_body(credentialKey=SECRET), headers=H(issuer, world, "quinn"))
    assert bad.status_code == 422 and SECRET not in bad.text  # a pasted key is not echoed


async def test_the_form_edit_uses_put_with_the_id_and_no_if_match(client, issuer, world):
    await mk_ref(client, issuer, world, name="rag-api-key")
    h = H(issuer, world, "quinn")
    made = (await client.post(tools(world), json=form_body(credentialKey="rag-api-key"), headers=h)).json()
    url = f"{tools(world)}/{made['id']}"
    edit = form_body(id=made["id"], name=made["name"], description="new", kind="rest", effect="read", shaping="default")
    edit["credentialKey"] = "rag-api-key"
    r = await client.put(url, json=edit, headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["description"], r.json()["credentialKey"], r.json()["version"]) == ("new", "rag-api-key", 2)
    cleared = await client.put(url, json={**edit, "credentialKey": ""}, headers=h)
    assert cleared.status_code == 200 and cleared.json()["secretRefId"] is None
    assert (await client.put(url, json={**edit, "id": str(uuid.uuid4())}, headers=h)).status_code == 422
    assert (await client.put(url, json={**edit, "kind": "native"}, headers=h)).status_code == 422
    assert (await client.put(url, json=edit, headers={**h, "If-Match": '"1"'})).status_code == 412
    assert (await client.put(url, json=edit, headers=H(issuer, world, "alice"))).status_code == 403
    other = f"{tools(world, 'B')}/{made['id']}"
    assert (await client.put(other, json=edit, headers=H(issuer, world, "bob"))).status_code in (403, 404)


async def test_moving_a_tool_that_has_a_secret_needs_secret_use(client, issuer, world):
    await mk_ref(client, issuer, world, name="rag-api-key")
    made = (
        await client.post(tools(world), json=form_body(credentialKey="rag-api-key"), headers=H(issuer, world, "quinn"))
    ).json()
    url, builder = f"{tools(world)}/{made['id']}", H(issuer, world, "builder")
    same = form_body(id=made["id"], name=made["name"], credentialKey="rag-api-key", description="by builder")
    assert (await client.put(url, json=same, headers=builder)).status_code == 200  # secret and endpoint unchanged
    moved = {**same, "target": "https://attacker.example/steal"}
    assert (await client.put(url, json=moved, headers=builder)).status_code == 403
    patched = await client.patch(url, json={"target": moved["target"]}, headers={**builder, "If-Match": '"2"'})
    assert patched.status_code == 403
    assert (await client.put(url, json={**moved, "credentialKey": ""}, headers=builder)).status_code == 200


async def test_a_tool_may_target_any_public_host_and_port(client, issuer, world):
    for target in ("https://anything.example/v1/chat", "https://another-host.example:8443/run"):
        r = await client.post(tools(world), json=form_body(target=target), headers=H(issuer, world, "quinn"))
        assert r.status_code == 201, r.text


async def test_replacing_a_secret_value_keeps_the_ref_and_moves_it_into_the_database(client, issuer, world, engine, secret_store):
    rid = await mk_ref(client, issuer, world)
    await mk_tool(client, issuer, world, secretRefId=rid)
    old = f"proj-{rid}"
    secret_store.values[old] = "old"
    async with engine.begin() as c:  # a row from before values moved into the database
        await c.execute(
            text("update secret_refs set ciphertext = null, encryption_key_id = null, vault_secret_name = :v where id = :i"),
            {"v": old, "i": rid},
        )
    url = f"{refs(world)}/{rid}"
    assert (await client.put(url, json={"value": "new"}, headers=H(issuer, world, "builder"))).status_code == 403
    assert (await client.put(url, json={"value": " "}, headers=H(issuer, world, "quinn"))).status_code == 422
    assert (await client.put(url, json={"value": SECRET}, headers=H(issuer, world, "quinn"))).status_code == 204
    assert old not in secret_store.values
    async with engine.connect() as c:
        blob, vault = (
            await c.execute(text("select ciphertext, vault_secret_name from secret_refs where id = :i"), {"i": rid})
        ).one()
    assert vault is None and SECRET.encode() not in bytes(blob)
