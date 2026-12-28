"""Stored MCP state shared by the management API and the runtime: credentials, and what decides whether a catalogue tool can
run. A credential belongs to one user and is read only for that user. Queries carry project_id (except destroying what a person
who leaves the platform stored). A credential value leaves this module only as request headers of one connection."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.mcp_auth import DelegatedTokenAuth, FixedCredentialAuth
from nexus.application.ports import (
    CredentialCipher,
    DelegatedAccessTokens,
    McpAuthorizationRequiredError,
    McpAuthProvider,
)
from nexus.domain.integrations import AUTH_ENTRA, AUTH_NONE, DelegatedCredential, McpToolDefinition
from nexus.domain.mcp_lifecycle import (
    SCOPE_USER,
    CredentialState,
    ReviewState,
    ToolFacts,
    ToolStatus,
    Unusable,
    credential_payload,
    shared_unusable_reason,
    tool_status,
    unusable_reason,
    url_origin,
)

# Used with an alias `c` of mcp_credentials.
CREDENTIAL_STATE_SQL = "case when c.expires_at <= now() then 'expired' else c.state end"


def credential_context(credential_id: UUID, url: str) -> str:
    """Associated data of the ciphertext: it decrypts only in its own row and only for the server origin it was entered for."""
    return f"mcp_credential:{credential_id}:{url_origin(url)}"


@dataclass(frozen=True)
class StoredCredential:
    id: UUID
    generation: int
    state: str
    key_id: str | None
    ciphertext: bytes | None


def authorization(
    cipher: CredentialCipher,
    *,
    connection_id: str,
    auth_type: str,
    url: str,
    credential: StoredCredential | None,
    usable: Sequence[str] = (CredentialState.ACTIVE,),
    tokens: DelegatedAccessTokens | None = None,  # for a Microsoft sign-in; None = such connections cannot be used here
    oauth_scopes: Sequence[str] | None = None,
) -> McpAuthProvider:
    """Authorisation for one connection from what is stored. Raises McpAuthorizationRequiredError without a usable credential."""
    if auth_type == AUTH_NONE:
        return FixedCredentialAuth(connection_id, auth_type)
    if credential is None or credential.ciphertext is None or credential.key_id is None or credential.state not in usable:
        raise McpAuthorizationRequiredError("you have no usable credential for this MCP connection: connect your account")
    if auth_type == AUTH_ENTRA and tokens is None:
        raise McpAuthorizationRequiredError("Microsoft sign-in is not configured in this deployment")
    value = json.loads(cipher.decrypt(credential.key_id, credential.ciphertext, context=credential_context(credential.id, url)))
    if auth_type == AUTH_ENTRA and tokens is not None:
        delegated = DelegatedCredential(credential.id, credential.generation, url, tuple(oauth_scopes or ()), value["state"])
        return DelegatedTokenAuth(connection_id, delegated, tokens)
    return FixedCredentialAuth(
        connection_id, auth_type, token=value.get("token"), headers=value.get("headers"), username=value.get("username")
    )


async def store_credential(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    *,
    user_id: UUID,
    project_id: UUID,
    server_id: UUID,
    auth_type: str,
    url: str,
    token: str | None,
    headers: Mapping[str, str] | None,
    username: str | None = None,
) -> None:
    """Creates or replaces one user's own credential of a connection, on that user's request only. The caller holds the
    connection row lock."""
    payload = credential_payload(auth_type, token=token, headers=headers, username=username)
    existing = (
        await conn.execute(
            text(
                "select id from mcp_credentials where server_id = :s and project_id = :p and scope = :sc and user_id = :u "
                "for update"
            ),
            {"s": server_id, "p": project_id, "sc": SCOPE_USER, "u": user_id},
        )
    ).scalar_one_or_none()
    credential_id = existing or uuid4()
    key_id, blob = cipher.encrypt(payload, context=credential_context(credential_id, url))  # no cipher = nothing stored
    values = {"i": credential_id, "p": project_id, "s": server_id, "sc": SCOPE_USER, "k": auth_type, "u": user_id}
    if existing is None:
        await conn.execute(
            text(
                "insert into mcp_credentials (id, project_id, server_id, scope, user_id, kind, encryption_key_id, ciphertext, "
                "created_by, updated_by) values (:i, :p, :s, :sc, :u, :k, :key, :blob, :u, :u)"
            ),
            {**values, "key": key_id, "blob": blob},
        )
        return
    await conn.execute(
        text(
            "update mcp_credentials set kind = :k, encryption_key_id = :key, ciphertext = :blob, state = 'active', "
            "expires_at = null, generation = generation + 1, row_version = row_version + 1, updated_by = :u where id = :i"
        ),
        {"i": credential_id, "k": auth_type, "key": key_id, "blob": blob, "u": user_id},
    )


async def store_delegated_credential(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    *,
    user_id: UUID,
    project_id: UUID,
    server_id: UUID,
    url: str,
    state: str,
    granted_scopes: Sequence[str],
) -> None:
    """Creates or replaces one user's own Microsoft sign-in of a connection, after that user signed in. The caller holds the
    connection row lock. The library state (refresh token included) is stored encrypted only."""
    existing = (
        await conn.execute(
            text(
                "select id from mcp_credentials where server_id = :s and project_id = :p and scope = :sc and user_id = :u "
                "for update"
            ),
            {"s": server_id, "p": project_id, "sc": SCOPE_USER, "u": user_id},
        )
    ).scalar_one_or_none()
    credential_id = existing or uuid4()
    key_id, blob = cipher.encrypt(json.dumps({"state": state}), context=credential_context(credential_id, url))
    values = {
        "i": credential_id,
        "p": project_id,
        "s": server_id,
        "sc": SCOPE_USER,
        "k": AUTH_ENTRA,
        "u": user_id,
        "key": key_id,
        "blob": blob,
        "g": list(granted_scopes),
    }
    if existing is None:
        await conn.execute(
            text(
                "insert into mcp_credentials (id, project_id, server_id, scope, user_id, kind, encryption_key_id, ciphertext, "
                "granted_scopes, created_by, updated_by) values (:i, :p, :s, :sc, :u, :k, :key, :blob, :g, :u, :u)"
            ),
            values,
        )
        return
    await conn.execute(
        text(
            "update mcp_credentials set kind = :k, encryption_key_id = :key, ciphertext = :blob, granted_scopes = :g, "
            "state = 'active', expires_at = null, generation = generation + 1, row_version = row_version + 1, updated_by = :u "
            "where id = :i"
        ),
        values,
    )


async def refresh_delegated_state(
    conn: AsyncConnection, cipher: CredentialCipher, *, credential: DelegatedCredential, state: str
) -> bool:
    """Keeps a refreshed sign-in (a renewed refresh token) for the same stored value. The generation is NOT raised: it is the
    same sign-in. Nothing is written if the person signed in again or the value was removed meanwhile."""
    key_id, blob = cipher.encrypt(json.dumps({"state": state}), context=credential_context(credential.id, credential.url))
    result = await conn.execute(
        text(
            "update mcp_credentials set encryption_key_id = :key, ciphertext = :blob "
            "where id = :i and generation = :g and state = 'active' and ciphertext is not null"
        ),
        {"key": key_id, "blob": blob, "i": credential.id, "g": credential.generation},
    )
    return bool(result.rowcount)


_DESTROY = (
    "update mcp_credentials set ciphertext = null, encryption_key_id = null, state = 'revoked', "
    "generation = generation + 1, row_version = row_version + 1, updated_by = :a where ciphertext is not null"
)


async def destroy_credentials(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID, user_id: UUID | None = None
) -> int:
    """Removes stored values of one connection: one user's, or with no `user_id` everything stored for it. The rows stay as
    history. Returns how many held a value."""
    statement = text(f"{_DESTROY} and server_id = :s and project_id = :p and (cast(:u as uuid) is null or user_id = :u)")
    return (await conn.execute(statement, {"a": actor, "s": server_id, "p": project_id, "u": user_id})).rowcount


async def destroy_user_credentials(conn: AsyncConnection, *, actor: UUID, user_id: UUID, project_id: UUID | None) -> int:
    """A person left a project, or (no `project_id`) may no longer use the platform: what they stored there is destroyed."""
    statement = text(f"{_DESTROY} and user_id = :u and (cast(:p as uuid) is null or project_id = :p)")
    return (await conn.execute(statement, {"a": actor, "u": user_id, "p": project_id})).rowcount


async def others_hold_credentials(conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID) -> bool:
    """Someone other than `actor` has a credential stored that this connection would send."""
    statement = text(
        "select 1 from mcp_credentials where server_id = :s and project_id = :p and scope = :sc and user_id <> :a "
        "and ciphertext is not null limit 1"
    )
    values = {"s": server_id, "p": project_id, "sc": SCOPE_USER, "a": actor}
    return (await conn.execute(statement, values)).first() is not None


async def require_reauthentication(conn: AsyncConnection, *, credential_id: UUID, generation: int) -> None:
    """The server refused this credential. A value stored since (a higher generation) is not touched."""
    await conn.execute(
        text(
            "update mcp_credentials set state = 'reauth_required', row_version = row_version + 1 "
            "where id = :i and generation = :g and state = 'active'"
        ),
        {"i": credential_id, "g": generation},
    )


async def reencrypt_credentials(conn: AsyncConnection, cipher: CredentialCipher) -> int:
    """Key rotation: seal every stored MCP credential with the active key."""
    rows = (
        await conn.execute(
            text(
                "select c.id, c.encryption_key_id, c.ciphertext, s.url from mcp_credentials c "
                "join mcp_servers s on s.id = c.server_id where c.ciphertext is not null and c.encryption_key_id <> :k "
                "for update of c"
            ),
            {"k": cipher.active_key_id},
        )
    ).all()
    for credential_id, key_id, blob, url in rows:
        context = credential_context(credential_id, url)
        new_key, sealed = cipher.encrypt(cipher.decrypt(key_id, blob, context=context), context=context)
        await conn.execute(
            text("update mcp_credentials set ciphertext = :c, encryption_key_id = :k where id = :i"),
            {"c": sealed, "k": new_key, "i": credential_id},
        )
    return len(rows)


# -- executable MCP tools ------------------------------------------------------------------------------------------------
_TOOL_STATE = text(f"""
    select t.id as tool_id, t.name as tool_name, t.enabled as tool_enabled, t.requires_approval, t.is_idempotent,
           t.max_retries, t.retry_base_delay_seconds, t.timeout_seconds as tool_timeout, ct.id as catalog_tool_id, ct.present,
           ct.rejection_reason, ct.current_fingerprint, ct.meaning_changed_at, cur.review_state as current_review,
           pin.id as definition_id, pin.review_state as pinned_review, pin.fingerprint as pinned_fingerprint,
           pin.name as remote_name,
           pin.description, pin.input_schema, pin.output_schema, pin.annotations,
           s.id as server_id, s.name as server_name, s.url, s.auth_type, s.oauth_scopes, s.state as server_state,
           s.enabled as server_enabled,
           s.timeout_seconds as server_timeout, c.id as credential_id, c.generation as credential_generation,
           c.encryption_key_id, c.ciphertext, {CREDENTIAL_STATE_SQL} as credential_state
    from tools t
    join mcp_catalog_tools ct on ct.id = t.mcp_catalog_tool_id and ct.project_id = t.project_id
    join mcp_tool_definitions pin on pin.id = t.mcp_definition_id and pin.project_id = t.project_id
    join mcp_servers s on s.id = ct.server_id and s.project_id = t.project_id
    left join mcp_tool_definitions cur on cur.catalog_tool_id = ct.id and cur.fingerprint = ct.current_fingerprint
    left join mcp_credentials c on c.server_id = s.id and c.project_id = t.project_id and c.scope = 'user'
        and c.user_id = :u
    where t.project_id = :p and t.id = any(:ids) and t.deleted_at is null""")  # noqa: S608 (constant fragment)


@dataclass(frozen=True)
class McpToolState:
    """One executable MCP tool with everything that decides whether one user may run it now."""

    row: Mapping[str, Any]

    @property
    def status(self) -> ToolStatus:
        r = self.row
        return tool_status(
            ToolFacts(
                r["present"],
                r["rejection_reason"],
                r["current_fingerprint"],
                r["current_review"],
                r["pinned_fingerprint"],
                r["tool_enabled"],
            )
        )

    @property
    def unusable(self) -> Unusable | None:
        """Why the user the state was read for cannot run it; None = they can."""
        r = self.row
        if r["pinned_review"] != ReviewState.APPROVED:
            return Unusable.DEFINITION_NOT_APPROVED
        return unusable_reason(
            enabled=r["server_enabled"],
            state=r["server_state"],
            auth_type=r["auth_type"],
            credential_state=r["credential_state"],
            status=self.status,
        )

    @property
    def unusable_for_everyone(self) -> Unusable | None:
        """Why no user could run it, whatever account they connected."""
        r = self.row
        if r["pinned_review"] != ReviewState.APPROVED:
            return Unusable.DEFINITION_NOT_APPROVED
        return shared_unusable_reason(enabled=r["server_enabled"], state=r["server_state"], status=self.status)

    @property
    def approved(self) -> McpToolDefinition:
        """Exactly what was stored from discovery: the fingerprint is never recomputed from the cleaned text."""
        r = self.row
        return McpToolDefinition(
            r["remote_name"],
            r["description"],
            r["input_schema"],
            r["output_schema"],
            r["annotations"],
            r["pinned_fingerprint"],
        )

    @property
    def credential(self) -> StoredCredential | None:
        r = self.row
        if r["credential_id"] is None:
            return None
        return StoredCredential(
            r["credential_id"], r["credential_generation"], r["credential_state"], r["encryption_key_id"], r["ciphertext"]
        )


async def tool_states(
    conn: AsyncConnection, project_id: UUID, tool_ids: Sequence[UUID], user_id: UUID | None
) -> dict[UUID, McpToolState]:
    """As `user_id` finds the tools: only their own credential is read. None = nobody's."""
    if not tool_ids:
        return {}
    values = {"p": project_id, "ids": list(tool_ids), "u": user_id}
    rows = (await conn.execute(_TOOL_STATE, values)).mappings().all()
    return {r["tool_id"]: McpToolState(dict(r)) for r in rows}


# -- calls that act with a person's own account --------------------------------------------------------------------------
# the project's tools whose calls are made with the credential of the person who started the run
_PERSONAL_TOOLS = """
    from tools t
    join mcp_catalog_tools ct on ct.id = t.mcp_catalog_tool_id and ct.project_id = t.project_id
    join mcp_servers s on s.id = ct.server_id and s.project_id = t.project_id and s.auth_type <> :none
    where t.project_id = :p and t.deleted_at is null"""


async def personal_tool_names(conn: AsyncConnection, project_id: UUID, names: Sequence[str]) -> frozenset[str]:
    """Which of these tool names (returned as given) are tools whose calls act with the starter's own account."""
    if not names:
        return frozenset()
    statement = text(f"select lower(t.name) {_PERSONAL_TOOLS} and lower(t.name) = any(:names)")  # noqa: S608 (constant)
    values = {"p": project_id, "none": AUTH_NONE, "names": sorted({name.lower() for name in names})}
    found = set((await conn.execute(statement, values)).scalars())
    return frozenset(name for name in names if name.lower() in found)


async def run_uses_personal_account(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> bool:
    """The run can act with its starter's own account: one of its agents holds such a tool now, or it has called one."""
    held = f"""
        select 1 from runs r
        join agent_tools at on at.project_id = r.project_id
            and jsonb_exists(r.config_snapshot->'agents', cast(at.agent_id as text))
        where r.id = :r and r.project_id = :p and at.tool_id in (select t.id {_PERSONAL_TOOLS})"""  # noqa: S608
    called = """
        select 1 from tool_invocations ti
        join mcp_tool_definitions d on d.id = ti.mcp_definition_id and d.project_id = ti.project_id
        join mcp_catalog_tools ct on ct.id = d.catalog_tool_id and ct.project_id = ti.project_id
        join mcp_servers s on s.id = ct.server_id and s.project_id = ti.project_id and s.auth_type <> :none
        where ti.run_id = :r and ti.project_id = :p"""
    statement = text(f"select exists ({held}) or exists ({called})")  # noqa: S608 (constant fragments)
    return bool((await conn.execute(statement, {"r": run_id, "p": project_id, "none": AUTH_NONE})).scalar())
