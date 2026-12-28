"""Sign in with Microsoft" for MCP integrations (authentication type `entra`).

    start   (the person, authenticated)  ->  Microsoft sign-in page  ->  callback (the browser, unauthenticated)  ->  web app

* A sign-in is bound to the person who started it, server-side: the `state` sent to Microsoft is random, only its SHA-256 is
  stored, the flow (PKCE verifier, nonce) is encrypted, and it can be completed ONCE, within ten minutes.
* The account that signed in must be the person's own Entra identity (tenant + object id from `user_identities`): nobody can
  attach someone else's Microsoft account, nor have theirs attached to someone else's NEXORA account.
* What the sign-in library keeps (refresh token included) is stored encrypted like every credential. Access tokens live in
  process memory only, until five minutes before they expire. A refreshed sign-in is written back for the same stored value.
* A refresh Microsoft refuses (expired, revoked, account disabled, new policy) marks the credential for re-authentication,
  which the screens show as "Reconnect". One that cannot reach Microsoft leaves everything as it is.

The identity provider is only reached through the EntraClient port, never while a database transaction is open."""

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import audit_service, mcp_store, project_guard
from nexus.application.ports import (
    CredentialCipher,
    EntraClient,
    EntraSignInError,
    McpAuthorizationRequiredError,
)
from nexus.core.errors import NotFoundError, PermissionRequiredError, ValidationFailedError
from nexus.domain.integrations import AUTH_ENTRA, DelegatedCredential
from nexus.domain.mcp_lifecycle import url_origin

log = logging.getLogger("nexus.entra_sign_in")

FLOW_SECONDS = 600  # a started sign-in must be completed within this time
TOKEN_REUSE_MARGIN_SECONDS = 300  # an access token is not used when it expires sooner than this
WRITE_BACK_LOCK_TIMEOUT = "2s"  # keeping a refreshed sign-in never waits long for a row someone else holds


def _flow_id(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _flow_context(flow_id: str) -> str:
    return f"mcp_oauth_flow:{flow_id}"


_ACTIVE_MEMBER = text(
    "select 1 from project_memberships m join users u on u.id = m.user_id "
    "where m.project_id = :p and m.user_id = :u and m.status = 'active' and u.status = 'approved'"
)


_ENTRA_SERVER = (
    "select id, url, auth_type, oauth_scopes from mcp_servers where id = :i and project_id = :p and deleted_at is null"
)


async def _entra_server(conn: AsyncConnection, project_id: UUID, server_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    statement = text(f"{_ENTRA_SERVER} for update") if lock else text(_ENTRA_SERVER)
    row = (await conn.execute(statement, {"i": server_id, "p": project_id})).mappings().first()
    if row is None:
        raise NotFoundError("not found")
    return dict(row)


# -- starting a sign-in -----------------------------------------------------------------------------------------------------
async def start_sign_in(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    client: EntraClient,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    login_hint: str | None = None,
) -> str:
    """The Microsoft address to send the acting person to. Only for their own account, on a connection that uses `entra`."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _entra_server(conn, project_id, server_id)
    if server["auth_type"] != AUTH_ENTRA or not server["oauth_scopes"]:
        raise ValidationFailedError("this integration does not use a Microsoft sign-in")
    if (await conn.execute(_ACTIVE_MEMBER, {"p": project_id, "u": actor})).first() is None:
        raise PermissionRequiredError("only an active member of the project can connect an account")
    await conn.commit()  # nothing is held while the identity provider is asked

    authorization_url, flow = await asyncio.to_thread(client.begin, list(server["oauth_scopes"]), login_hint=login_hint)
    flow_id = _flow_id(str(flow["state"]))
    sealed = json.dumps({"flow": flow, "url": server["url"], "scopes": list(server["oauth_scopes"])})
    key_id, blob = cipher.encrypt(sealed, context=_flow_context(flow_id))
    await conn.execute(text("delete from mcp_oauth_flows where expires_at < now() - interval '1 hour'"))  # housekeeping
    await conn.execute(
        text(
            "insert into mcp_oauth_flows (id, project_id, server_id, user_id, encryption_key_id, ciphertext, expires_at) "
            "values (:i, :p, :s, :u, :k, :c, now() + make_interval(secs => :ttl))"
        ),
        {"i": flow_id, "p": project_id, "s": server_id, "u": actor, "k": key_id, "c": blob, "ttl": FLOW_SECONDS},
    )
    await conn.commit()
    return authorization_url


# -- completing it (the browser returns from Microsoft) ---------------------------------------------------------------------
@dataclass(frozen=True)
class SignInOutcome:
    """Where the browser goes next. `reason` is None after success, else a stable code safe to show."""

    project_id: UUID | None
    server_id: UUID | None
    reason: str | None = None


async def finish_sign_in(
    conn: AsyncConnection, cipher: CredentialCipher, client: EntraClient, *, params: Mapping[str, str]
) -> SignInOutcome:
    """Never raises for what the browser or Microsoft sent: every failure is an outcome with a reason."""
    state = params.get("state") or ""
    if not state or len(state) > 512:
        return SignInOutcome(None, None, "invalid_request")
    flow_id = _flow_id(state)
    row = (
        (
            await conn.execute(
                text(
                    "update mcp_oauth_flows set used_at = now() "
                    "where id = :i and used_at is null and expires_at > now() "
                    "returning project_id, server_id, user_id, encryption_key_id, ciphertext"
                ),
                {"i": flow_id},
            )
        )
        .mappings()
        .first()
    )
    await conn.commit()  # used, whatever happens next: a sign-in is never completed twice
    if row is None:
        return SignInOutcome(None, None, "expired")
    project_id, server_id, user_id = row["project_id"], row["server_id"], row["user_id"]

    async def failed(reason: str) -> SignInOutcome:
        await _audit(conn, user_id, project_id, server_id, "failure", {"error_code": f"entra.{reason}"})
        await conn.commit()
        return SignInOutcome(project_id, server_id, reason)

    if params.get("error"):  # the person declined, or Microsoft refused: its description is not kept
        return await failed("denied" if params.get("error") == "access_denied" else "provider_error")
    sealed = json.loads(cipher.decrypt(row["encryption_key_id"], bytes(row["ciphertext"]), context=_flow_context(flow_id)))
    try:
        signed_in = await asyncio.to_thread(client.finish, sealed["flow"], dict(params))
    except EntraSignInError as e:
        return await failed(e.reason)

    own = text("select 1 from user_identities where user_id = :u and tenant_id = :t and subject = :o")
    if (await conn.execute(own, {"u": user_id, "t": signed_in.tenant_id, "o": signed_in.object_id})).first() is None:
        return await failed("wrong_account")
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    try:
        server = await _entra_server(conn, project_id, server_id, lock=True)
    except NotFoundError:
        return await failed("integration_changed")
    changed = (
        server["auth_type"] != AUTH_ENTRA
        or url_origin(server["url"]) != url_origin(sealed["url"])
        or list(server["oauth_scopes"] or []) != sealed["scopes"]
    )
    if changed:  # the sign-in was for what the connection was when it started
        return await failed("integration_changed")
    if (await conn.execute(text(f"{_ACTIVE_MEMBER.text} for share of u"), {"p": project_id, "u": user_id})).first() is None:
        return await failed("not_a_member")
    await mcp_store.store_delegated_credential(
        conn,
        cipher,
        user_id=user_id,
        project_id=project_id,
        server_id=server_id,
        url=server["url"],
        state=signed_in.state,
        granted_scopes=signed_in.scopes,
    )
    await _audit(conn, user_id, project_id, server_id, "success", {"method": AUTH_ENTRA})
    await conn.commit()
    return SignInOutcome(project_id, server_id)


async def _audit(
    conn: AsyncConnection, actor: UUID, project_id: UUID, server_id: UUID, outcome: str, details: dict[str, Any]
) -> None:
    await audit_service.record(
        conn,
        actor=actor,
        action="integration.credential_set",
        target_type="integration",
        target_id=str(server_id),
        project_id=project_id,
        outcome=outcome,
        request_id=None,
        details=details,
    )


# -- access tokens for every operation ------------------------------------------------------------------------------------
class EntraAccessTokens:
    """Implements DelegatedAccessTokens. One per process (API and worker): it holds access tokens in memory only."""

    def __init__(self, engine: AsyncEngine, cipher: CredentialCipher, client: EntraClient, *, clock: Any = time.time) -> None:
        self._engine, self._cipher, self._client, self._clock = engine, cipher, client, clock
        self._tokens: dict[tuple[Any, int, tuple[str, ...]], tuple[str, float]] = {}
        self._locks: dict[tuple[Any, int, tuple[str, ...]], asyncio.Lock] = {}

    def __repr__(self) -> str:
        return f"EntraAccessTokens(cached={len(self._tokens)})"

    def _fresh(self, key: tuple[Any, int, tuple[str, ...]]) -> str | None:
        hit = self._tokens.get(key)
        if hit and hit[1] - TOKEN_REUSE_MARGIN_SECONDS > self._clock():
            return hit[0]
        return None

    async def access_token(self, credential: DelegatedCredential) -> str:
        if not credential.scopes:
            raise McpAuthorizationRequiredError("the integration has no Microsoft scopes: an administrator must set them")
        key = (credential.id, credential.generation, credential.scopes)
        if token := self._fresh(key):
            return token
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:  # one refresh per sign-in at a time in this process
            if token := self._fresh(key):
                return token
            try:
                result = await asyncio.to_thread(self._client.refresh, credential.sealed_state, list(credential.scopes))
            except EntraSignInError as e:
                if e.reauthenticate:
                    await self._require_reauthentication(credential)
                    raise McpAuthorizationRequiredError(
                        "your Microsoft sign-in for this integration has expired or was revoked: reconnect your account"
                    ) from None
                raise McpAuthorizationRequiredError(
                    "Microsoft could not be reached to renew your sign-in; try again shortly"
                ) from None
            if result.state is not None:
                await self._keep(credential, result.state)
            self._forget_expired()
            self._tokens[key] = (result.token, result.expires_at)
            return result.token

    def _forget_expired(self) -> None:
        now = self._clock()
        for key in [k for k, (_, expires_at) in self._tokens.items() if expires_at <= now]:
            self._tokens.pop(key, None)
            lock = self._locks.get(key)
            if lock is not None and not lock.locked():
                self._locks.pop(key, None)

    async def _keep(self, credential: DelegatedCredential, state: str) -> None:
        """Best effort: without it the stored sign-in only renews less often. Never fails the operation."""
        try:
            async with self._engine.begin() as conn:
                await conn.execute(text(f"set local lock_timeout = '{WRITE_BACK_LOCK_TIMEOUT}'"))
                await mcp_store.refresh_delegated_state(conn, self._cipher, credential=credential, state=state)
        except Exception:  # noqa: BLE001 - logged without values
            log.warning("entra_sign_in_write_back_failed")

    async def _require_reauthentication(self, credential: DelegatedCredential) -> None:
        try:
            async with self._engine.begin() as conn:
                await conn.execute(text(f"set local lock_timeout = '{WRITE_BACK_LOCK_TIMEOUT}'"))
                await mcp_store.require_reauthentication(conn, credential_id=credential.id, generation=credential.generation)
        except Exception:  # noqa: BLE001
            log.warning("entra_sign_in_mark_reauth_failed")
