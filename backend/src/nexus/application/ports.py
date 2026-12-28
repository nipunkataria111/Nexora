"""Ports (Protocols) at real seams only."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from nexus.core.errors import DomainError
from nexus.domain.integrations import (
    DelegatedCredential,
    McpCallResult,
    McpConnection,
    McpDiscovery,
    McpToolDefinition,
)


class SecretNotFoundError(DomainError):
    code = "secret.not_found"
    status_hint = 404


class SecretStoreError(DomainError):
    code = "secret.store_unavailable"
    status_hint = 503


class SecretStore(Protocol):
    """Write-through secret storage (system secrets and project tool secrets). Values never go to PostgreSQL, logs, journal or
    API responses. LLM provider credentials do NOT use this: they are encrypted into PostgreSQL by a CredentialCipher."""

    async def put(self, name: str, value: str) -> None: ...
    async def get(self, name: str) -> str: ...
    async def delete(self, name: str) -> None: ...


class CredentialEncryptionUnavailableError(DomainError):
    code = "credential.encryption_unavailable"
    status_hint = 503


class CredentialDecryptionError(DomainError):
    code = "credential.unreadable"
    status_hint = 503


class CredentialCipher(Protocol):
    """Authenticated encryption of credentials persisted in PostgreSQL. `context` is bound into the ciphertext (associated data):
    the ciphertext of one row does not decrypt as another row's."""

    @property
    def active_key_id(self) -> str: ...
    def encrypt(self, plaintext: str, *, context: str) -> tuple[str, bytes]: ...
    def decrypt(self, key_id: str, blob: bytes, *, context: str) -> str: ...


class McpAuthorizationRequiredError(DomainError):
    code = "mcp.authorization_required"
    status_hint = 409


class McpGatewayError(DomainError):
    """An MCP server could not be used. The code is stable and safe to show; nothing the server said is carried."""

    status_hint = 502

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or f"the MCP server could not be used ({code})")
        self.code = code


class McpUnavailableError(DomainError):
    """This process was started without an MCP gateway (see nexus.composition)."""

    code = "mcp.gateway_unavailable"
    status_hint = 503


class McpAuthProvider(Protocol):
    """The request headers that authorise ONE connection for ONE acting principal. Asked once per gateway operation, before
    anything is sent, so a scheme with expiring credentials (OAuth) refreshes here: a call is never re-sent after a refusal.
    Raises McpAuthorizationRequiredError when there is no usable credential."""

    async def request_headers(self, connection: McpConnection, principal_id: UUID) -> Mapping[str, str]: ...


class DelegatedAccessTokens(Protocol):
    """Access tokens from one person's stored delegated sign-in (Microsoft Entra ID), refreshed when needed. Never logs or
    returns anything but the access token. Raises McpAuthorizationRequiredError when no token can be had now; a sign-in the
    identity provider refuses is then also marked for re-authentication, a provider that cannot be reached leaves it as it is."""

    async def access_token(self, credential: DelegatedCredential) -> str: ...


# -- Microsoft Entra ID delegated sign-in (an infrastructure adapter implements EntraClient) --------------------------------
@dataclass(frozen=True)
class EntraSignIn:
    """A completed sign-in. `state` is what the sign-in library keeps (the refresh token included): stored encrypted only."""

    tenant_id: str
    object_id: str  # the signed-in account (oid): must be the person who started the sign-in
    scopes: tuple[str, ...]  # what was granted
    state: str = field(repr=False)


@dataclass(frozen=True)
class EntraAccessToken:
    token: str = field(repr=False)
    expires_at: float  # epoch seconds
    state: str | None = field(default=None, repr=False)  # the library's state after a refresh, when it changed


class EntraSignInError(DomainError):
    """A sign-in or refresh failed. `reason` is a stable code, safe to show; nothing the identity provider said is carried.
    `reauthenticate`: the stored sign-in can no longer be used (expired, revoked, account disabled, new policy)."""

    code = "entra.sign_in_failed"
    status_hint = 502

    def __init__(self, reason: str, *, reauthenticate: bool = False) -> None:
        super().__init__(f"the Microsoft sign-in failed ({reason})")
        self.reason, self.reauthenticate = reason, reauthenticate


class EntraClient(Protocol):
    """The identity provider, as the application needs it. Blocking calls: run them off the event loop."""

    def begin(self, scopes: Sequence[str], *, login_hint: str | None) -> tuple[str, dict[str, Any]]:
        """The address to send the person to, and the flow (PKCE verifier, state, nonce) to keep until they come back."""
        ...

    def finish(self, flow: Mapping[str, Any], params: Mapping[str, str]) -> EntraSignIn: ...

    def refresh(self, state: str, scopes: Sequence[str]) -> EntraAccessToken: ...


class McpGateway(Protocol):
    """MCP as the application sees it. Each operation uses its own session."""

    async def discover(self, connection: McpConnection, auth: McpAuthProvider, principal_id: UUID) -> McpDiscovery:
        """The complete tool list, or McpGatewayError: never a partial one."""
        ...

    async def call(
        self,
        connection: McpConnection,
        auth: McpAuthProvider,
        principal_id: UUID,
        approved: McpToolDefinition,
        arguments: Mapping[str, Any],
    ) -> McpCallResult:
        """Sends at most ONE call, and only if the server still declares exactly the approved definition. Never retries.
        A cancellation propagates: the caller then does not know whether the call ran."""
        ...
