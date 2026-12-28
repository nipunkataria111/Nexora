"""The local demo sign-in: it exists only for ENVIRONMENT=local + AUTH_MODE=local-dev, and only its own tokens work there."""

import time

import httpx
import jwt
import pytest
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.core.config import Settings, get_settings
from nexus.demo import AGENTS, _workflows, seed
from nexus.infrastructure.auth import demo
from nexus.infrastructure.auth.jwt_validator import AuthError
from nexus.infrastructure.secrets.stores import InMemorySecretStore

LOGIN = "/api/v1/auth/demo-login"


def configured(**over) -> Settings:
    s = get_settings()
    base = {
        "environment": "local",
        "auth_mode": "local-dev",
        "database_host": s.database_host,
        "database_port": s.database_port,
        "database_name": s.database_name,
        "database_user": s.database_user,
        "database_password": s.database_password,
    }
    return Settings(_env_file=None, **{**base, **over})


async def _call(app, method: str, path: str, *, host: str = "127.0.0.1", token: str | None = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 1)), base_url="http://test") as c:
        return await c.request(method, path, headers=headers)


@pytest.fixture
async def app(engine):
    a = create_app(configured(), engine=engine, secret_store=InMemorySecretStore())
    async with a.router.lifespan_context(a):
        yield a
    async with engine.begin() as c:
        uid = (await c.execute(text("select user_id from user_identities where issuer = :i"), {"i": demo.DEMO_ISSUER})).scalar()
        if uid:
            await c.execute(text("delete from user_identities where user_id = :u"), {"u": uid})
            await c.execute(text("delete from users where id = :u"), {"u": uid})


async def test_the_demo_user_signs_in_and_starts_without_any_rights(app):
    r = await _call(app, "POST", LOGIN)
    assert r.status_code == 200 and r.json()["expiresIn"] == demo.TOKEN_LIFETIME_SECONDS
    me = (await _call(app, "GET", "/api/v1/me", token=r.json()["accessToken"])).json()
    assert (me["displayName"], me["status"], me["isPlatformAdmin"]) == (demo.DEMO_NAME, "pending", False)


async def test_only_a_caller_on_this_machine_gets_a_token(app):
    for host in ("192.168.1.20", "10.0.0.5", "not-an-address"):
        r = await _call(app, "POST", LOGIN, host=host)
        assert r.status_code == 403 and "accessToken" not in r.text


async def test_other_tokens_are_refused_in_demo_mode(app, issuer):
    real = demo.DemoIdentity()  # another process: same claims, different key
    good = (await _call(app, "POST", LOGIN)).json()["accessToken"]
    head, payload, signature = good.split(".")
    tampered = f"{head}.{payload[:-4]}AAAA.{signature}"
    unsigned = jwt.encode(jwt.decode(good, options={"verify_signature": False}), None, algorithm="none")
    for bad in (real.issue(), issuer.token("someone"), tampered, unsigned, ""):
        assert (await _call(app, "GET", "/api/v1/me", token=bad)).status_code == 401


def test_a_demo_token_expires(monkeypatch):
    identity = demo.DemoIdentity()
    now = time.time()
    monkeypatch.setattr(demo.time, "time", lambda: now - demo.TOKEN_LIFETIME_SECONDS - 60)
    old = identity.issue()
    with pytest.raises(AuthError):
        identity.validator().validate(old)


@pytest.mark.parametrize(
    "over",
    [
        {"auth_mode": "entra"},
        {"environment": "test", "auth_mode": "local-dev"},
        {
            "environment": "production",
            "auth_mode": "entra",
            "entra_tenant_allowlist": "11111111-1111-1111-1111-111111111111",
            "entra_audience": "api://x",
            "azure_key_vault_url": "https://v.example",
            "azure_storage_account_url": "https://s.example",
            "credential_encryption_keys": "k1:dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHR0dHQ=",
        },
    ],
)
async def test_the_route_does_not_exist_in_any_other_configuration(over):
    app = create_app(configured(**over), secret_store=InMemorySecretStore())
    assert (await _call(app, "POST", LOGIN)).status_code == 404


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployed_environments_refuse_the_demo_mode(environment):
    with pytest.raises(ValueError, match="AUTH_MODE=local-dev is only allowed"):
        configured(environment=environment)


async def test_sample_data_is_refused_outside_demo_mode():
    said: list[str] = []
    assert await seed(configured(auth_mode="entra"), out=said.append) == 2
    assert await seed(configured(), llm_config="x", out=said.append) == 2
    assert all(line.startswith("refused") for line in said)


def test_the_sample_workflows_can_be_started_from_the_workspace_and_return_a_result():
    for wf in _workflows(dict.fromkeys(AGENTS, "agent-id")):
        assert not wf.get(
            "inputDefinitions"
        )  # the workspace sends only the user's message, so a required input would block the run
        written = {v for s in wf["steps"] for v in s.get("writes", [])}
        (end,) = [s for s in wf["steps"] if s["type"] == "terminal"]
        assert end["reads"] and set(end["reads"]) <= written
