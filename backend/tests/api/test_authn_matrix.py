"""Authentication: token matrix over protected routes (acceptance criterion 1)."""

import time

import jwt
import pytest

from tests.api.conftest import AUD, ISS

PROTECTED = ["/api/v1/me", "/api/v1/permissions"]


def hdr(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.parametrize("path", PROTECTED)
async def test_missing_token_401(client, path):
    r = await client.get(path)
    assert r.status_code == 401 and r.json()["code"] == "auth.required"
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.headers["www-authenticate"].startswith("Bearer")


async def test_valid_token_passes_authn_for_me(client, issuer, world):
    r = await client.get("/api/v1/me", headers=hdr(issuer.token(world.subs["alice"])))
    assert r.status_code == 200 and r.json()["status"] == "approved"


@pytest.mark.parametrize(
    "name,over",
    [
        ("expired", {"exp": int(time.time()) - 3600}),
        ("not_yet_valid", {"nbf": int(time.time()) + 3600}),
        ("wrong_issuer", {"iss": "https://evil.test/x/v2.0"}),
        ("wrong_audience", {"aud": "api://someone-else"}),
        ("wrong_tenant", {"tid": "tenant-evil"}),
        ("missing_tenant", {"tid": None}),
        ("missing_scope", {"scp": "other"}),
        ("missing_exp", {"exp": None}),
        ("missing_subject", {"oid": None, "sub": None}),
        ("sub_without_oid", {"oid": None, "sub": "pairwise-sub"}),
        ("id_token_shape_no_scp", {"scp": None, "nonce": "n"}),
        ("missing_nbf", {"nbf": None}),
        ("missing_iat", {"iat": None}),
        ("personal_account_tenant", {"tid": "9188040d-6c67-4c5b-b112-36a304b66dad"}),
    ],
)
@pytest.mark.parametrize("path", PROTECTED)
async def test_bad_claims_rejected(client, issuer, world, path, name, over):
    over = {**over}
    tok = issuer.token(world.subs["alice"], **over)
    r = await client.get(path, headers=hdr(tok))
    assert r.status_code == 401, name
    assert r.json()["code"].startswith("auth.")


@pytest.mark.parametrize("path", PROTECTED)
async def test_tampered_and_foreign_signature_rejected(client, issuer, world, path):
    good = issuer.token(world.subs["alice"])
    head, body, sig = good.split(".")
    assert (await client.get(path, headers=hdr(f"{head}.{body}.{sig[:-4]}AAAA"))).status_code == 401
    assert (await client.get(path, headers=hdr(issuer.token(world.subs["alice"], key=issuer.other)))).status_code == 401


async def test_alg_none_and_hs256_key_confusion_rejected(client, issuer, world):
    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "tid": "tenant-1", "oid": world.subs["alice"], "scp": "access_as_user", "exp": now + 600}
    none_tok = jwt.encode(claims, key="", algorithm="none")
    assert (await client.get("/api/v1/me", headers=hdr(none_tok))).status_code == 401
    # HS256 signed with the PUBLIC key bytes (classic confusion attack)
    from cryptography.hazmat.primitives import serialization

    pub = issuer.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    import base64
    import hashlib
    import hmac
    import json

    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    h, p = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()), b64(json.dumps(claims).encode())
    sig = b64(hmac.new(pub, f"{h}.{p}".encode(), hashlib.sha256).digest())
    assert (await client.get("/api/v1/me", headers=hdr(f"{h}.{p}.{sig}"))).status_code == 401


@pytest.mark.parametrize("value", ["", "Bearer", "Basic abc", "Bearer not.a.jwt", "bearer  "])
async def test_malformed_authorization_header(client, value):
    r = await client.get("/api/v1/me", headers={"Authorization": value})
    assert r.status_code == 401


async def test_error_bodies_never_leak_internals(client, issuer, world):
    r = await client.get("/api/v1/me", headers=hdr(issuer.token(world.subs["alice"], aud="api://x")))
    body = r.text
    assert "Traceback" not in body and "jwt" not in body.lower() and r.json()["traceId"]
