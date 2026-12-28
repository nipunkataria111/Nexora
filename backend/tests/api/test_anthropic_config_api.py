"""Anthropic-specific LLM configuration through the real admin API (fake provider at the network edge)."""

import uuid

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.application import llm_service
from nexus.core.errors import DomainError
from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher, cipher_from_settings
from tests.api.conftest import LLM_HOST, Upstream, make_egress, settings
from tests.api.test_llm_configurations import KEY, URL, H, body, cleanup, decrypted, mk, offered, stored  # noqa: F401  (cleanup: autouse)

ORIGIN = f"https://{LLM_HOST}"


def anth(**kw):
    return body(**{"provider": "anthropic", "baseUrl": ORIGIN, **kw})


# ------------------------------------------------------------------------------------------------------ base URL validation
@pytest.mark.parametrize("bad", [f"{ORIGIN}/v1", f"{ORIGIN}/v1/", f"{ORIGIN}/v1?x=1", f"{ORIGIN}/api/v1"])
async def test_a_base_url_ending_in_v1_is_refused_with_the_fix_spelled_out(client, issuer, world, engine, bad):
    r = await client.post(URL, json=anth(baseUrl=bad), headers=H(issuer, world))
    assert r.status_code == 422 and "origin only" in r.text and "without /v1" in r.text
    async with engine.connect() as c:  # nothing was stored, no secret was written
        assert (
            await c.execute(text("select count(*) from llm_configurations where base_url = :u"), {"u": bad})
        ).scalar_one() == 0


@pytest.mark.parametrize("ok", [ORIGIN, f"{ORIGIN}/", f"{ORIGIN}/gateway/anthropic"])
async def test_an_origin_or_a_gateway_prefix_is_accepted(client, issuer, world, ok):
    assert (await client.post(URL, json=anth(baseUrl=ok), headers=H(issuer, world))).status_code == 201


async def test_the_v1_rule_applies_to_anthropic_only_and_to_updates_too(client, issuer, world):
    assert (
        await client.post(URL, json=body(baseUrl=f"https://{LLM_HOST}/v1"), headers=H(issuer, world))
    ).status_code == 201  # OpenAI-style: /v1 is right
    cid = (await client.post(URL, json=anth(), headers=H(issuer, world))).json()["id"]
    got = await client.get(f"{URL}/{cid}", headers=H(issuer, world))
    r = await client.patch(
        f"{URL}/{cid}", json={"baseUrl": f"{ORIGIN}/v1"}, headers={**H(issuer, world), "If-Match": got.headers["etag"]}
    )
    assert r.status_code == 422 and "without /v1" in r.text


async def test_non_https_and_non_allow_listed_hosts_are_still_refused_for_anthropic(client, issuer, world):
    for bad in ("http://llm.vendor.example", "https://evil.example", f"https://user:pw@{LLM_HOST}"):
        assert (await client.post(URL, json=anth(baseUrl=bad), headers=H(issuer, world))).status_code in (422, 403)


# ------------------------------------------------------------------------------------------------ the credential and headers
async def test_the_key_is_write_only_and_discovery_uses_the_anthropic_headers(
    client, issuer, world, upstream, secret_store, engine
):
    r = await client.post(URL, json=anth(), headers=H(issuer, world))
    assert r.status_code == 201 and KEY not in r.text and "apiKey" not in r.json()
    cid = r.json()["id"]
    assert await decrypted(engine, cid) == KEY and secret_store.values == {}  # encrypted in the DB, not in a vault or file
    upstream.responder = lambda req: httpx.Response(
        200, json={"data": [{"id": "claude-a", "display_name": "A", "type": "model"}], "has_more": False}
    )
    assert len((await offered(client, issuer, world, cid)).json()) == 1
    req = upstream.requests[-1]
    assert req.url.path == "/v1/models" and req.url.query == b"limit=1000"  # one big page, not the provider's default of 20
    assert (
        req.headers["x-api-key"] == KEY
        and req.headers["anthropic-version"] == "2023-06-01"
        and "authorization" not in req.headers
    )


async def test_connection_test_uses_the_same_headers_and_page_size(client, issuer, world, upstream):
    cid = (await client.post(URL, json=anth(), headers=H(issuer, world))).json()["id"]
    upstream.responder = lambda req: httpx.Response(200, json={"data": [], "has_more": False})
    r = await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert r.status_code == 200 and r.json()["ok"] is True and KEY not in r.text
    assert upstream.requests[-1].headers["x-api-key"] == KEY and upstream.requests[-1].url.query == b"limit=1000"


# ---------------------------------------------------------------------------------------------------------- pagination
async def test_an_incomplete_model_listing_fails_loudly_instead_of_keeping_a_silent_subset(client, issuer, world, upstream):
    cid = (await client.post(URL, json=anth(), headers=H(issuer, world))).json()["id"]
    upstream.responder = lambda req: httpx.Response(
        200, json={"data": [{"id": "only-the-first-page"}], "has_more": True, "last_id": "x"}
    )
    r = await offered(client, issuer, world, cid)
    assert r.status_code == 502 and r.json()["code"] == "provider.incomplete_listing"


@pytest.mark.parametrize("flag", [False, None])
async def test_a_complete_listing_is_accepted(client, issuer, world, upstream, flag):
    cid = (await client.post(URL, json=anth(), headers=H(issuer, world))).json()["id"]
    doc = {"data": [{"id": "m"}]} | ({} if flag is None else {"has_more": flag})
    upstream.responder = lambda req: httpx.Response(200, json=doc)
    assert len((await offered(client, issuer, world, cid)).json()) == 1


async def test_the_openai_style_listing_has_no_page_query(client, issuer, world, upstream):
    cid = (await mk(client, issuer, world)).json()["id"]
    await offered(client, issuer, world, cid)
    assert upstream.requests[-1].url.query == b""  # unchanged for the other providers


# ------------------------------------------------------------ Anthropic credential: encrypted DB storage through the API only
ANTH_KEY = "sk-ant-api03-TEST-ONLY-NOT-A-REAL-KEY-0123456789abcdef"


async def test_anthropic_key_saved_through_the_api_is_encrypted_masked_and_decrypts_for_the_provider(
    client, issuer, world, upstream, engine
):
    r = await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))
    assert r.status_code == 201
    cid, j = r.json()["id"], r.json()
    assert ANTH_KEY not in r.text and j["secretConfigured"] is True and j["apiKeyHint"] == ANTH_KEY[-4:]
    for resp in (await client.get(f"{URL}/{cid}", headers=H(issuer, world)), await client.get(URL, headers=H(issuer, world))):
        assert ANTH_KEY not in resp.text and ANTH_KEY[:20] not in resp.text
    blob, kid, hint, vault = await stored(engine, cid)
    assert b"sk-ant" not in bytes(blob) and kid == "test-k1" and vault is None and hint == ANTH_KEY[-4:]
    upstream.responder = lambda req: httpx.Response(200, json={"data": [], "has_more": False})
    assert (await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))).json()["ok"] is True
    assert upstream.requests[-1].headers["x-api-key"] == ANTH_KEY  # decrypted only to call the provider


async def test_updating_the_anthropic_key_replaces_it_and_the_old_one_is_unrecoverable(client, issuer, world, upstream, engine):
    r = await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))
    cid = r.json()["id"]
    new = "sk-ant-api03-TEST-ONLY-REPLACEMENT-KEY-zyxwvutsrq9876"
    ok = await client.patch(f"{URL}/{cid}", json={"apiKey": new}, headers={**H(issuer, world), "If-Match": r.headers["etag"]})
    assert ok.status_code == 200 and new not in ok.text and ANTH_KEY not in ok.text and ok.json()["apiKeyHint"] == new[-4:]
    assert await decrypted(engine, cid) == new
    async with engine.connect() as c:  # the previous key is nowhere: not in any secret_refs ciphertext, not in audit
        blobs = [bytes(b[0]) for b in (await c.execute(text("select ciphertext from secret_refs where ciphertext is not null")))]
        cipher = cipher_from_settings(settings())
        assert all(ANTH_KEY.encode() not in b for b in blobs)
        audit = await c.execute(text("select count(*) from audit_logs x where x::text like :k"), {"k": f"%{ANTH_KEY[:30]}%"})
        assert audit.scalar_one() == 0
    assert cipher.active_key_id == "test-k1"
    upstream.responder = lambda req: httpx.Response(200, json={"data": [], "has_more": False})
    await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert upstream.requests[-1].headers["x-api-key"] == new


async def test_a_ciphertext_copied_to_another_row_does_not_decrypt(client, issuer, world, engine):
    a = (await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))).json()["id"]
    b = (await client.post(URL, json=anth(), headers=H(issuer, world))).json()["id"]
    async with engine.begin() as c:  # an attacker with DB write access swaps A's ciphertext into B's row
        await c.execute(
            text("""update secret_refs set ciphertext = (select s.ciphertext from secret_refs s join llm_configurations l
                    on l.secret_ref_id = s.id where l.id = :a) where id = (select secret_ref_id from llm_configurations where id = :b)"""),
            {"a": a, "b": b},
        )
    with pytest.raises(DomainError) as e:
        await decrypted(engine, b)
    assert e.value.code == "credential.unreadable" and ANTH_KEY not in str(e.value)


async def test_a_wrong_encryption_key_cannot_read_stored_credentials(client, issuer, world, engine):
    cid = (await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))).json()["id"]
    wrong = AesGcmCredentialCipher.from_text("test-k1:" + "B" * 43)  # same key id, different key material
    async with engine.connect() as c:
        with pytest.raises(DomainError) as e:
            await llm_service.load_api_key(c, wrong, uuid.UUID(cid))
    assert e.value.code == "credential.unreadable"


async def test_without_an_encryption_key_nothing_is_stored_and_the_answer_is_a_clear_503(engine, issuer, world, secret_store):
    app = create_app(
        settings().model_copy(update={"credential_encryption_keys": SecretStr("")}),
        engine=engine,
        key_provider=issuer,
        secret_store=secret_store,
        egress=make_egress(Upstream()),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))
    assert r.status_code == 503 and r.json()["code"] == "credential.encryption_unavailable" and ANTH_KEY not in r.text
    async with engine.connect() as c:  # no plaintext fallback, no half-created configuration
        assert (await c.execute(text("select count(*) from llm_configurations where name like 'tst-llm-%'"))).scalar_one() == 0
    assert secret_store.values == {}


async def test_a_configuration_without_a_stored_key_fails_closed_with_a_clear_code(client, issuer, world, engine, upstream):
    cid = (await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))).json()["id"]
    async with engine.begin() as c:
        await c.execute(
            text(
                "update secret_refs set ciphertext = null, encryption_key_id = null, key_hint = null, vault_secret_name = 'gone' "
                "where id = (select secret_ref_id from llm_configurations where id = :c)"
            ),
            {"c": cid},
        )
    n = len(upstream.requests)
    r = await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert r.status_code == 409 and r.json()["code"] == "llm.credential_missing" and len(upstream.requests) == n
    assert (await client.get(f"{URL}/{cid}", headers=H(issuer, world))).json()["secretConfigured"] is False


async def test_an_anthropic_key_in_the_environment_is_never_used(client, issuer, world, upstream, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-FROM-ENVIRONMENT-MUST-NOT-BE-USED")
    cid = (await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))).json()["id"]
    upstream.responder = lambda req: httpx.Response(200, json={"data": [], "has_more": False})
    await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    assert upstream.requests[-1].headers["x-api-key"] == ANTH_KEY


def test_no_application_code_reads_an_anthropic_key_from_the_environment():
    import pathlib

    import nexus

    root = pathlib.Path(nexus.__file__).parent
    offenders = [p.name for p in root.rglob("*.py") if "ANTHROPIC_API_KEY" in p.read_text(encoding="utf-8")]
    assert offenders == []
    from nexus.core.config import Settings
    from nexus.maf.anthropic_probe import ProbeSettings

    assert "anthropic_api_key" not in Settings.model_fields
    assert not hasattr(ProbeSettings, "model_config") or "env_file" not in ProbeSettings.model_config  # not env-backed


async def test_api_keys_never_reach_logs_or_validation_errors(client, issuer, world, capsys):
    r1 = await client.post(URL, json=anth(apiKey=ANTH_KEY, baseUrl=123), headers=H(issuer, world))  # type error
    r2 = await client.post(URL, json=anth(apiKey=ANTH_KEY, provider="nope"), headers=H(issuer, world))
    r3 = await client.post(URL, json={**anth(apiKey=ANTH_KEY), "extra": 1}, headers=H(issuer, world))
    cid = (await client.post(URL, json=anth(apiKey=ANTH_KEY), headers=H(issuer, world))).json()["id"]
    await client.post(f"{URL}/{cid}/test", headers=H(issuer, world))
    out = capsys.readouterr()
    for resp in (r1, r2, r3):
        assert resp.status_code == 422 and ANTH_KEY not in resp.text
    assert ANTH_KEY not in out.out + out.err and ANTH_KEY[:20] not in out.out + out.err
