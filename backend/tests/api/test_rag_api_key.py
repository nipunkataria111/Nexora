"""GET /auth/rag-api-key: only an approved person gets the document service key."""

import httpx
from pydantic import SecretStr

from nexus.api.main import create_app
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from tests.api.conftest import settings

URL = "/api/v1/auth/rag-api-key"
KEY = "throw-away-rag-key"


async def _get(engine, issuer, subject: str | None, key: str = KEY) -> httpx.Response:
    s = settings().model_copy(update={"rag_api_key": SecretStr(key)})
    app = create_app(s, engine=engine, key_provider=issuer, secret_store=InMemorySecretStore())
    headers = {"Authorization": f"Bearer {issuer.token(subject)}"} if subject else {}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await c.get(URL, headers=headers)


async def test_an_approved_user_gets_the_key_and_it_is_not_cacheable(engine, issuer, world):
    r = await _get(engine, issuer, world.subs["alice"])
    assert r.status_code == 200 and r.json() == {"apiKey": KEY}
    assert r.headers["cache-control"] == "no-store"


async def test_without_a_token_the_key_is_refused(engine, issuer):
    r = await _get(engine, issuer, None)
    assert r.status_code == 401 and KEY not in r.text


async def test_a_pending_user_is_refused(engine, issuer, world):
    r = await _get(engine, issuer, world.subs["dave"])
    assert r.status_code == 403 and r.json()["code"] == "user.pending_approval" and KEY not in r.text


async def test_unconfigured_key_is_a_503(engine, issuer, world):
    r = await _get(engine, issuer, world.subs["alice"], key="  ")
    assert r.status_code == 503 and r.json()["code"] == "rag.unconfigured"
