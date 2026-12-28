"""Microsoft Entra ID delegated sign-in for MCP integrations (implements nexus.application.ports.EntraClient) with MSAL.

The API is a CONFIDENTIAL client: authorization code flow with PKCE, state and nonce (all checked by MSAL), against the ONE
tenant-specific authority of this deployment (never /common). What MSAL keeps (the token cache, refresh token included) is
returned to the caller as an opaque string, which stores it encrypted; nothing is cached on disk here.

Every message and error carries a stable reason only: never a token, the client credential, or what Microsoft said (its error
descriptions can contain account names). Blocking calls: the application runs them off the event loop."""

import logging
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any

import msal

from nexus.application.ports import EntraAccessToken, EntraSignIn, EntraSignInError
from nexus.core.config import Settings

log = logging.getLogger("nexus.entra_sign_in")

# OAuth errors that mean the stored sign-in can no longer be used: the person has to sign in again
_REAUTHENTICATE = frozenset({"invalid_grant", "interaction_required", "consent_required", "login_required", "invalid_client"})
_SIGN_IN_REASONS = {
    "access_denied": "denied",
    "consent_required": "consent_required",
    "interaction_required": "consent_required",
    "invalid_grant": "invalid_grant",
    "invalid_client": "app_misconfigured",
    "unauthorized_client": "app_misconfigured",
    "invalid_scope": "invalid_scope",
    "invalid_resource": "invalid_scope",
}
HTTP_TIMEOUT_SECONDS = 15


def _msal_authority(authority: str) -> str:
    """MSAL wants the tenant authority without the v2.0 suffix the token validator uses."""
    authority = authority.rstrip("/")
    return authority[: -len("/v2.0")] if authority.endswith("/v2.0") else authority


class MsalEntraClient:
    def __init__(self, *, client_id: str, client_credential: str | dict[str, str], authority: str, redirect_uri: str) -> None:
        self._client_id, self._credential = client_id, client_credential
        self._authority, self._redirect_uri = _msal_authority(authority), redirect_uri
        self._http_cache: dict[Any, Any] = {}  # instance metadata only, shared by every application object
        self._lock = threading.Lock()

    def __repr__(self) -> str:  # never the credential
        return f"MsalEntraClient(client_id={self._client_id!r}, authority={self._authority!r})"

    def _app(self, cache: msal.SerializableTokenCache | None = None) -> msal.ConfidentialClientApplication:
        with self._lock:  # the shared metadata cache is a plain dict
            return msal.ConfidentialClientApplication(
                self._client_id,
                client_credential=self._credential,
                authority=self._authority,
                token_cache=cache,
                http_cache=self._http_cache,
                timeout=HTTP_TIMEOUT_SECONDS,
            )

    # -- sign-in ------------------------------------------------------------------------------------------------------
    def begin(self, scopes: Sequence[str], *, login_hint: str | None) -> tuple[str, dict[str, Any]]:
        try:
            flow = self._app().initiate_auth_code_flow(
                list(scopes), redirect_uri=self._redirect_uri, login_hint=login_hint or None, response_mode="query"
            )
        except Exception:  # noqa: BLE001 - metadata discovery: unreachable or misconfigured; the reason alone is kept
            log.warning("entra_sign_in_begin_failed")
            raise EntraSignInError("unreachable") from None
        if "auth_uri" not in flow:
            raise EntraSignInError("app_misconfigured")
        return flow["auth_uri"], dict(flow)

    def finish(self, flow: Mapping[str, Any], params: Mapping[str, str]) -> EntraSignIn:
        cache = msal.SerializableTokenCache()
        try:
            result = self._app(cache).acquire_token_by_auth_code_flow(dict(flow), dict(params))
        except ValueError:  # MSAL: state does not match the flow, or the flow is malformed
            raise EntraSignInError("state_mismatch") from None
        except Exception:  # noqa: BLE001
            log.warning("entra_sign_in_finish_failed")
            raise EntraSignInError("unreachable") from None
        if "error" in result:
            raise EntraSignInError(_SIGN_IN_REASONS.get(str(result.get("error")), "failed"))
        claims = result.get("id_token_claims") or {}
        tenant_id, object_id = claims.get("tid"), claims.get("oid")
        if not tenant_id or not object_id:
            raise EntraSignInError("no_identity")
        if not result.get("refresh_token"):  # offline_access was not granted: the worker could not act later
            raise EntraSignInError("no_refresh_token")
        return EntraSignIn(str(tenant_id), str(object_id), tuple(str(result.get("scope", "")).split()), cache.serialize())

    # -- later, for every operation ---------------------------------------------------------------------------------
    def refresh(self, state: str, scopes: Sequence[str]) -> EntraAccessToken:
        cache = msal.SerializableTokenCache()
        try:
            cache.deserialize(state)
        except Exception:  # noqa: BLE001 - not what was stored by finish(): cannot be used
            raise EntraSignInError("unreadable", reauthenticate=True) from None
        try:
            app = self._app(cache)
            accounts = app.get_accounts()
            if len(accounts) != 1:
                raise EntraSignInError("no_account", reauthenticate=True)
            result = app.acquire_token_silent_with_error(list(scopes), account=accounts[0])
        except EntraSignInError:
            raise
        except Exception:  # noqa: BLE001 - the token endpoint could not be reached: try again later, keep the sign-in
            log.warning("entra_token_refresh_unreachable")
            raise EntraSignInError("unreachable") from None
        if not result:  # no refresh token left in the cache
            raise EntraSignInError("no_refresh_token", reauthenticate=True)
        if "access_token" not in result:
            error = str(result.get("error"))
            log.info("entra_token_refresh_refused", extra={"oauth_error": error})
            raise EntraSignInError(_SIGN_IN_REASONS.get(error, "failed"), reauthenticate=error in _REAUTHENTICATE)
        expires_at = time.time() + float(result.get("expires_in") or 0)
        return EntraAccessToken(result["access_token"], expires_at, cache.serialize() if cache.has_state_changed else None)


def entra_client_from_settings(settings: Settings) -> MsalEntraClient | None:
    """None when Microsoft sign-in for integrations is not configured (ENTRA_INTEGRATION_CLIENT_ID empty)."""
    if not settings.integration_sign_in_configured:
        return None
    credential: str | dict[str, str]
    if settings.entra_integration_cert_path.strip():
        with open(settings.entra_integration_cert_path.strip(), encoding="utf-8") as pem:
            credential = {"private_key": pem.read(), "thumbprint": settings.entra_integration_cert_thumbprint.strip()}
    else:
        credential = settings.entra_integration_client_secret.get_secret_value().strip()
    tenant = sorted(settings.tenants)[0]
    return MsalEntraClient(
        client_id=settings.entra_integration_client_id.strip(),
        client_credential=credential,
        authority=f"https://login.microsoftonline.com/{tenant}",
        redirect_uri=settings.integration_oauth_redirect_uri_effective,
    )
