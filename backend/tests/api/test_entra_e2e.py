"""Entra token forms through the real app: v1 and v2 tokens are ONE person; Graph / wrong-tenant tokens never reach a user row."""

import time
import uuid

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.core.config import Settings, get_settings
from nexus.infrastructure.auth.entra import entra_issuers

TID = "33333333-3333-3333-3333-333333333333"
AUD = "api://00000000-0000-0000-0000-0000000000bb"
V2, V1 = entra_issuers(TID)


class Keys:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def signing_key(self, token):
        return self.key.public_key()

    def token(self, oid, **over):
        now = int(time.time())
        c = {
            "iss": V2,
            "aud": AUD,
            "tid": TID,
            "oid": oid,
            "scp": "access_as_user",
            "name": "Entra Person",
            "iat": now,
            "nbf": now - 5,
            "exp": now + 600,
        } | over
        return jwt.encode({k: v for k, v in c.items() if v is not None}, self.key, algorithm="RS256")


@pytest.fixture
async def app_client(engine):
    s = get_settings()
    st = Settings(
        _env_file=None, environment="local", database_host=s.database_host, database_port=s.database_port,
        database_name=s.database_name, database_user=s.database_user, database_password=s.database_password,
        auth_mode="entra", entra_tenant_allowlist=TID, entra_audience=AUD, entra_required_scope="access_as_user",
    )  # fmt: skip
    keys = Keys()
    app = create_app(st, engine=engine, key_provider=keys)
    oid = str(uuid.uuid4())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c, keys, oid
    async with engine.begin() as conn:
        ids = [
            r[0] for r in (await conn.execute(text("select user_id from user_identities where subject = :s"), {"s": oid})).all()
        ]
        await conn.execute(text("delete from user_identities where subject = :s"), {"s": oid})
        await conn.execute(text("delete from users where id = any(:u)"), {"u": ids})


def h(t):
    return {"Authorization": f"Bearer {t}"}


async def test_v1_and_v2_tokens_of_one_person_are_one_user(app_client, engine):
    c, k, oid = app_client
    a = await c.get("/api/v1/me", headers=h(k.token(oid, iss=V2)))
    b = await c.get("/api/v1/me", headers=h(k.token(oid, iss=V1)))
    assert a.status_code == b.status_code == 200 and a.json()["userId"] == b.json()["userId"]
    async with engine.connect() as conn:
        rows = (await conn.execute(text("select issuer from user_identities where subject = :s"), {"s": oid})).all()
    assert [r[0] for r in rows] == [V2]  # a single identity, stored under the canonical issuer
    assert a.json()["status"] == "pending"  # JIT never grants anything


@pytest.mark.parametrize(
    "over", [{"aud": "00000003-0000-0000-c000-000000000000"}, {"tid": "44444444-4444-4444-4444-444444444444"}, {"scp": "other"}]
)
async def test_rejected_tokens_create_no_user(app_client, engine, over):
    c, k, oid = app_client
    assert (await c.get("/api/v1/me", headers=h(k.token(oid, **over)))).status_code == 401
    async with engine.connect() as conn:
        assert (await conn.execute(text("select count(*) from user_identities where subject = :s"), {"s": oid})).scalar_one() == 0


async def test_role_only_token_is_refused_when_no_roles_are_allow_listed(app_client):
    c, k, oid = app_client
    assert (await c.get("/api/v1/me", headers=h(k.token(oid, scp=None, roles=["Admin"])))).status_code == 401


async def test_an_id_token_cannot_be_used_as_an_api_access_token(app_client, engine):
    """An OpenID Connect ID token (aud = the client id, no scp/roles, carries a nonce) must never authenticate an API call."""
    c, k, oid = app_client
    id_token = k.token(oid, scp=None, nonce="n-123", aud=AUD)
    assert (await c.get("/api/v1/me", headers=h(id_token))).status_code == 401
    async with engine.connect() as conn:
        assert (await conn.execute(text("select count(*) from user_identities where subject = :s"), {"s": oid})).scalar_one() == 0


async def test_identity_is_tenant_plus_object_id_and_sub_is_never_used(app_client, engine):
    c, k, oid = app_client
    assert (await c.get("/api/v1/me", headers=h(k.token(None, sub=oid)))).status_code == 401  # sub-only: refused
    ok = await c.get("/api/v1/me", headers=h(k.token(oid, sub="pairwise-sub-differs", preferred_username="x@example.test")))
    assert ok.status_code == 200
    async with engine.connect() as conn:
        row = (
            await conn.execute(text("select issuer, subject, tenant_id from user_identities where subject = :s"), {"s": oid})
        ).one()
    assert tuple(row) == (V2, oid, TID)  # (canonical issuer of tid, oid): e-mail is not the key
