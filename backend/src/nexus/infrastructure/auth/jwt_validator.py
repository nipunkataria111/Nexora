"""Entra ID access-token validation (resource server only; this API never issues tokens).

RS256 only. Signature (Microsoft JWKS), iss, aud, exp, nbf, iat, tenant allow-list (`tid`), object id (`oid`) and an ACCESS-token
shape are all required: a token must carry a delegated scope (`scp`) or an ALLOW-LISTED app role, so an ID token (which has
neither) can never authenticate an API call. Optionally the client application (`azp` v2 / `appid` v1) must be allow-listed.
E-mail is never an authorization input. Identity = (canonical issuer of `tid`, `oid`), i.e. tenant id + object id; the returned
issuer is the tenant's canonical v2 form, so v1 and v2 tokens are one person.
Key retrieval is pluggable so tests use a locally generated issuer.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

import jwt
from jwt import PyJWKClient

from nexus.core.errors import DomainError

MICROSOFT_LOGIN_HOST = "login.microsoftonline.com"

REQUIRED_SCOPE = "access_as_user"
ALLOWED_ALGORITHMS = ("RS256",)


class AuthError(DomainError):
    code = "auth.invalid_token"
    status_hint = 401


@dataclass(frozen=True)
class Claims:
    issuer: str
    subject: str  # the Entra object id (oid): stable per user per tenant
    tenant_id: str
    scopes: frozenset[str] = field(default_factory=frozenset)
    roles: frozenset[str] = field(default_factory=frozenset)
    display_name: str | None = None
    email: str | None = None  # contact attribute only
    login_name: str | None = None  # Entra sign-in name (UPN); never the editable `email` claim


def canonical_issuer(issuer: str, tenant_id: str) -> str:
    """ONE issuer string per Entra tenant: the v1 (sts.windows.net) and v2 forms of THIS tenant map to the v2 form, because the
    identity key is (issuer, oid) and one person must not become two users. Anything else is returned unchanged."""
    v2, v1 = f"https://{MICROSOFT_LOGIN_HOST}/{tenant_id}/v2.0", f"https://sts.windows.net/{tenant_id}/"
    return v2 if issuer in (v1, v2) else issuer


class KeyProvider(Protocol):
    def signing_key(self, token: str) -> Any: ...


class JwksKeyProvider:
    """PyJWKClient caches keys and refetches on unknown kid (rotation). Blocking: call via a thread."""

    def __init__(self, jwks_url: str, *, lifespan_seconds: int = 3600) -> None:
        self._client = PyJWKClient(jwks_url, cache_keys=True, lifespan=lifespan_seconds, timeout=5)

    def signing_key(self, token: str) -> Any:
        return self._client.get_signing_key_from_jwt(token).key


class TokenValidator:
    def __init__(
        self,
        keys: KeyProvider,
        *,
        issuers: list[str],
        audience: str | list[str],
        tenants: set[str],
        leeway_seconds: int = 30,
        required_scope: str = "",
        app_roles: frozenset[str] | set[str] = frozenset(),
        allowed_client_ids: frozenset[str] | set[str] = frozenset(),
    ) -> None:
        audiences = [audience] if isinstance(audience, str) else list(audience)
        if not issuers or not [a for a in audiences if a] or not tenants:
            raise ValueError("issuers, audience and tenant allow-list are required")
        self._keys, self._issuers, self._aud = keys, issuers, audiences
        self._tenants, self._leeway = tenants, leeway_seconds
        self._scope, self._app_roles = required_scope, frozenset(app_roles)
        self._clients = frozenset(allowed_client_ids)

    def validate(self, token: str) -> Claims:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ALLOWED_ALGORITHMS:  # rejects none/HS256 key-confusion before any key use
                raise AuthError("unsupported signing algorithm")
            key = self._keys.signing_key(token)
            payload = jwt.decode(
                token,
                key,
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self._aud,
                issuer=self._issuers,
                leeway=self._leeway,
                options={"require": ["exp", "nbf", "iat", "iss", "aud"]},
            )
        except AuthError:
            raise
        except Exception:  # noqa: BLE001  any parsing/verification/key error is simply "invalid token"; no detail leaks
            raise AuthError("token validation failed") from None
        tid = payload.get("tid")
        if tid not in self._tenants:
            raise AuthError("tenant not allowed")
        scopes = frozenset(str(payload.get("scp", "")).split())
        roles = frozenset(payload.get("roles") or [])
        # Token type: an access token carries `scp` (delegated) or `roles` (app). An ID token carries neither and is refused even
        # when no specific scope is configured. Role-only tokens need an allow-listed role.
        if not scopes and not (roles & self._app_roles):
            raise AuthError("not an access token for this API")
        # When a scope is configured it is mandatory unless an allow-listed app role is present.
        if self._scope and self._scope not in scopes and not (roles & self._app_roles):
            raise AuthError("required scope or app role missing")
        if self._clients and (payload.get("azp") or payload.get("appid")) not in self._clients:
            raise AuthError("client application not allowed")
        subject = payload.get("oid")  # never `sub` (pairwise per application) and never an e-mail
        if not subject or not isinstance(subject, str):
            raise AuthError("subject missing")
        return Claims(
            issuer=canonical_issuer(payload["iss"], tid),
            subject=str(subject),
            tenant_id=tid,
            scopes=scopes,
            roles=roles,
            display_name=payload.get("name"),
            email=payload.get("preferred_username") or payload.get("email") or payload.get("upn"),
            login_name=payload.get("preferred_username") or payload.get("upn"),
        )
