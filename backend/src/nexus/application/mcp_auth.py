"""Authorisation for MCP connections with a fixed credential (none, bearer token, headers, basic). Where the credential is
stored is the caller's concern; an expiring scheme (OAuth) is another implementation of the same port."""

from collections.abc import Mapping
from uuid import UUID

from nexus.application.ports import DelegatedAccessTokens
from nexus.domain.integrations import DelegatedCredential, McpConnection, authentication_headers


class FixedCredentialAuth:
    """Implements McpAuthProvider for ONE connection: it refuses to authorise any other."""

    def __init__(
        self,
        connection_id: str,
        auth_type: str,
        *,
        token: str | None = None,
        headers: Mapping[str, str] | None = None,
        username: str | None = None,
    ) -> None:
        self._connection_id, self._type = connection_id, auth_type
        self._headers = authentication_headers(auth_type, token=token, headers=headers, username=username)

    def __repr__(self) -> str:  # never the credential
        return f"FixedCredentialAuth(type={self._type!r})"

    async def request_headers(self, connection: McpConnection, principal_id: UUID) -> Mapping[str, str]:
        if connection.id != self._connection_id:
            raise ValueError("this credential belongs to another MCP connection")
        return dict(self._headers)


class DelegatedTokenAuth:
    """Implements McpAuthProvider with a person's delegated sign-in (Microsoft Entra ID) for ONE connection. The access token is
    asked for before every operation, so it is refreshed in time; it is never kept here."""

    def __init__(self, connection_id: str, credential: DelegatedCredential, tokens: DelegatedAccessTokens) -> None:
        self._connection_id, self._credential, self._tokens = connection_id, credential, tokens

    def __repr__(self) -> str:  # never the credential
        return "DelegatedTokenAuth(type='entra')"

    async def request_headers(self, connection: McpConnection, principal_id: UUID) -> Mapping[str, str]:
        if connection.id != self._connection_id:
            raise ValueError("this credential belongs to another MCP connection")
        return {"Authorization": f"Bearer {await self._tokens.access_token(self._credential)}"}
