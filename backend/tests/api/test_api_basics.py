import re

import httpx
import pytest
from fastapi import Depends

from nexus.api.deps import public_marker
from nexus.api.main import create_app
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from tests.api.conftest import settings

PUBLIC = {"/health/live", "/health/ready"}


async def test_unauthenticated_sweep_over_every_openapi_operation(client):
    spec = (await client.get("/api/v1/openapi.json")).json()
    checked = 0
    for path, ops in spec["paths"].items():
        if path in PUBLIC:
            continue
        url = path.replace("{project_id}", "00000000-0000-0000-0000-000000000000")
        for method in ops:
            r = await client.request(method.upper(), url)
            assert r.status_code == 401, f"{method.upper()} {path} is reachable without a token ({r.status_code})"
            checked += 1
    assert checked >= 3


async def test_health_endpoints_are_public_and_ready_matches_migration_head(client):
    assert (await client.get("/health/live")).json() == {"status": "live"}
    r = await client.get("/health/ready")
    assert r.status_code == 200 and r.json() == {"status": "ready"}


async def test_security_headers_and_request_id_echo(client):
    r = await client.get("/health/live", headers={"X-Request-Id": "req-123"})
    assert r.headers["x-request-id"] == "req-123"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in r.headers["content-security-policy"] and "strict-transport-security" in r.headers


async def test_swagger_page_may_load_its_assets_but_the_api_keeps_the_strict_policy(client):
    docs = await client.get("/api/v1/docs")
    csp = docs.headers["content-security-policy"]
    assert docs.status_code == 200 and "https://cdn.jsdelivr.net" in csp and "frame-ancestors 'none'" in csp
    assert "https://login.microsoftonline.com" in csp  # the Authorize popup redeems its PKCE code there
    api = await client.get("/api/v1/me")
    assert api.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"


async def test_request_id_generated_when_absent(client):
    assert len((await client.get("/health/live")).headers["x-request-id"]) >= 32


async def test_unknown_route_is_problem_json_404(client):
    r = await client.get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["code"] == "not_found" and r.json()["type"] == "urn:nexus:error:not_found"


async def test_oversized_body_rejected_413(client):
    r = await client.post("/api/v1/me", content=b"x", headers={"Content-Length": str(50 * 1024 * 1024)})
    assert r.status_code == 413 and r.json()["code"] == "payload.too_large"


async def test_ready_is_503_when_database_unreachable(issuer):
    from sqlalchemy.ext.asyncio import create_async_engine

    dead = create_async_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none", pool_pre_ping=False)
    app = create_app(settings(), engine=dead, key_provider=issuer, secret_store=InMemorySecretStore())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get("/health/ready")
    assert r.status_code == 503 and r.json() == {"status": "not_ready"}  # no connection details leaked
    await dead.dispose()


async def test_unhandled_exception_returns_sanitised_500(engine, issuer):
    app = create_app(settings(), engine=engine, key_provider=issuer, secret_store=InMemorySecretStore())

    @app.get("/boom", dependencies=[Depends(public_marker)])  # a deliberately public route, so start-up coverage accepts it
    async def boom():
        raise RuntimeError("secret-connection-string postgresql://u:pw@h/db")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t"
        ) as c:
            r = await c.get("/boom")
    assert r.status_code == 500 and "secret" not in r.text and "postgresql" not in r.text
    assert r.json()["code"] == "internal.error" and r.json()["traceId"]


async def test_cors_default_denies_cross_origin(client):
    r = await client.get("/health/live", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


async def test_cors_allows_only_configured_origins(engine, issuer):
    s = settings().model_copy(update={"cors_allowed_origins": "https://app.example"})
    app = create_app(s, engine=engine, key_provider=issuer, secret_store=InMemorySecretStore())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            ok = await c.get("/health/live", headers={"Origin": "https://app.example"})
            bad = await c.get("/health/live", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "https://app.example"
    assert "access-control-allow-origin" not in bad.headers


@pytest.mark.parametrize("env,expect_docs", [("test", 200), ("staging", 404)])
async def test_docs_only_in_local_and_test(engine, issuer, env, expect_docs):
    s = settings().model_copy(update={"environment": env, "auth_mode": "entra" if env == "staging" else "local-dev"})
    app = create_app(s, engine=engine, key_provider=issuer, secret_store=InMemorySecretStore())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            assert (await c.get("/api/v1/docs")).status_code == expect_docs


async def test_openapi_schema_not_served_in_production_like_environments(engine, issuer):
    s = settings().model_copy(update={"environment": "staging", "auth_mode": "entra"})
    app = create_app(s, engine=engine, key_provider=issuer, secret_store=InMemorySecretStore())
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            assert (await c.get("/api/v1/openapi.json")).status_code == 404


async def test_openapi_declares_every_path_parameter_so_swagger_can_fill_it(client):
    spec = (await client.get("/api/v1/openapi.json")).json()
    for path, ops in spec["paths"].items():
        in_url = set(re.findall(r"\{(\w+)\}", path))
        for method, op in ops.items():
            declared = [p["name"] for p in op.get("parameters", []) if p["in"] == "path"]
            assert sorted(declared) == sorted(in_url), f"{method.upper()} {path}: {declared}"
