import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.middleware.base import BaseHTTPMiddleware

from nexus.api.errors import install_error_handlers, problem
from nexus.api.routers import (
    admin,
    agents,
    api_keys,
    audit,
    authz,
    demo_login,
    directory,
    health,
    integrations,
    knowledge,
    llm,
    me,
    members,
    project_phases,
    projects,
    rag,
    reference_data,
    runs,
    secret_refs,
    skills,
    system_limits,
    tools,
    usage,
    workflow_routing,
    workflow_types,
    workflows,
)
from nexus.application.mcp_oauth import EntraAccessTokens
from nexus.application.ports import CredentialCipher, McpGateway, SecretStore
from nexus.application.workflow_routing_service import RouterModel
from nexus.bootstrap import default_secret_store
from nexus.core.config import Settings, get_settings
from nexus.core.logging import bind_context, configure_logging
from nexus.infrastructure.auth.demo import DemoIdentity
from nexus.infrastructure.auth.entra import UnconfiguredValidator, build_validator
from nexus.infrastructure.auth.entra_oauth import entra_client_from_settings
from nexus.infrastructure.auth.jwt_validator import KeyProvider
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.ratelimit import RateLimiter
from nexus.infrastructure.secrets.crypto import UnconfiguredCredentialCipher, cipher_from_settings
from nexus.infrastructure.storage.skill_documents import storage_from_settings


async def _validate_authorization(app: FastAPI) -> None:
    """Refuse to start when the route/permission/action coverage is broken (an unguarded route, an unenforced permission, an unknown action).
    A database that cannot be reached only skips the check (it is a deployment check; every request still fails closed on its own)."""
    from sqlalchemy.exc import ProgrammingError, SQLAlchemyError

    from nexus.authz import startup as authz_startup
    from nexus.authz.registry import load

    try:
        async with app.state.engine.connect() as conn:
            registry = await load(conn)
    except ProgrammingError:  # the database answers, but the authorization tables are not there: every request would fail
        raise RuntimeError("the authorization tables are missing from this database: run `alembic upgrade head` first") from None
    except (SQLAlchemyError, OSError):
        logging.getLogger("nexus.authz").warning("authorization coverage not checked: database unreachable at start-up")
        return
    problems = authz_startup.validate(registry, authz_startup.collect_bindings(app))
    if problems:
        raise RuntimeError("authorization coverage check failed:\n  " + "\n  ".join(problems))


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
}

# The interactive docs (local/test only) are HTML that loads Swagger UI from jsDelivr and runs an inline start-up script; the
# Authorize popup redeems its PKCE code at Microsoft's token endpoint. Everything else keeps the strict `default-src 'none'`.
DOCS_PATHS = ("/api/v1/docs", "/api/v1/docs/oauth2-redirect")
DOCS_CSP = (
    "default-src 'none'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com https://cdn.jsdelivr.net; "
    "connect-src 'self' https://login.microsoftonline.com; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


class RequestMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_bytes: int) -> None:
        super().__init__(app)
        self._max = max_bytes

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = rid[:128]
        bind_context(request_id=request.state.request_id)
        if int(request.headers.get("content-length") or 0) > self._max:
            resp = problem(request, 413, "payload.too_large")
        else:
            resp = await call_next(request)
        resp.headers["X-Request-Id"] = request.state.request_id
        if request.url.path in DOCS_PATHS:
            resp.headers.setdefault("Content-Security-Policy", DOCS_CSP)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp


def _swagger_oauth(settings: Settings) -> dict | None:
    """Swagger "Authorize" via authorization-code + PKCE against a SPA public client: no client secret exists anywhere."""
    if not settings.entra_swagger_client_id:
        return None
    return {
        "clientId": settings.entra_swagger_client_id,
        "usePkceWithAuthorizationCodeGrant": True,
        "scopes": " ".join(settings.swagger_scopes),
    }


def _declare_project_id(schema: dict) -> None:
    """The authorization dependency reads `project_id` from the URL itself, so FastAPI does not list it as a parameter and
    Swagger has no box to fill it in (it sends the literal `{project_id}`). Documents it; request handling is unchanged."""
    for path, item in schema["paths"].items():
        if "{project_id}" not in path:
            continue
        for op in item.values():
            if not isinstance(op, dict) or "responses" not in op:
                continue
            parameters = op.setdefault("parameters", [])
            if not any(p.get("in") == "path" and p.get("name") == "project_id" for p in parameters):
                parameters.insert(
                    0, {"name": "project_id", "in": "path", "required": True, "schema": {"type": "string", "format": "uuid"}}
                )


def _openapi(app: FastAPI, settings: Settings) -> dict:
    """Standard FastAPI schema plus the security schemes: HTTP bearer (paste an access token) and, when a Swagger client is
    configured, OAuth2 authorization-code. Every operation except /health/* requires it. Documents auth; enforces nothing."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    schemes: dict[str, dict] = {"bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}
    requirement: list[dict] = [{"bearerAuth": []}]
    if settings.entra_swagger_client_id and settings.swagger_scopes and settings.entra_authority_effective:
        base = settings.entra_authority_effective.removesuffix("/v2.0")
        schemes["entraOAuth"] = {
            "type": "oauth2",
            "flows": {
                "authorizationCode": {
                    "authorizationUrl": f"{base}/oauth2/v2.0/authorize",
                    "tokenUrl": f"{base}/oauth2/v2.0/token",
                    "scopes": {sc: "delegated access" for sc in settings.swagger_scopes},
                }
            },
        }
        requirement.append({"entraOAuth": settings.swagger_scopes})
    schema.setdefault("components", {})["securitySchemes"] = schemes
    _declare_project_id(schema)
    for path, item in schema["paths"].items():
        if path.startswith("/health"):
            continue
        for op in item.values():
            if isinstance(op, dict) and "responses" in op:
                op["security"] = requirement
    app.openapi_schema = schema
    return schema


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    key_provider: KeyProvider | None = None,
    secret_store: SecretStore | None = None,
    egress: EgressPolicy | None = None,
    cipher: CredentialCipher | None = None,
    mcp_gateway: McpGateway | None = None,  # None: MCP test and synchronisation answer 503 (see nexus.composition)
    workflow_builders: frozenset[str] = frozenset(),  # MAF builders installed (see nexus.composition); others are unavailable
    # builds the Auto mode router once the engine exists; None: Auto mode answers 503 (see nexus.composition)
    workflow_router_factory: Callable[[AsyncEngine, CredentialCipher, EgressPolicy], RouterModel] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    demo = DemoIdentity() if settings.demo_login_enabled else None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = engine or create_async_engine(settings.database_url("postgresql+asyncpg"), pool_pre_ping=True)
        app.state.demo = demo
        app.state.validator = demo.validator() if demo else build_validator(settings, key_provider)
        if demo:
            logging.getLogger("nexus.auth").warning("AUTH_MODE=local-dev: anyone on this machine can sign in as the demo user")
        if isinstance(app.state.validator, UnconfiguredValidator):
            logging.getLogger("nexus.auth").warning(
                "Entra is not configured (ENTRA_TENANT_ALLOWLIST / ENTRA_AUDIENCE): every authenticated request will be 401"
            )
        app.state.settings = settings
        app.state.limiters = {
            "api": RateLimiter(settings.rate_limit_api_per_minute, settings.rate_limit_api_burst),
            "submit": RateLimiter(settings.rate_limit_submit_per_minute, settings.rate_limit_submit_burst),
            # choosing a workflow reaches a model, like submitting; its own bucket so an Auto message is not charged twice
            "route": RateLimiter(settings.rate_limit_submit_per_minute, settings.rate_limit_submit_burst),
        }
        app.state.egress = egress or EgressPolicy.from_settings(settings)
        app.state.tool_egress = app.state.egress.for_tools()
        app.state.secrets = secret_store or default_secret_store(settings)
        app.state.cipher = cipher or cipher_from_settings(settings)
        app.state.mcp = mcp_gateway
        # "Sign in with Microsoft" for integrations; None when ENTRA_INTEGRATION_CLIENT_ID is not set (the type is not offered)
        app.state.entra_client = entra_client_from_settings(settings)
        app.state.entra_tokens = (
            None
            if app.state.entra_client is None
            else EntraAccessTokens(app.state.engine, app.state.cipher, app.state.entra_client)
        )
        app.state.workflow_builders = workflow_builders
        app.state.workflow_router = (
            workflow_router_factory(app.state.engine, app.state.cipher, app.state.egress) if workflow_router_factory else None
        )
        app.state.skill_documents = storage_from_settings(settings)
        if isinstance(app.state.cipher, UnconfiguredCredentialCipher):
            logging.getLogger("nexus.credentials").warning(
                "CREDENTIAL_ENCRYPTION_KEYS is not set: LLM provider API keys cannot be stored or used (503)"
            )
        await _validate_authorization(app)
        try:
            yield
        finally:
            if engine is None:
                await app.state.engine.dispose()

    dev = settings.environment in ("local", "test")  # schema/docs are not served in staging/production
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json" if dev else None,
        docs_url="/api/v1/docs" if dev else None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url="/api/v1/docs/oauth2-redirect" if dev else None,
        swagger_ui_init_oauth=_swagger_oauth(settings) if dev else None,
    )
    app.openapi = lambda: _openapi(app, settings)  # type: ignore[method-assign]
    app.add_middleware(RequestMiddleware, max_bytes=settings.max_request_bytes)
    if settings.cors_origins:  # explicit allow-list only; empty = no cross-origin access
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "If-Match", "Idempotency-Key", "X-Request-Id"],
        )
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(me.router, prefix="/api/v1")
    app.include_router(authz.router, prefix="/api/v1")
    app.include_router(audit.router, prefix="/api/v1")
    app.include_router(rag.router, prefix="/api/v1")
    if demo:
        app.include_router(demo_login.router, prefix="/api/v1")
    app.include_router(projects.router, prefix="/api/v1")
    app.include_router(project_phases.router, prefix="/api/v1")
    app.include_router(reference_data.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    app.include_router(members.router, prefix="/api/v1")
    app.include_router(api_keys.router, prefix="/api/v1")
    app.include_router(directory.router, prefix="/api/v1")
    app.include_router(llm.router, prefix="/api/v1")
    app.include_router(llm.providers_router, prefix="/api/v1")
    app.include_router(llm.project_router, prefix="/api/v1")
    app.include_router(tools.router, prefix="/api/v1")
    app.include_router(integrations.router, prefix="/api/v1")
    app.include_router(integrations.oauth_router, prefix="/api/v1")
    app.include_router(agents.router, prefix="/api/v1")
    app.include_router(workflows.router, prefix="/api/v1")
    app.include_router(workflow_types.router, prefix="/api/v1")
    app.include_router(workflow_routing.router, prefix="/api/v1")
    app.include_router(runs.router, prefix="/api/v1")
    app.include_router(knowledge.router, prefix="/api/v1")
    app.include_router(usage.router, prefix="/api/v1")
    app.include_router(skills.library, prefix="/api/v1")
    app.include_router(skills.agent_skills, prefix="/api/v1")
    app.include_router(secret_refs.router, prefix="/api/v1")
    app.include_router(system_limits.router, prefix="/api/v1")
    return app
