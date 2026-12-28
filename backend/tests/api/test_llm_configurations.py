import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.application import llm_service
from nexus.infrastructure.secrets.crypto import cipher_from_settings
from tests.api.conftest import LLM_HOST, Upstream, make_egress, settings

KEY = "sk-test-SUPERSECRET-123456"
BASE = f"https://{LLM_HOST}/v1"
URL = "/api/v1/admin/llm-configurations"


def H(issuer, world, who="sysadm"):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who])}", "X-Request-Id": "test-llm"}


def body(**kw):
    return {"name": f"tst-llm-{uuid.uuid4().hex[:8]}", "provider": "openai_compatible", "baseUrl": BASE, "apiKey": KEY, **kw}


@pytest.fixture(autouse=True)
async def cleanup(engine, world):  # depends on `world` so it is torn down BEFORE the users are deleted
    yield
    async with engine.begin() as c:
        refs = [
            r[0]
            for r in (await c.execute(text("select secret_ref_id from llm_configurations where name like 'tst-llm-%'"))).all()
        ]
        await c.execute(
            text(
                "update agents set llm_configuration_id = null, model_id = null where llm_configuration_id in "
                "(select id from llm_configurations where name like 'tst-llm-%')"
            )
        )
        await c.execute(text("delete from agents where name like 'tst-agent-%'"))
        await c.execute(text("delete from projects where name like 'tst-llmproj-%'"))
        await c.execute(text("delete from llm_configurations where name like 'tst-llm-%'"))
        await c.execute(text("delete from secret_refs where id = any(:r)"), {"r": refs})


async def offered(client, issuer, world, cid):
    """The provider's models, discovered live the way the agent editor reads them."""
    path = f"/api/v1/projects/{world.ids['projects']['A']}/llm-options/{cid}/models"
    return await client.get(path, headers=H(issuer, world, "builder"))


async def mk(client, issuer, world, **kw):
    r = await client.post(URL, json=body(**kw), headers=H(issuer, world))
    assert r.status_code == 201, r.text
    return r


async def count_key_in_db(engine, config_id: str) -> int:
    """Scans every table that could hold the key. Audit rows are append-only, so they are scoped to THIS configuration
    (an earlier mutation run deliberately wrote the fake test key into one old audit row; it cannot be deleted)."""
    n = 0
    async with engine.connect() as c:
        for t in ("llm_configurations", "secret_refs"):
            n += (await c.execute(text(f"select count(*) from {t} x where x::text like :k"), {"k": f"%{KEY}%"})).scalar_one()  # noqa: S608
        n += (
            await c.execute(
                text("select count(*) from audit_logs where target_id = :t and details::text like :k"),
                {"t": config_id, "k": f"%{KEY}%"},
            )
        ).scalar_one()
    return n


async def stored(engine, config_id: str):
    """(ciphertext, key id, hint, vault name) of a configuration's credential row."""
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select s.ciphertext, s.encryption_key_id, s.key_hint, s.vault_secret_name from llm_configurations l "
                    "join secret_refs s on s.id = l.secret_ref_id where l.id = :i"
                ),
                {"i": config_id},
            )
        ).one()


async def decrypted(engine, config_id: str) -> str:
    async with engine.connect() as c:
        return await llm_service.load_api_key(c, cipher_from_settings(settings()), uuid.UUID(config_id))


# ---- the API key never leaks ---------------------------------------------------------------------------------------
async def test_create_stores_key_encrypted_in_the_database_and_never_returns_it(client, issuer, world, engine, secret_store):
    r = await mk(client, issuer, world)
    j = r.json()
    assert KEY not in r.text and j["secretConfigured"] is True and "apiKey" not in j and r.headers["etag"] == '"1"'
    assert j["apiKeyHint"] == KEY[-4:] and j["apiKeyUpdatedAt"]  # masked: 4 characters, never the key
    blob, kid, hint, vault = await stored(engine, j["id"])
    assert blob is not None and kid == "test-k1" and hint == KEY[-4:] and vault is None
    assert KEY.encode() not in bytes(blob) and KEY[:-4].encode() not in bytes(blob)  # ciphertext, not plaintext
    assert await decrypted(engine, j["id"]) == KEY  # ...that the configured key decrypts
    assert secret_store.values == {}  # nothing went to the external secret store or a file
    assert await count_key_in_db(engine, j["id"]) == 0  # not in configs, refs (as text), or audit details
    got = await client.get(f"{URL}/{j['id']}", headers=H(issuer, world))
    lst = await client.get(URL, headers=H(issuer, world))
    assert KEY not in got.text and KEY not in lst.text


async def test_key_never_appears_in_logs_or_error_responses(client, issuer, world, capsys, upstream):
    r = await mk(client, issuer, world)
    cid = r.json()["id"]
    await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    await offered(client, issuer, world, cid)
    bad = await client.post(URL, json=body(provider="nope"), headers=H(issuer, world))
    bad2 = await client.post(URL, json={**body(), "unexpectedField": 1}, headers=H(issuer, world))
    bad3 = await client.post(URL, json=body(baseUrl=123), headers=H(issuer, world))  # type error: echoes input if careless
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    for resp in (bad, bad2, bad3):
        assert resp.status_code == 422 and KEY not in resp.text


# ---- validation and egress -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "override,code",
    [
        ({"baseUrl": f"http://{LLM_HOST}/v1"}, "egress.denied"),
        ({"baseUrl": "https://169.254.169.254/latest"}, "egress.denied"),
        ({"baseUrl": "https://evil.example/v1"}, "egress.denied"),
        ({"baseUrl": f"https://user:pw@{LLM_HOST}/v1"}, "egress.denied"),
        ({"provider": "ollama", "baseUrl": f"https://{LLM_HOST}/api"}, "validation.failed"),  # Ollama: origin only
        ({"provider": "foundry"}, "validation.failed"),
        ({"provider": "azure_openai"}, "validation.failed"),  # modelsPath is required for Azure
        ({"modelsPath": "https://evil.example/models"}, "validation.failed"),
        ({"modelsPath": "/../etc/passwd"}, "validation.failed"),
        ({"additionalHeaders": {"Authorization": "Bearer x"}}, "validation.failed"),
        ({"additionalHeaders": {"X-Api-Key": "x"}}, "validation.failed"),
        ({"additionalHeaders": {"bad header": "x"}}, "validation.failed"),
        ({"apiKey": "   "}, "validation.failed"),
    ],
)
async def test_invalid_configurations_are_rejected_and_leave_nothing_behind(
    client, issuer, world, secret_store, engine, override, code
):
    before = dict(secret_store.values)
    r = await client.post(URL, json=body(**override), headers=H(issuer, world))
    assert r.status_code == 422 and r.json()["code"] == code, r.text
    assert secret_store.values == before
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from llm_configurations where name like 'tst-llm-%'"))).scalar_one() == 0


async def test_allowlisted_host_that_resolves_to_a_private_address_is_rejected(engine, issuer, world, secret_store):
    async def private(host, port):
        return ["10.0.0.5"]

    app = create_app(
        settings(),
        engine=engine,
        key_provider=issuer,
        secret_store=secret_store,
        egress=make_egress(Upstream(), resolver=private),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post(URL, json=body(), headers=H(issuer, world))
    assert r.status_code == 422 and r.json()["code"] == "egress.denied" and "10.0.0.5" not in r.text
    assert secret_store.values == {}


async def test_azure_requires_and_uses_supplied_models_path_and_header(client, issuer, world, upstream):
    r = await mk(client, issuer, world, provider="azure_openai", modelsPath="/openai/models?api-version=TEST")
    await client.post(f"{URL}/{r.json()['id']}/test", headers=H(issuer, world))
    req = upstream.requests[-1]
    assert req.headers["api-key"] == KEY and "authorization" not in req.headers and req.url.query == b"api-version=TEST"


async def test_duplicate_name_is_409_and_does_not_leak_a_secret(client, issuer, world, engine):
    first = body()
    cid = (await client.post(URL, json=first, headers=H(issuer, world))).json()["id"]
    async with engine.connect() as c:
        n = (await c.execute(text("select count(*) from secret_refs"))).scalar_one()
    r = await client.post(URL, json={**first, "apiKey": "another-key-0123456789"}, headers=H(issuer, world))
    assert r.status_code == 409 and "another-key" not in r.text
    async with engine.connect() as c:  # the rolled-back create left no orphan credential row
        assert (await c.execute(text("select count(*) from secret_refs"))).scalar_one() == n
    assert await decrypted(engine, cid) == KEY


# ---- authorization -------------------------------------------------------------------------------------------------
async def test_only_system_llm_permissions_may_use_the_api(client, issuer, world):
    cid = (await mk(client, issuer, world)).json()["id"]
    for who in ("alice", "quinn", "carol", "useradm"):  # members, project admin, outsider, user admin
        h = H(issuer, world, who)
        assert (await client.get(URL, headers=h)).status_code == 403
        assert (await client.post(URL, json=body(), headers=h)).status_code == 403
        assert (await client.post(f"{URL}/{cid}/test", headers=h)).status_code == 403
        assert (await client.delete(f"{URL}/{cid}", headers=h)).status_code == 403


# ---- listing, update, rotation, delete -----------------------------------------------------------------------------
async def test_list_is_cursor_paginated(client, issuer, world):
    ids = [(await mk(client, issuer, world)).json()["id"] for _ in range(3)]
    p1 = (await client.get(f"{URL}?limit=2", headers=H(issuer, world))).json()
    assert p1["page"]["limit"] == 2 and len(p1["items"]) == 2 and p1["page"]["nextCursor"]
    seen = [i["id"] for i in p1["items"]]
    cur = p1["page"]["nextCursor"]
    while cur:
        nxt = (await client.get(f"{URL}?limit=2&cursor={cur}", headers=H(issuer, world))).json()
        seen += [i["id"] for i in nxt["items"]]
        cur = nxt["page"]["nextCursor"]
    assert set(ids) <= set(seen) and len(seen) == len(set(seen))
    assert (await client.get(f"{URL}?cursor=garbage", headers=H(issuer, world))).status_code == 422


async def test_patch_needs_if_match_detects_stale_and_revalidates_egress(client, issuer, world):
    r = await mk(client, issuer, world)
    cid, etag = r.json()["id"], r.headers["etag"]
    assert (await client.patch(f"{URL}/{cid}", json={"name": "x"}, headers=H(issuer, world))).status_code == 412
    ok = await client.patch(
        f"{URL}/{cid}", json={"additionalHeaders": {"X-Org": "abc"}}, headers={**H(issuer, world), "If-Match": etag}
    )
    assert ok.status_code == 200 and ok.headers["etag"] == '"2"' and ok.json()["revision"] == 2
    stale = await client.patch(f"{URL}/{cid}", json={"name": "y"}, headers={**H(issuer, world), "If-Match": etag})
    assert stale.status_code == 412
    ssrf = await client.patch(
        f"{URL}/{cid}", json={"baseUrl": "https://169.254.169.254/"}, headers={**H(issuer, world), "If-Match": '"2"'}
    )
    assert ssrf.status_code == 422 and ssrf.json()["code"] == "egress.denied"
    unset = await client.patch(f"{URL}/{cid}", json={"provider": "anthropic"}, headers={**H(issuer, world), "If-Match": '"2"'})
    assert unset.status_code == 422  # provider is immutable (extra field forbidden)


async def test_key_rotation_replaces_the_stored_secret_without_exposing_it(client, issuer, world, secret_store, engine):
    r = await mk(client, issuer, world)
    cid = r.json()["id"]
    old_blob = (await stored(engine, cid))[0]
    new = "sk-test-ROTATED-999999"
    ok = await client.patch(f"{URL}/{cid}", json={"apiKey": new}, headers={**H(issuer, world), "If-Match": r.headers["etag"]})
    assert ok.status_code == 200 and new not in ok.text and KEY not in ok.text and ok.json()["apiKeyHint"] == new[-4:]
    blob, _, hint, _ = await stored(engine, cid)
    assert bytes(blob) != bytes(old_blob) and hint == new[-4:] and await decrypted(engine, cid) == new
    assert secret_store.values == {}
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from audit_logs x where x::text like :k"), {"k": f"%{new}%"})
        ).scalar_one() == 0
        det = (
            await c.execute(
                text("select details from audit_logs where target_id=:t and action='llm_configuration.update'"), {"t": cid}
            )
        ).scalar_one()
    assert det["keyRotated"] is True


async def test_delete_removes_secret_and_reference_but_is_blocked_while_in_use(client, issuer, world, secret_store, engine):
    cid = (await mk(client, issuer, world)).json()["id"]
    pid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(text("insert into projects (id, name) values (:p, :n)"), {"p": pid, "n": f"tst-llmproj-{pid}"})
        await c.execute(
            text("insert into agents (id, project_id, name, llm_configuration_id, model_id) values (:a, :p, :n, :c, 'm1')"),
            {"a": aid, "p": pid, "n": f"tst-agent-{aid}", "c": cid},
        )
    r = await client.delete(f"{URL}/{cid}", headers=H(issuer, world))
    assert r.status_code == 409 and await decrypted(engine, cid) == KEY  # still there
    assert (await client.get(f"{URL}/{cid}", headers=H(issuer, world))).json()["usedByAgents"] == 1
    async with engine.connect() as c:
        ref = (await c.execute(text("select secret_ref_id from llm_configurations where id = :c"), {"c": cid})).scalar_one()
    async with engine.begin() as c:
        await c.execute(text("delete from agents where id = :a"), {"a": aid})
    assert (await client.delete(f"{URL}/{cid}", headers=H(issuer, world))).status_code == 204
    assert (await client.get(f"{URL}/{cid}", headers=H(issuer, world))).status_code == 404
    async with engine.connect() as c:  # the encrypted key went with the configuration
        assert (await c.execute(text("select count(*) from secret_refs where id=:r"), {"r": ref})).scalar_one() == 0


# ---- connection test and model discovery ----------------------------------------------------------------------------
async def test_connection_test_sends_the_key_but_returns_no_upstream_data(client, issuer, world, upstream):
    upstream.responder = lambda req: httpx.Response(200, json={"leak": "UPSTREAM-BODY-SECRET"}, headers={"x-leak": "HDR"})
    cid = (await mk(client, issuer, world)).json()["id"]
    r = await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    # 0008 added `reason` and `modelCount` (both empty here); nothing else, and never upstream data
    assert r.status_code == 200 and set(r.json()) == {"ok", "latencyMs", "statusClass", "reason", "modelCount"}
    assert r.json()["reason"] is None and r.json()["modelCount"] is None
    assert r.json()["ok"] is True and r.json()["statusClass"] == "2xx"
    assert "UPSTREAM-BODY-SECRET" not in r.text and "HDR" not in r.text and KEY not in r.text
    req = upstream.requests[-1]
    assert req.headers["authorization"] == f"Bearer {KEY}" and req.url.path == "/v1/models" and req.headers["host"] == LLM_HOST


async def test_anthropic_profile_uses_its_own_header_path_and_version(client, issuer, world, upstream):
    cid = (await mk(client, issuer, world, provider="anthropic", baseUrl=f"https://{LLM_HOST}")).json()["id"]
    await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    req = upstream.requests[-1]
    assert req.headers["x-api-key"] == KEY and req.headers["anthropic-version"] and req.url.path == "/v1/models"
    assert "authorization" not in req.headers


@pytest.mark.parametrize("status,ok,klass", [(401, False, "4xx"), (500, False, "5xx"), (302, False, "3xx")])
async def test_connection_test_reports_status_class_and_never_follows_redirects(
    client, issuer, world, upstream, status, ok, klass
):
    upstream.responder = lambda req: httpx.Response(
        status, headers={"location": "http://169.254.169.254/"}, content=b"SECRET-ERR"
    )
    cid = (await mk(client, issuer, world)).json()["id"]
    r = await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert (r.json()["ok"], r.json()["statusClass"]) == (ok, klass) and "SECRET-ERR" not in r.text
    assert len(upstream.requests) == 1  # redirect not chased


async def test_connection_test_timeout_is_reported_as_a_failure_without_detail(client, issuer, world, upstream):
    async def slow(req):
        await asyncio.sleep(10)

    upstream.responder = slow
    cid = (await mk(client, issuer, world)).json()["id"]
    r = await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["statusClass"] in ("timeout", "connection_failed")


async def test_models_are_discovered_live_and_no_capacity_is_invented(client, issuer, world, upstream):
    cid = (await mk(client, issuer, world)).json()["id"]
    r = await offered(client, issuer, world, cid)
    assert r.status_code == 200, r.text
    assert r.json() == [
        {"modelId": "m1", "displayName": None, "contextTokens": None},
        {"modelId": "m2", "displayName": "M Two", "contextTokens": None},
    ]
    upstream.responder = lambda req: httpx.Response(200, json={"data": [{"id": "m3", "context_length": 64000}]})
    assert (await offered(client, issuer, world, cid)).json()[0]["contextTokens"] == 64000  # nothing is stored or cached


async def test_the_model_context_endpoint_reports_capacity_and_the_output_default(client, issuer, world, upstream):
    upstream.responder = lambda req: httpx.Response(200, json={"data": [{"id": "big", "context_length": 131072}]})
    cid = (await mk(client, issuer, world)).json()["id"]
    base = f"/api/v1/projects/{world.ids['projects']['A']}/llm-options"
    h = H(issuer, world, "builder")
    r = await client.get(f"{base}/{cid}/model-context", params={"modelId": "big"}, headers=h)
    assert r.status_code == 200 and r.json() == {"contextTokens": 131072, "maxOutputTokens": 16000}
    assert (await client.get(f"{base}/{cid}/model-context", params={"modelId": "nope"}, headers=h)).status_code == 422
    d = (await client.get(f"{base}/agent-defaults", headers=h)).json()
    assert d == {
        "maxOutputTokens": 16000,
        "maxTokens": 600000,
        "maxCost": "5",
        "maxTurns": 20,
        "maxToolCalls": 20,
        "temperature": "0.2",
        "topP": None,
    }


@pytest.mark.parametrize(
    "responder,code",
    [
        (lambda req: httpx.Response(500, content=b"INTERNAL-TRACE"), "provider.rejected"),
        (lambda req: httpx.Response(200, content=b"<html>not json</html>"), "provider.bad_response"),
        (lambda req: httpx.Response(200, json={"data": "nope"}), "provider.bad_response"),
        (lambda req: httpx.Response(200, json={"data": [{"id": f"m{i}"} for i in range(1001)]}), "provider.bad_response"),
    ],
)
async def test_discovery_failures_are_502_without_upstream_detail(client, issuer, world, upstream, responder, code):
    upstream.responder = responder
    cid = (await mk(client, issuer, world)).json()["id"]
    r = await offered(client, issuer, world, cid)
    assert r.status_code == 502 and r.json()["code"] == code and "INTERNAL-TRACE" not in r.text and "html" not in r.text


async def test_the_model_catalogue_and_its_endpoints_are_gone(client, issuer, world, engine):
    cid = (await mk(client, issuer, world)).json()["id"]
    h = H(issuer, world)
    assert (await client.post(f"{URL}/{cid}/models/refresh", headers=h)).status_code == 404
    assert (await client.patch(f"{URL}/{cid}/models/m1", json={"enabled": False}, headers=h)).status_code == 404
    async with engine.connect() as c:
        assert (await c.execute(text("select to_regclass('llm_models')"))).scalar_one() is None
