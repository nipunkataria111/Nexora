"""A project's MCP integrations: connections, each user's own credential, synchronisation and the review of discovered tools.
Rules: nexus.domain.mcp_lifecycle. Every query carries project_id, so another project's connection is simply 'not found'.
The connection and its tools are shared by the project. The credential state shown, and the credential used to reach the
server, are always the acting user's own.

The server is only ever contacted through the McpGateway port, and never while a database transaction is open: an operation
reads what it needs, commits, talks to the server and records the result only if the connection is still the one it read."""

import contextlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, mcp_store, project_guard
from nexus.application.ports import (
    CredentialCipher,
    DelegatedAccessTokens,
    McpAuthorizationRequiredError,
    McpGateway,
    McpGatewayError,
)
from nexus.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionRequiredError,
    PreconditionFailedError,
    ValidationFailedError,
)
from nexus.domain.hitl import ASK_HUMAN_NAME
from nexus.domain.integrations import AUTH_ENTRA, McpConnection, McpDiscovery, check_oauth_scopes, check_server_url
from nexus.domain.mcp_lifecycle import (
    AUTH_FAILURE,
    KIND_MCP,
    SCOPE_USER,
    CredentialState,
    KnownTool,
    ReviewState,
    ServerState,
    SyncChange,
    SyncStep,
    ToolFacts,
    ToolStatus,
    alias_from_name,
    changed_fields,
    check_alias,
    check_auth_type,
    check_review_policy,
    check_server_name,
    check_server_timeout,
    concerns_only_the_caller,
    connection_problem,
    local_tool_name,
    numbered_alias,
    plan_sync,
    shared_unusable_reason,
    state_after_failure,
    tool_status,
    unusable_reason,
    url_origin,
)
from nexus.infrastructure.egress import EgressPolicy

# a connection with the credential of ONE user (:u); no other user's is ever joined
_SERVERS = f"""
    select s.id, s.project_id, s.name, s.alias, s.url, s.auth_type, s.oauth_scopes, s.enabled, s.timeout_seconds, s.state,
           s.protocol_version, s.last_error, s.last_error_at, s.last_tested_at, s.last_synced_at, s.row_version, s.created_at,
           s.updated_at, c.id as credential_id, c.generation as credential_generation, c.updated_at as credential_updated_at,
           c.encryption_key_id, c.ciphertext, {mcp_store.CREDENTIAL_STATE_SQL} as credential_state
    from mcp_servers s
    left join mcp_credentials c on c.server_id = s.id and c.project_id = s.project_id and c.scope = 'user' and c.user_id = :u
    where s.project_id = :p and s.deleted_at is null"""  # noqa: S608 (constant fragment)

_CATALOG = text("""
    select ct.id as catalog_tool_id, ct.server_id, ct.remote_name, ct.present, ct.last_seen_at, ct.rejection_reason,
           ct.current_fingerprint, to_jsonb(cur) as current, to_jsonb(pin) as approved, t.id as tool_id, t.name as tool_name,
           t.enabled, t.effect, t.requires_approval, t.is_idempotent, t.max_retries, t.retry_base_delay_seconds,
           t.timeout_seconds,
           (select count(*) from agent_tools at join agents a on a.id = at.agent_id
             where at.tool_id = t.id and a.deleted_at is null) as assigned_agents
    from mcp_catalog_tools ct
    left join mcp_tool_definitions cur on cur.catalog_tool_id = ct.id and cur.fingerprint = ct.current_fingerprint
    left join tools t on t.mcp_catalog_tool_id = ct.id and t.deleted_at is null
    left join mcp_tool_definitions pin on pin.id = t.mcp_definition_id
    where ct.project_id = :p and ct.server_id = :s and (cast(:c as uuid) is null or ct.id = :c)
    order by ct.remote_name""")

# what a status needs, without the definitions themselves (for lists of connections)
_STATUS_FACTS = text("""
    select ct.server_id, ct.present, ct.rejection_reason, ct.current_fingerprint, cur.review_state as current_review,
           pin.fingerprint as pinned_fingerprint, coalesce(t.enabled, false) as enabled
    from mcp_catalog_tools ct
    left join mcp_tool_definitions cur on cur.catalog_tool_id = ct.id and cur.fingerprint = ct.current_fingerprint
    left join tools t on t.mcp_catalog_tool_id = ct.id and t.deleted_at is null
    left join mcp_tool_definitions pin on pin.id = t.mcp_definition_id
    where ct.project_id = :p and (cast(:s as uuid) is null or ct.server_id = :s)""")

# Tool names no connection may take: functions every agent can already have.
_RESERVED_TOOL_NAMES = frozenset({ASK_HUMAN_NAME, "load_skill"})


async def _server(
    conn: AsyncConnection, project_id: UUID, server_id: UUID, user_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    statement = text(f"{_SERVERS} and s.id = :i" + (" for update of s" if lock else ""))
    row = (await conn.execute(statement, {"p": project_id, "i": server_id, "u": user_id})).mappings().first()
    if row is None:
        raise NotFoundError("not found")
    return dict(row)


def _facts(entry: Mapping[str, Any]) -> ToolFacts:
    current, approved = entry["current"], entry["approved"]
    return ToolFacts(
        entry["present"],
        entry["rejection_reason"],
        entry["current_fingerprint"],
        current["review_state"] if current else None,
        approved["fingerprint"] if approved else None,
        bool(entry["enabled"]),
    )


async def _catalog_rows(
    conn: AsyncConnection, project_id: UUID, server_id: UUID, catalog_id: UUID | None = None
) -> list[dict[str, Any]]:
    rows = await conn.execute(_CATALOG, {"p": project_id, "s": server_id, "c": catalog_id})
    return [dict(r) for r in rows.mappings().all()]


async def _status_counts(conn: AsyncConnection, project_id: UUID, server_id: UUID | None) -> dict[UUID, Counter[ToolStatus]]:
    counts: dict[UUID, Counter[ToolStatus]] = {}
    for r in (await conn.execute(_STATUS_FACTS, {"p": project_id, "s": server_id})).mappings():
        facts = ToolFacts(
            r["present"],
            r["rejection_reason"],
            r["current_fingerprint"],
            r["current_review"],
            r["pinned_fingerprint"],
            r["enabled"],
        )
        counts.setdefault(r["server_id"], Counter())[tool_status(facts)] += 1
    return counts


def _summary(row: dict[str, Any], counts: Counter[ToolStatus]) -> dict[str, Any]:
    """A connection as the API shows it to one user: never anything of their credential but its state."""
    shown = {k: v for k, v in row.items() if not k.startswith("credential_") and k not in ("encryption_key_id", "ciphertext")}
    credential = None
    if row["credential_id"] is not None:
        credential = {"state": row["credential_state"], "updated_at": row["credential_updated_at"]}
    return shown | {
        "credential_scope": SCOPE_USER,
        "credential": credential,
        "tool_counts": {status.value: counts[status] for status in ToolStatus},
        "problem": connection_problem(
            enabled=row["enabled"], state=row["state"], auth_type=row["auth_type"], credential_state=row["credential_state"]
        ),
    }


async def list_servers(conn: AsyncConnection, project_id: UUID, viewer: UUID) -> list[dict[str, Any]]:
    statement = text(f"{_SERVERS} order by lower(s.name)")
    rows = (await conn.execute(statement, {"p": project_id, "u": viewer})).mappings().all()
    counts = await _status_counts(conn, project_id, None)
    return [_summary(dict(r), counts.get(r["id"], Counter())) for r in rows]


async def get_server(conn: AsyncConnection, project_id: UUID, server_id: UUID, viewer: UUID) -> dict[str, Any]:
    row = await _server(conn, project_id, server_id, viewer)
    return _summary(row, (await _status_counts(conn, project_id, server_id)).get(server_id, Counter()))


async def _audit(
    conn: AsyncConnection,
    action: str,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    request_id: str | None,
    outcome: str = "success",
    details: dict[str, Any] | None = None,
) -> None:
    await audit_service.record(
        conn,
        actor=actor,
        action=f"integration.{action}",
        target_type="integration",
        target_id=str(server_id),
        project_id=project_id,
        outcome=outcome,
        request_id=request_id,
        details=details,
    )


# -- configuration ------------------------------------------------------------------------------------------------------
async def _check_url(egress: EgressPolicy, url: str) -> str:
    check_server_url(url)
    await egress.validate(url)  # SSRF check at save time; repeated at every request
    return url


async def _free_alias(conn: AsyncConnection, project_id: UUID, name: str) -> str:
    taken = set(
        (
            await conn.execute(
                text("select alias from mcp_servers where project_id = :p and deleted_at is null"), {"p": project_id}
            )
        ).scalars()
    )
    base = alias = alias_from_name(name)
    number = 1
    while alias in taken:
        number += 1
        alias = numbered_alias(base, number)
    return alias


def _oauth_scopes(auth_type: str, scopes: Any) -> list[str] | None:
    """What a Microsoft sign-in asks for: required with `entra`, refused with every other type."""
    if auth_type == AUTH_ENTRA:
        return check_oauth_scopes(scopes)
    if scopes:
        raise ValidationFailedError("scopes apply only to a Microsoft sign-in (authentication type 'entra')")
    return None


async def create_server(
    conn: AsyncConnection,
    egress: EgressPolicy,
    *,
    actor: UUID,
    project_id: UUID,
    fields: dict[str, Any],
    max_timeout: float,
    request_id: str | None = None,
) -> UUID:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    name = check_server_name(fields["name"])
    values = {
        "p": project_id,
        "a": actor,
        "name": name,
        "url": await _check_url(egress, fields["url"]),
        "auth": check_auth_type(fields["auth_type"]),
        "scopes": _oauth_scopes(fields["auth_type"], fields.get("oauth_scopes")),
        "enabled": fields["enabled"],
        "timeout": check_server_timeout(fields["timeout_seconds"], max_seconds=max_timeout),
        "alias": check_alias(fields["alias"]) if fields["alias"] else await _free_alias(conn, project_id, name),
    }
    try:
        server_id = (
            await conn.execute(
                text(
                    "insert into mcp_servers (project_id, name, alias, url, auth_type, oauth_scopes, enabled, timeout_seconds, "
                    "created_by, updated_by) values (:p, :name, :alias, :url, :auth, :scopes, :enabled, :timeout, :a, :a) "
                    "returning id"
                ),
                values,
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("an integration with that name or alias already exists in this project") from None
    await _audit(
        conn,
        "create",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={"name": name, "alias": values["alias"], "auth_type": values["auth"]},
    )
    await conn.commit()
    return server_id


async def _deactivate_tools(conn: AsyncConnection, project_id: UUID, server_id: UUID) -> None:
    await conn.execute(
        text(
            "update tools set enabled = false, row_version = row_version + 1 where project_id = :p and enabled "
            "and mcp_catalog_tool_id in (select id from mcp_catalog_tools where server_id = :s)"
        ),
        {"p": project_id, "s": server_id},
    )


async def update_server(
    conn: AsyncConnection,
    egress: EgressPolicy,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    expected_version: int,
    changes: dict[str, Any],
    max_timeout: float,
    may_manage_credentials: bool,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    current = await _server(conn, project_id, server_id, actor, lock=True)
    if current["row_version"] != expected_version:
        raise PreconditionFailedError("the integration was modified by someone else")
    if unknown := set(changes) - {"name", "url", "auth_type", "oauth_scopes", "enabled", "timeout_seconds"}:
        raise ValidationFailedError(f"unsupported fields in update: {sorted(unknown)}")
    if any(changes[k] is None for k in changes if k not in ("timeout_seconds", "oauth_scopes")):
        raise ValidationFailedError("only timeoutSeconds and oauthScopes can be empty")
    merged = {**current, **changes}
    merged["name"] = check_server_name(merged["name"])
    merged["auth_type"] = check_auth_type(merged["auth_type"])
    if merged["auth_type"] != AUTH_ENTRA and "oauth_scopes" not in changes:
        merged["oauth_scopes"] = None  # leaving the Microsoft sign-in drops its scopes
    merged["oauth_scopes"] = _oauth_scopes(merged["auth_type"], merged["oauth_scopes"])
    merged["timeout_seconds"] = check_server_timeout(merged["timeout_seconds"], max_seconds=max_timeout)
    moved = merged["url"] != current["url"]
    # a sign-in grants exactly the scopes it asked for: other scopes need everyone to sign in again
    reauthenticate = merged["auth_type"] != current["auth_type"] or merged["oauth_scopes"] != current["oauth_scopes"]
    if moved:
        await _check_url(egress, merged["url"])
    left_origin = moved and url_origin(merged["url"]) != url_origin(current["url"])
    if moved and not (reauthenticate or left_origin or may_manage_credentials):
        # their credentials would follow: whoever may edit could point them at another path of a shared host
        if await mcp_store.others_hold_credentials(conn, actor=actor, project_id=project_id, server_id=server_id):
            raise PermissionRequiredError(
                "permission 'secret:manage' is required to move a connection that holds other users' credentials"
            )
    if reauthenticate or left_origin:
        # a credential is only ever sent to the origin, and in the form, it was entered for: every user's is destroyed
        await mcp_store.destroy_credentials(conn, actor=actor, project_id=project_id, server_id=server_id)
    if moved:  # another address may be another server: nothing known about its tools carries over
        await _deactivate_tools(conn, project_id, server_id)
        await conn.execute(
            text(
                "update mcp_catalog_tools set present = false, meaning_changed_at = now() "
                "where server_id = :s and project_id = :p"
            ),
            {"s": server_id, "p": project_id},
        )
    if (moved or reauthenticate) and current["state"] != ServerState.DISCONNECTED:
        merged |= {"state": ServerState.UNVERIFIED, "last_error": None, "protocol_version": None}
    try:
        await conn.execute(
            text(
                "update mcp_servers set name = :name, url = :url, auth_type = :auth_type, oauth_scopes = :oauth_scopes, "
                "enabled = :enabled, "
                "timeout_seconds = :timeout_seconds, state = :state, last_error = :last_error, "
                "protocol_version = :protocol_version, row_version = row_version + 1, updated_by = :a "
                "where id = :i and project_id = :p"
            ),
            {
                k: merged[k]
                for k in (
                    "name",
                    "url",
                    "auth_type",
                    "oauth_scopes",
                    "enabled",
                    "timeout_seconds",
                    "state",
                    "last_error",
                    "protocol_version",
                )
            }
            | {"a": actor, "i": server_id, "p": project_id},
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("an integration with that name already exists in this project") from None
    await _audit(
        conn,
        "update",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={"fields": sorted(changes)},
    )
    await conn.commit()


async def _disconnect(conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID) -> None:
    await mcp_store.destroy_credentials(conn, actor=actor, project_id=project_id, server_id=server_id)
    await _deactivate_tools(conn, project_id, server_id)
    await conn.execute(
        text(
            "update mcp_servers set state = 'disconnected', sync_lease_owner = null, sync_lease_expires_at = null, "
            "last_error = null, updated_by = :a where id = :i and project_id = :p"
        ),
        {"a": actor, "i": server_id, "p": project_id},
    )


async def disconnect(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID, request_id: str | None = None
) -> None:
    """One transaction: the connection is marked disconnected, every user's credential destroyed and its tools deactivated."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await _server(conn, project_id, server_id, actor, lock=True)
    await _disconnect(conn, actor=actor, project_id=project_id, server_id=server_id)
    await _audit(conn, "disconnect", actor=actor, project_id=project_id, server_id=server_id, request_id=request_id)
    await conn.commit()


async def delete_server(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _server(conn, project_id, server_id, actor, lock=True)
    if any(e["assigned_agents"] for e in await _catalog_rows(conn, project_id, server_id)):
        raise ConflictError("agents still use tools of this integration; remove them first (integration.in_use)")
    await _disconnect(conn, actor=actor, project_id=project_id, server_id=server_id)
    await conn.execute(  # soft deletes: run history refers to these rows
        text(
            "update tools set deleted_at = now() where project_id = :p and deleted_at is null "
            "and mcp_catalog_tool_id in (select id from mcp_catalog_tools where server_id = :s)"
        ),
        {"p": project_id, "s": server_id},
    )
    await conn.execute(
        text("update mcp_servers set deleted_at = now(), enabled = false where id = :i and project_id = :p"),
        {"i": server_id, "p": project_id},
    )
    await _audit(
        conn,
        "delete",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={"name": server["name"]},
    )
    await conn.commit()


# -- a user's own credential --------------------------------------------------------------------------------------------
async def set_my_credential(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    token: str | None,
    headers: Mapping[str, str] | None,
    username: str | None = None,
    request_id: str | None = None,
) -> None:
    """Connects the acting user's own account. The connection, which everybody shares, is not changed by it."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _server(conn, project_id, server_id, actor, lock=True)
    # checked again under lock: nothing may be stored for someone who is being removed or disabled right now (a removal waits
    # for the project lock held here, disabling for the user row)
    active = text(
        "select 1 from project_memberships m join users u on u.id = m.user_id "
        "where m.project_id = :p and m.user_id = :u and m.status = 'active' and u.status = 'approved' for share of u"
    )
    if (await conn.execute(active, {"p": project_id, "u": actor})).first() is None:
        raise PermissionRequiredError("only an active member of the project can connect an account")
    await mcp_store.store_credential(
        conn,
        cipher,
        user_id=actor,
        project_id=project_id,
        server_id=server_id,
        auth_type=server["auth_type"],
        url=server["url"],
        token=token,
        headers=headers,
        username=username,
    )
    await _audit(conn, "credential_set", actor=actor, project_id=project_id, server_id=server_id, request_id=request_id)
    await conn.commit()


async def remove_my_credential(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, server_id: UUID, request_id: str | None = None
) -> None:
    """Destroys the acting user's own credential, nobody else's. Allowed whatever the project's status: it only takes access
    away."""
    await _server(conn, project_id, server_id, actor, lock=True)
    if await mcp_store.destroy_credentials(conn, actor=actor, project_id=project_id, server_id=server_id, user_id=actor):
        await _audit(conn, "credential_remove", actor=actor, project_id=project_id, server_id=server_id, request_id=request_id)
    await conn.commit()


# -- talking to the server ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class McpSettings:
    """What operations against a server need from the operator's settings."""

    request_timeout_seconds: float  # the platform's request timeout, used when a connection sets none
    operation_timeout_seconds: float  # one whole discovery


def _lease_seconds(settings: McpSettings) -> float:
    return settings.operation_timeout_seconds + settings.request_timeout_seconds  # outlives the longest discovery


async def _discover(
    cipher: CredentialCipher,
    gateway: McpGateway,
    server: dict[str, Any],
    principal_id: UUID,
    settings: McpSettings,
    tokens: DelegatedAccessTokens | None = None,
) -> McpDiscovery:
    credential = None
    if server["credential_id"] is not None:
        credential = mcp_store.StoredCredential(
            server["credential_id"],
            server["credential_generation"],
            server["credential_state"],
            server["encryption_key_id"],
            server["ciphertext"],
        )
    auth = mcp_store.authorization(
        cipher,
        connection_id=str(server["id"]),
        auth_type=server["auth_type"],
        url=server["url"],
        credential=credential,
        usable=(CredentialState.ACTIVE, CredentialState.REAUTH_REQUIRED),  # a person's test may prove it works again
        tokens=tokens,
        oauth_scopes=server["oauth_scopes"],
    )
    timeout = server["timeout_seconds"] or settings.request_timeout_seconds
    return await gateway.discover(McpConnection(str(server["id"]), server["url"], float(timeout)), auth, principal_id)


def _changed_meanwhile(before: dict[str, Any], now: dict[str, Any]) -> bool:
    return any(before[k] != now[k] for k in ("row_version", "credential_generation")) or (
        now["state"] == ServerState.DISCONNECTED and before["state"] != ServerState.DISCONNECTED
    )


async def _record_failure(conn: AsyncConnection, server: dict[str, Any], current: dict[str, Any], code: str) -> None:
    """A test or synchronisation ran with the acting user's credential: what may follow from that alone stays theirs."""
    if not concerns_only_the_caller(server["auth_type"], code):
        await conn.execute(
            text("update mcp_servers set state = :st, last_error = :c, last_error_at = now() where id = :i and project_id = :p"),
            {"st": state_after_failure(current["state"], code), "c": code, "i": current["id"], "p": current["project_id"]},
        )
    if code == AUTH_FAILURE and server["credential_id"] is not None:
        await mcp_store.require_reauthentication(
            conn, credential_id=server["credential_id"], generation=server["credential_generation"]
        )


async def _record_success(conn: AsyncConnection, server: dict[str, Any], discovery: McpDiscovery) -> None:
    await conn.execute(
        text(
            "update mcp_servers set state = 'connected', last_error = null, last_error_at = null, protocol_version = :v "
            "where id = :i and project_id = :p"
        ),
        {"v": discovery.protocol_version or None, "i": server["id"], "p": server["project_id"]},
    )
    await conn.execute(
        text(
            "update mcp_credentials set state = 'active' where id = :i and generation = :g and state = 'reauth_required' "
            "and ciphertext is not null"
        ),
        {"i": server["credential_id"], "g": server["credential_generation"]},
    )


_SERVER_FAILURES = (McpGatewayError, McpAuthorizationRequiredError)


async def check_connection(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    gateway: McpGateway,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    settings: McpSettings,
    request_id: str | None = None,
    tokens: DelegatedAccessTokens | None = None,  # for connections with a Microsoft sign-in
) -> dict[str, Any]:
    """Connects and lists with the acting user's own credential, without writing the catalogue. A server that cannot be used is
    a result, not a request error."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _server(conn, project_id, server_id, actor)
    await conn.commit()
    discovery, code = None, None
    try:
        discovery = await _discover(cipher, gateway, server, actor, settings, tokens)
    except _SERVER_FAILURES as e:
        code = e.code
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    current = await _server(conn, project_id, server_id, actor, lock=True)
    if _changed_meanwhile(server, current):
        raise ConflictError("the integration changed while it was being tested; try again (integration.changed)")
    if discovery is None:
        await _record_failure(conn, server, current, code or "mcp.call_failed")
    else:
        await _record_success(conn, server, discovery)
    await conn.execute(
        text("update mcp_servers set last_tested_at = now() where id = :i and project_id = :p"), {"i": server_id, "p": project_id}
    )
    await _audit(
        conn,
        "test",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        outcome="success" if discovery else "failure",
        details={"error_code": code},
    )
    await conn.commit()
    return {
        "ok": discovery is not None,
        "error_code": code,
        "tool_count": len(discovery.tools) if discovery else 0,
        "rejected_count": len(discovery.rejected) if discovery else 0,
        "protocol_version": discovery.protocol_version if discovery else None,
    }


async def _release_lease(conn: AsyncConnection, project_id: UUID, server_id: UUID, owner: str) -> None:
    await conn.execute(
        text(
            "update mcp_servers set sync_lease_owner = null, sync_lease_expires_at = null "
            "where id = :i and project_id = :p and sync_lease_owner = :o"
        ),
        {"i": server_id, "p": project_id, "o": owner},
    )


async def sync_server(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    gateway: McpGateway,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    settings: McpSettings,
    request_id: str | None = None,
    tokens: DelegatedAccessTokens | None = None,  # for connections with a Microsoft sign-in
) -> dict[str, Any]:
    """Records what the server lists to the acting user (asked with their own credential): only after a COMPLETE listing,
    idempotent by fingerprint, one at a time per connection (an expiring database lease)."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await _server(conn, project_id, server_id, actor)
    owner = str(uuid4())
    leased = (
        await conn.execute(
            text(
                "update mcp_servers set sync_lease_owner = :o, sync_lease_expires_at = now() + make_interval(secs => :ttl) "
                "where id = :i and project_id = :p "
                "and (sync_lease_expires_at is null or sync_lease_expires_at < now()) returning 1"
            ),
            {"o": owner, "ttl": _lease_seconds(settings), "i": server_id, "p": project_id},
        )
    ).first()
    if leased is None:
        raise ConflictError("this integration is already being synchronised (integration.sync_in_progress)")
    server = await _server(conn, project_id, server_id, actor)
    await conn.commit()
    finished = False
    try:
        discovery, failure = None, None
        try:
            discovery = await _discover(cipher, gateway, server, actor, settings, tokens)
        except _SERVER_FAILURES as e:
            failure = e
        await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
        current = await _server(conn, project_id, server_id, actor, lock=True)
        held = (
            await conn.execute(text("select sync_lease_owner = :o from mcp_servers where id = :i"), {"o": owner, "i": server_id})
        ).scalar_one()
        if not held or _changed_meanwhile(server, current):
            raise ConflictError("the integration changed while it was being synchronised; try again (integration.changed)")
        counts: Counter[SyncChange] = Counter()
        if discovery is None:
            await _record_failure(conn, server, current, failure.code)
        else:
            counts = await _apply(conn, project_id, server_id, discovery)
            await _record_success(conn, server, discovery)
            await conn.execute(
                text("update mcp_servers set last_synced_at = now() where id = :i and project_id = :p"),
                {"i": server_id, "p": project_id},
            )
        await _release_lease(conn, project_id, server_id, owner)
        summary = {change.value: counts[change] for change in SyncChange}
        await _audit(
            conn,
            "sync",
            actor=actor,
            project_id=project_id,
            server_id=server_id,
            request_id=request_id,
            outcome="success" if discovery else "failure",
            details={"error_code": failure.code} if failure else summary,
        )
        await conn.commit()
        finished = True
    finally:
        if not finished:
            with contextlib.suppress(Exception):  # best effort: the lease expires by itself
                await conn.rollback()
                await _release_lease(conn, project_id, server_id, owner)
                await conn.commit()
    if failure is not None:
        raise failure
    return summary | {"protocol_version": discovery.protocol_version or None}


async def _apply(conn: AsyncConnection, project_id: UUID, server_id: UUID, discovery: McpDiscovery) -> Counter[SyncChange]:
    rows = (
        await conn.execute(
            text(
                "select id, remote_name, present, rejection_reason, current_fingerprint from mcp_catalog_tools "
                "where server_id = :s and project_id = :p for update"
            ),
            {"s": server_id, "p": project_id},
        )
    ).all()
    entries = {r.remote_name: r for r in rows}
    steps = plan_sync({n: KnownTool(r.present, r.rejection_reason, r.current_fingerprint) for n, r in entries.items()}, discovery)
    for step in steps:
        entry = entries.get(step.remote_name)
        catalog_id = entry.id if entry else await _add_entry(conn, project_id, server_id, step)
        if entry is not None:
            await conn.execute(
                text(
                    "update mcp_catalog_tools set present = :present, rejection_reason = :reason, "
                    "current_fingerprint = coalesce(:fp, current_fingerprint), "
                    "last_seen_at = case when :present then now() else last_seen_at end where id = :i"
                ),
                {
                    "present": step.change != SyncChange.MISSING,
                    "reason": step.reason if step.change != SyncChange.MISSING else entry.rejection_reason,
                    "fp": step.definition.fingerprint if step.definition else None,
                    "i": catalog_id,
                },
            )
        if step.definition is not None:
            await _record_definition(conn, project_id, catalog_id, step)
        if step.suspends:
            await conn.execute(
                text(
                    "update tools set enabled = false, row_version = row_version + 1 "
                    "where mcp_catalog_tool_id = :c and project_id = :p and enabled"
                ),
                {"c": catalog_id, "p": project_id},
            )
    return Counter(s.change for s in steps)


async def _add_entry(conn: AsyncConnection, project_id: UUID, server_id: UUID, step: SyncStep) -> UUID:
    return (
        await conn.execute(
            text(
                "insert into mcp_catalog_tools (project_id, server_id, remote_name, present, last_seen_at, rejection_reason, "
                "current_fingerprint) values (:p, :s, :n, true, now(), :reason, :fp) returning id"
            ),
            {
                "p": project_id,
                "s": server_id,
                "n": step.remote_name,
                "reason": step.reason,
                "fp": step.definition.fingerprint if step.definition else None,
            },
        )
    ).scalar_one()


async def _record_definition(conn: AsyncConnection, project_id: UUID, catalog_id: UUID, step: SyncStep) -> None:
    """A new immutable version, unless this exact definition is already on record."""
    d = step.definition
    await conn.execute(
        text("""
            insert into mcp_tool_definitions (project_id, catalog_tool_id, version, fingerprint, name, description, input_schema,
                                              output_schema, annotations)
            select cast(:p as uuid), cast(:c as uuid), coalesce(max(version), 0) + 1, cast(:fp as varchar), cast(:n as text),
                   cast(:descr as text), cast(:input as jsonb), cast(:output as jsonb), cast(:annotations as jsonb)
            from mcp_tool_definitions where catalog_tool_id = cast(:c as uuid)
            on conflict (catalog_tool_id, fingerprint) do nothing"""),
        {
            "p": project_id,
            "c": catalog_id,
            "fp": d.fingerprint,
            "n": d.name,
            "descr": d.description,
            "input": json.dumps(d.input_schema),
            "output": None if d.output_schema is None else json.dumps(d.output_schema),
            "annotations": json.dumps(d.annotations),
        },
    )


# -- catalogue and review -----------------------------------------------------------------------------------------------
def _definition_view(definition: dict[str, Any] | None) -> dict[str, Any] | None:
    if definition is None:
        return None
    keys = ("id", "version", "fingerprint", "description", "input_schema", "output_schema", "annotations", "review_state")
    return {k: definition[k] for k in (*keys, "reviewed_at")}


def _entry_view(entry: dict[str, Any], server: dict[str, Any]) -> dict[str, Any]:
    facts = _facts(entry)
    status = tool_status(facts)
    current, approved = entry["current"], entry["approved"]
    policy = None
    if entry["tool_id"] is not None:
        policy = {
            k: entry[k]
            for k in (
                "effect",
                "requires_approval",
                "is_idempotent",
                "max_retries",
                "retry_base_delay_seconds",
                "timeout_seconds",
            )
        }
    changes = []
    if status == ToolStatus.CHANGED and current and approved:
        changes = changed_fields(approved, current) or ["hidden_characters"]
    return {
        "id": entry["catalog_tool_id"],
        "remote_name": entry["remote_name"],
        "status": status,
        "present": entry["present"],
        "last_seen_at": entry["last_seen_at"],
        "rejection_reason": entry["rejection_reason"],
        "unavailable_reason": unusable_reason(
            enabled=server["enabled"],
            state=server["state"],
            auth_type=server["auth_type"],
            credential_state=server["credential_state"],
            status=status,
        ),
        "tool_id": entry["tool_id"],
        "tool_name": entry["tool_name"],
        "assigned_agents": entry["assigned_agents"] or 0,
        "policy": policy,
        "current": _definition_view(current),
        "approved": _definition_view(approved),
        "changed_fields": changes,
    }


async def list_catalog(conn: AsyncConnection, project_id: UUID, server_id: UUID, viewer: UUID) -> list[dict[str, Any]]:
    server = await _server(conn, project_id, server_id, viewer)
    return [_entry_view(e, server) for e in await _catalog_rows(conn, project_id, server_id)]


async def _entry(conn: AsyncConnection, project_id: UUID, server_id: UUID, catalog_id: UUID) -> dict[str, Any]:
    found = await _catalog_rows(conn, project_id, server_id, catalog_id)
    if not found:
        raise NotFoundError("not found")
    return found[0]


async def get_catalog_tool(
    conn: AsyncConnection, project_id: UUID, server_id: UUID, catalog_id: UUID, viewer: UUID
) -> dict[str, Any]:
    server = await _server(conn, project_id, server_id, viewer)
    return _entry_view(await _entry(conn, project_id, server_id, catalog_id), server)


async def _definition_under_review(
    conn: AsyncConnection, project_id: UUID, server_id: UUID, catalog_id: UUID, definition_id: UUID
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(entry, definition). Only the definition listed NOW can be reviewed: never one the reviewer did not see."""
    entry = await _entry(conn, project_id, server_id, catalog_id)
    owned = (
        await conn.execute(
            text("select 1 from mcp_tool_definitions where id = :d and catalog_tool_id = :c and project_id = :p"),
            {"d": definition_id, "c": catalog_id, "p": project_id},
        )
    ).first()
    if owned is None:
        raise NotFoundError("not found")
    current = entry["current"]
    if not entry["present"] or entry["rejection_reason"] is not None or current is None:
        raise ConflictError("the server does not currently list a usable definition of this tool (integration.tool_unavailable)")
    if current["id"] != str(definition_id):
        raise ConflictError("the tool definition changed; review the current one (integration.definition_superseded)")
    return entry, current


async def approve_tool(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    catalog_id: UUID,
    definition_id: UUID,
    policy: dict[str, Any],
    max_timeout: float,
    request_id: str | None = None,
) -> None:
    """Pins the definition under review with the reviewer's policy. The first approval creates the executable tool; it stays
    inactive until activated, and so does one whose pinned definition changes."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _server(conn, project_id, server_id, actor, lock=True)
    entry, definition = await _definition_under_review(conn, project_id, server_id, catalog_id, definition_id)
    check_review_policy(policy, definition["annotations"], max_timeout_seconds=max_timeout)
    same = entry["approved"] is not None and entry["approved"]["id"] == str(definition_id)
    values = {
        **{k: policy[k] for k in ("effect", "requires_approval", "is_idempotent", "max_retries", "retry_base_delay_seconds")},
        "timeout_seconds": policy.get("timeout_seconds"),
        "descr": definition["description"],
        "schema": json.dumps(definition["input_schema"]),
        "d": definition_id,
        "c": catalog_id,
        "p": project_id,
        "a": actor,
    }
    try:
        if entry["tool_id"] is None:
            taken = set(
                (
                    await conn.execute(
                        text("select lower(name) from tools where project_id = :p and deleted_at is null"), {"p": project_id}
                    )
                ).scalars()
            )
            name = local_tool_name(server["alias"], entry["remote_name"], taken | _RESERVED_TOOL_NAMES)
            tool_id = (
                await conn.execute(
                    text("""
                    insert into tools (project_id, name, description, kind, parameters_schema, effect, enabled, timeout_seconds,
                        max_retries, retry_base_delay_seconds, is_idempotent, requires_approval, mcp_catalog_tool_id,
                        mcp_definition_id, created_by, updated_by)
                    values (:p, :name, :descr, :kind, cast(:schema as jsonb), :effect, false, :timeout_seconds, :max_retries,
                        :retry_base_delay_seconds, :is_idempotent, :requires_approval, :c, :d, :a, :a) returning id"""),
                    values | {"name": name, "kind": KIND_MCP},
                )
            ).scalar_one()
        else:
            tool_id, name = entry["tool_id"], entry["tool_name"]
            await conn.execute(
                text("""
                update tools set description = :descr, parameters_schema = cast(:schema as jsonb), effect = :effect,
                    timeout_seconds = :timeout_seconds, max_retries = :max_retries,
                    retry_base_delay_seconds = :retry_base_delay_seconds, is_idempotent = :is_idempotent,
                    requires_approval = :requires_approval, mcp_definition_id = :d, enabled = enabled and :same,
                    version = version + 1, row_version = row_version + 1, updated_by = :a
                where id = :t and project_id = :p"""),
                values | {"t": tool_id, "same": same},
            )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("a tool with the same name was created meanwhile; try again") from None
    await conn.execute(
        text(
            "update mcp_tool_definitions set review_state = cast(:st as varchar), reviewed_by = :a, "
            "reviewed_at = case when review_state = cast(:st as varchar) then reviewed_at else now() end "
            "where id = :d and project_id = :p"
        ),
        {"st": ReviewState.APPROVED, "a": actor, "d": definition_id, "p": project_id},
    )
    if not same:  # a pending approval of a run referred to what was pinned before
        await conn.execute(
            text("update mcp_catalog_tools set meaning_changed_at = now() where id = :c and project_id = :p"),
            {"c": catalog_id, "p": project_id},
        )
    await _audit(
        conn,
        "tool_approve",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={
            "tool": name,
            "tool_id": str(tool_id),
            "definition_version": definition["version"],
            "effect": policy["effect"],
            "requires_approval": policy["requires_approval"],
            "is_idempotent": policy["is_idempotent"],
        },
    )
    await conn.commit()


async def reject_tool(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    catalog_id: UUID,
    definition_id: UUID,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await _server(conn, project_id, server_id, actor, lock=True)
    entry, definition = await _definition_under_review(conn, project_id, server_id, catalog_id, definition_id)
    if definition["review_state"] != ReviewState.PENDING:
        raise ConflictError(f"this definition was already {definition['review_state']} (integration.not_pending)")
    await conn.execute(
        text(
            "update mcp_tool_definitions set review_state = :st, reviewed_by = :a, reviewed_at = now() "
            "where id = :d and project_id = :p"
        ),
        {"st": ReviewState.REJECTED, "a": actor, "d": definition_id, "p": project_id},
    )
    await _audit(
        conn,
        "tool_reject",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={"remote_name": entry["remote_name"], "definition_version": definition["version"]},
    )
    await conn.commit()


async def set_tool_active(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    server_id: UUID,
    catalog_id: UUID,
    active: bool,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    server = await _server(conn, project_id, server_id, actor, lock=True)
    entry = await _entry(conn, project_id, server_id, catalog_id)
    if entry["tool_id"] is None:
        raise ConflictError("the tool has not been approved (integration.definition_not_approved)")
    if active:
        reason = shared_unusable_reason(  # activating is for the project: it needs no account of the person doing it
            enabled=server["enabled"], state=server["state"], status=tool_status(_facts(entry | {"enabled": True}))
        )
        if reason is not None:
            raise ConflictError(f"the tool cannot be activated now (integration.{reason})")
    await conn.execute(
        text("update tools set enabled = :e, row_version = row_version + 1, updated_by = :a where id = :t and project_id = :p"),
        {"e": active, "a": actor, "t": entry["tool_id"], "p": project_id},
    )
    await _audit(
        conn,
        "tool_activate" if active else "tool_deactivate",
        actor=actor,
        project_id=project_id,
        server_id=server_id,
        request_id=request_id,
        details={"tool": entry["tool_name"], "tool_id": str(entry["tool_id"])},
    )
    await conn.commit()


# -- what other screens need --------------------------------------------------------------------------------------------
async def tool_integrations(
    conn: AsyncConnection, project_id: UUID, tool_ids: list[UUID], viewer: UUID
) -> dict[UUID, dict[str, Any]]:
    """For tools that come from an integration: which one, whether `viewer` can run the tool now, and whether it can be given
    to an agent (which needs nobody's own credential)."""
    states = await mcp_store.tool_states(conn, project_id, tool_ids, viewer)
    return {
        tool_id: {
            "id": state.row["server_id"],
            "name": state.row["server_name"],
            "catalog_tool_id": state.row["catalog_tool_id"],
            "status": state.status,
            "available": state.unusable is None,
            "unavailable_reason": state.unusable,
            "assignable": state.unusable_for_everyone is None,
        }
        for tool_id, state in states.items()
    }


async def require_assignable(conn: AsyncConnection, project_id: UUID, tool_id: UUID) -> None:
    """An integration's tool that nobody could run cannot be NEWLY assigned. Existing assignments are left as they are. No
    personal credential is needed: whoever starts a run brings their own."""
    state = (await mcp_store.tool_states(conn, project_id, [tool_id], None)).get(tool_id)
    if state is not None and (reason := state.unusable_for_everyone):
        raise ConflictError(f"this integration tool cannot be assigned now (integration.{reason})")
