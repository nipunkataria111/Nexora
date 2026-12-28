"""Entra ID specifics: issuer forms, OIDC metadata discovery of the signing keys, and the factory that builds the
validator from Settings. Pure helpers are separate from I/O so they can be tested without a network.

Verified C# reference: EntraConfiguration.ConfigureEntra (Nexus_Backend/src/Nexus.WebHost/Helpers/EntraConfiguration.cs:22-61).
See docs/history/ENTRA_ID_CSHARP_TO_PYTHON_GAP_ANALYSIS.md."""

import json
import threading
import time
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

from jwt import PyJWKClient

from nexus.core.config import GRAPH_AUDIENCES  # noqa: E402,F401
from nexus.infrastructure.auth.jwt_validator import (
    MICROSOFT_LOGIN_HOST,
    AuthError,
    KeyProvider,
    TokenValidator,
    canonical_issuer,
)

__all__ = [
    "canonical_issuer",
    "entra_issuers",
    "derived_authority",
    "OidcKeyProvider",
    "UnconfiguredValidator",
    "build_validator",
]


def entra_issuers(tenant_id: str) -> list[str]:
    """The two issuer forms Entra uses for one tenant: v2 tokens and v1 tokens (C# EntraConfiguration.cs:42-46)."""
    return [f"https://{MICROSOFT_LOGIN_HOST}/{tenant_id}/v2.0", f"https://sts.windows.net/{tenant_id}/"]


def derived_authority(tenants: Sequence[str]) -> str:
    """The authority for a single-tenant deployment; with several tenants it must be configured explicitly."""
    return f"https://{MICROSOFT_LOGIN_HOST}/{tenants[0]}/v2.0" if len(tenants) == 1 else ""


def _https_or_local(url: str, *, allow_local_http: bool) -> None:
    parts = urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if parts.scheme != "https" and not (allow_local_http and local and parts.scheme == "http"):
        raise AuthError("metadata must be fetched over https")


def default_fetch_json(url: str) -> dict[str, Any]:
    """Blocking (runs inside the validator's worker thread). Configured URL only; bounded size and time; https only."""
    if urlsplit(url).scheme not in (
        "https",
        "http",
    ):  # never file:, ftp: or a custom scheme (http only reaches loopback, see caller)
        raise AuthError("metadata must be fetched over https")
    req = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310  # nosec B310 - scheme checked above
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310  # nosec B310 - scheme checked above
        body = resp.read(1_000_001)
    if len(body) > 1_000_000:
        raise AuthError("metadata document too large")
    doc = json.loads(body)
    if not isinstance(doc, dict):
        raise AuthError("metadata document malformed")
    return doc


class OidcKeyProvider:
    """Signing keys from OpenID Connect metadata (the C# JwtBearer does the same from `Authority`).

    * Lazy: nothing is fetched until the first token is validated, so the API starts offline and tests need no network.
    * `jwks_uri` is taken from `{authority}/.well-known/openid-configuration`, must be https and must live on the authority's host
      (or login.microsoftonline.com): a tampered metadata document cannot point key retrieval at an attacker.
    * Keys are cached by PyJWKClient (refetched on an unknown `kid`, i.e. rotation). A failed discovery fails CLOSED (401) and is
      not retried for `failure_backoff` seconds so a broken IdP cannot be hammered by every request.
    * An explicit `jwks_url` skips discovery."""

    def __init__(
        self,
        *,
        authority: str = "",
        jwks_url: str = "",
        allow_local_http: bool = False,
        fetch_json: Callable[[str], dict[str, Any]] = default_fetch_json,
        key_client_factory: Callable[[str], Any] | None = None,
        failure_backoff: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not authority and not jwks_url:
            raise ValueError("an authority or a JWKS URL is required")
        self._authority, self._explicit, self._local = authority.rstrip("/"), jwks_url, allow_local_http
        self._fetch, self._backoff, self._clock = fetch_json, failure_backoff, clock
        self._factory = key_client_factory or (lambda uri: PyJWKClient(uri, cache_keys=True, lifespan=3600, timeout=5))
        self._client: Any = None
        self._failed_at: float | None = None
        self._lock = threading.Lock()

    def _discover(self) -> str:
        if self._explicit:
            _https_or_local(self._explicit, allow_local_http=self._local)
            return self._explicit
        _https_or_local(self._authority, allow_local_http=self._local)
        doc = self._fetch(f"{self._authority}/.well-known/openid-configuration")
        uri = doc.get("jwks_uri")
        if not isinstance(uri, str):
            raise AuthError("metadata has no jwks_uri")
        _https_or_local(uri, allow_local_http=self._local)
        host, trusted = urlsplit(uri).hostname, {urlsplit(self._authority).hostname, MICROSOFT_LOGIN_HOST}
        if host not in trusted:
            raise AuthError("jwks_uri host is not trusted")
        return uri

    def _key_client(self) -> Any:
        with self._lock:
            if self._client is not None:
                return self._client
            if self._failed_at is not None and self._clock() - self._failed_at < self._backoff:
                raise AuthError("signing keys unavailable")
            try:
                self._client = self._factory(self._discover())
            except Exception:  # noqa: BLE001 - any discovery problem is "keys unavailable"; no detail leaks
                self._failed_at = self._clock()
                raise AuthError("signing keys unavailable") from None
            self._failed_at = None
            return self._client

    def signing_key(self, token: str) -> Any:
        return self._key_client().get_signing_key_from_jwt(token).key


class UnconfiguredValidator:
    """Stands in when Entra is not configured in local/test: the API still starts (health, docs), but EVERY authenticated
    call is a 401. Production never gets here: Settings refuses to load without the Entra values."""

    def validate(self, token: str) -> Any:  # noqa: ARG002
        raise AuthError("authentication is not configured")


def build_validator(settings: Any, key_provider: KeyProvider | None = None) -> TokenValidator | UnconfiguredValidator:
    if not settings.entra_configured:
        return UnconfiguredValidator()
    keys = key_provider or OidcKeyProvider(
        authority=settings.entra_authority_effective,
        jwks_url=settings.entra_jwks_url,
        allow_local_http=settings.environment in ("local", "test"),
    )
    return TokenValidator(
        keys,
        issuers=settings.issuers,
        audience=settings.audiences,
        tenants=settings.tenants,
        required_scope=settings.entra_required_scope,
        app_roles=settings.app_roles,
        allowed_client_ids=settings.allowed_client_ids,
    )
