"""Authentication (get_principal) and authorization (require_action / authorize_action) dependencies.

Authentication has NO database writes (JIT provisioning happens only in GET /me). Authorization is membership-first: a non-member (or a
project that does not exist) gets 404 so existence is never revealed; a member lacking what the ACTION needs gets 403. What an action
needs is DATA (authz_actions / authz_action_requirements, read through nexus.authz.registry), never a role name or a permission code in
this file. There is no wildcard permission. The one platform exception (decision N-58) is also data: a holder of the permission the
registry marks `platform_exception` passes every project action in every live project, member or not; nobody else gets any bypass.
"""

import asyncio
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import api_key_service, audit_service, workflow_access
from nexus.authz import engine as authz_engine
from nexus.authz.registry import Registry, get_registry
from nexus.core.errors import DomainError, NotFoundError, PermissionRequiredError, TooManyRequestsError
from nexus.domain import api_keys
from nexus.infrastructure.auth.jwt_validator import AuthError, Claims, TokenValidator


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    status: str
    kind: str
    claims: Claims
    is_platform_admin: bool = False  # holds the permission the registry marks as the platform exception, on an approved account


@dataclass(frozen=True)
class AuthContext:
    principal: Principal
    project_id: UUID | None
    permissions: frozenset[str]
    registry: Registry | None = None

    def can(self, action_id: str, *, owned: bool = True) -> bool:
        """Would this caller pass `action_id` here? `owned=False`: the resource belongs to someone else (adds the foreign requirement)."""
        assert self.registry is not None  # noqa: S101 - narrows the type for the checker
        return self.registry.action(action_id).satisfied(self.permissions, owned=owned)

    @property
    def workflow_viewer(self) -> UUID | None:
        """Whose role-assigned workflows to filter for; None when this caller sees them all."""
        return None if self.can(authz_engine.WORKFLOW_VIEW_ALL_ACTION) else self.principal.user_id


class UserStateError(DomainError):
    status_hint = 403

    def __init__(self, status: str) -> None:
        super().__init__(f"user account is {status}")
        self.code = f"user.{'pending_approval' if status == 'pending' else status}"


async def get_conn(request: Request):
    async with request.app.state.engine.connect() as conn:
        yield conn


def _bearer(request: Request) -> str:
    h = request.headers.get("authorization", "")
    scheme, _, token = h.partition(" ")
    if scheme.lower() != "bearer" or not token:
        err = AuthError("bearer token required")
        err.code = "auth.required"
        raise err
    return token.strip()


async def authenticated_claims(request: Request) -> Claims:
    token = _bearer(request)
    if token.startswith(api_keys.TOKEN_PREFIX):  # project API key (service-to-service), never an Entra token
        s = request.app.state
        key_id = await api_key_service.authenticate(s.engine, s.secrets, s.settings.api_key_pepper_secret_name, token)
        if key_id is None:
            raise AuthError("invalid token")  # one generic answer for every failure mode
        return Claims(issuer=api_keys.IDENTITY_ISSUER, subject=str(key_id), tenant_id="api-key")
    validator: TokenValidator = request.app.state.validator
    return await asyncio.to_thread(validator.validate, token)  # key fetch may block


authenticated_claims.authz_principal = True  # type: ignore[attr-defined]  # marks "this route authenticates" for the coverage check


async def authn_only_marker() -> None:
    """Declares that a route is deliberately open to ANY approved signed-in user (no permission): read by the startup coverage check."""
    return None


authn_only_marker.authz_authn_only = True  # type: ignore[attr-defined]


async def public_marker() -> None:
    """Declares that a route is deliberately reachable WITHOUT authentication (probes): read by the startup coverage check."""
    return None


public_marker.authz_public = True  # type: ignore[attr-defined]


def declares_actions(*action_ids: str):
    """For a route that authorizes inline through `authorize_action` (the project comes from the body or the row): names the actions."""

    async def marker() -> None:
        return None

    marker.authz_declared = tuple(action_ids)  # type: ignore[attr-defined]
    return Depends(marker)


# `is_admin`: does the user hold the permission the registry marks `platform_exception`? (a column of the catalogue, not a role name)
_FIND_USER = text(
    "select u.id, u.status, u.kind, (u.status = 'approved' and exists (select 1 from system_role_assignments sa "
    "join role_permissions rp on rp.role_id = sa.role_id join permissions p on p.id = rp.permission_id "
    "where sa.user_id = u.id and p.kind = 'platform_exception')) as is_admin "
    "from user_identities i join users u on u.id = i.user_id where i.issuer = :iss and i.subject = :sub"
)


async def _principal(claims: Claims, conn: AsyncConnection, *, allow_pending: bool) -> Principal:
    row = (await conn.execute(_FIND_USER, {"iss": claims.issuer, "sub": claims.subject})).first()
    if row is None:
        raise UserStateError("pending")  # unknown identity: must call GET /me first (JIT provisioning)
    p = Principal(row[0], row[1], row[2], claims, bool(row[3]))
    if p.status != "approved" and not (allow_pending and p.status == "pending"):
        raise UserStateError(p.status)
    return p


def throttle(request: Request, user_id: UUID, bucket: str) -> None:
    """Per-user token bucket (after authentication, so unauthenticated floods cost no database work and cannot exhaust a user's
    budget). Raises 429 with Retry-After."""
    wait = request.app.state.limiters[bucket].check(str(user_id))
    if wait:
        raise TooManyRequestsError("rate limit exceeded; retry later", retry_after=wait)


async def get_principal(
    request: Request, claims: Claims = Depends(authenticated_claims), conn: AsyncConnection = Depends(get_conn)
):
    p = await _principal(claims, conn, allow_pending=False)
    throttle(request, p.user_id, "api")
    return p


async def authenticated_only(principal: Principal = Depends(get_principal)) -> Principal:
    """Any approved signed-in user, deliberately NO permission (reference lists, own profile-like reads): classified for the startup check."""
    return principal


authenticated_only.authz_authn_only = True  # type: ignore[attr-defined]


async def get_principal_allow_pending(
    request: Request, claims: Claims = Depends(authenticated_claims), conn: AsyncConnection = Depends(get_conn)
):
    p = await _principal(claims, conn, allow_pending=True)
    throttle(request, p.user_id, "api")
    return p


async def _audit_denied(
    request: Request, principal: Principal, project_id: UUID | None, permission: str, action_id: str | None = None
) -> None:
    route = getattr(request.scope.get("route"), "path", None) or "unknown"  # the TEMPLATE, never the concrete URL
    await audit_service.record_denied(
        request.app.state.engine,
        actor=principal.user_id,
        project_id=project_id,
        permission=permission,
        method=request.method,
        route=route,
        request_id=getattr(request.state, "request_id", None),
        action=action_id,
    )


async def authorize_action(
    request: Request,
    principal: Principal,
    conn: AsyncConnection,
    action_id: str,
    project_id: UUID | None = None,
    *,
    owned: bool = True,
    registry: Registry | None = None,
) -> AuthContext:
    """The ONE authorization decision. `owned=False` says the resource belongs to someone else (adds the action's foreign requirement).
    Platform actions need no project. Project actions answer 404 for a missing project or a non-member, 403 (audited) for a member
    lacking what the action needs."""
    registry = registry or await get_registry(conn)
    action = registry.action(action_id)
    if action.scope == "platform":
        held = await authz_engine.system_permissions(conn, principal.user_id)
        missing = action.missing(held, owned=owned)
        if missing:
            await _audit_denied(request, principal, None, missing[0], action_id)
            if registry.platform_exception_codes & set(missing):
                raise PermissionRequiredError("this operation requires a system administrator")
            raise PermissionRequiredError(f"permission '{missing[0]}' is required")
        return AuthContext(principal, None, held, registry)
    if project_id is None:
        raise NotFoundError("not found")
    access = await authz_engine.project_access(conn, principal.user_id, project_id, platform_admin=principal.is_platform_admin)
    if not access.exists:  # no such (live) project
        raise NotFoundError("not found")
    if access.member_status != "active" and not principal.is_platform_admin:  # not a member / suspended
        raise NotFoundError("not found")
    missing = action.missing(access.permissions, owned=owned)
    if missing:
        await _audit_denied(request, principal, project_id, missing[0], action_id)
        raise PermissionRequiredError(f"permission '{missing[0]}' is required in this project")
    return AuthContext(principal, project_id, access.permissions, registry)


async def _require_visible_workflow(request: Request, conn: AsyncConnection, ctx: AuthContext) -> None:
    """One gate for every project route that names a workflow or a run in its path, present and future (see workflow_access)."""
    for name, require in (("workflow_id", workflow_access.require_workflow), ("run_id", workflow_access.require_run)):
        try:
            target = UUID(request.path_params[name])
        except (KeyError, ValueError):
            continue  # not in this path, or malformed: the route's own validation answers that
        await require(conn, ctx.project_id, target, ctx.workflow_viewer)


def require_action(action_id: str, *, project_param: str = "project_id"):
    """Route dependency: the caller must be allowed `action_id`. A project action reads the project from the path (`project_param`)."""

    async def dep(
        request: Request, principal: Principal = Depends(get_principal), conn: AsyncConnection = Depends(get_conn)
    ) -> AuthContext:
        registry = await get_registry(conn)
        if registry.action(action_id).scope == "platform":
            return await authorize_action(request, principal, conn, action_id, registry=registry)
        try:
            project_id = UUID(request.path_params[project_param])
        except (KeyError, ValueError):
            raise NotFoundError("not found") from None  # malformed id: indistinguishable from unknown
        ctx = await authorize_action(request, principal, conn, action_id, project_id, registry=registry)
        await _require_visible_workflow(request, conn, ctx)
        return ctx

    dep.authz_action = action_id  # type: ignore[attr-defined]  # read by the startup coverage check and the tests
    return dep
