"""Project API keys for service-to-service access (decisions N-39..N-41).

A key is an ordinary principal built from the machinery the rest of the system already enforces: a SERVICE user (users.kind =
'service') with an identity row, a membership in the key's ONE project, and a per-key project role (reserved name prefix) holding
exactly the key's scopes. So `require()`, the tool gate's live permission check, run ownership, audit and the project lifecycle
guard all treat it like any other member, and a key can never reach another project or any system endpoint.
Only HMAC-SHA256(pepper, secret) is stored; the token is returned exactly once."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application import audit_service, project_guard
from nexus.application.ports import SecretNotFoundError, SecretStore, SecretStoreError
from nexus.application.rbac_service import _lock_project
from nexus.core.errors import DomainError, NotFoundError, PermissionRequiredError
from nexus.domain import api_keys as rules
from nexus.domain.auth import GrantSubsetError, check_grant_subset

KEY_COLS = "id, name, prefix, scopes, created_by, created_at, expires_at, last_used_at, revoked_at"
TOUCH_EVERY_SECONDS = 60


class ApiKeysUnavailableError(DomainError):
    code = "api_key.unavailable"
    status_hint = 503


async def load_pepper(secrets: SecretStore, name: str) -> str:
    """Fails CLOSED: with no pepper no key can be created and every key is rejected."""
    try:
        return await secrets.get(name)
    except (SecretNotFoundError, SecretStoreError):
        raise ApiKeysUnavailableError("API keys are not enabled on this deployment (pepper not initialised)") from None


def status_of(row: dict[str, Any], now: datetime | None = None) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    return "expired" if row["expires_at"] <= (now or datetime.now(UTC)) else "active"


async def create(
    conn: AsyncConnection,
    secrets: SecretStore,
    pepper_name: str,
    *,
    actor: UUID,
    project_id: UUID,
    actor_permissions: frozenset[str],
    name: object,
    scopes: object,
    days: object,
    request_id: str | None = None,
) -> dict[str, Any]:
    pepper = await load_pepper(secrets, pepper_name)
    await _lock_project(conn, project_id)
    await project_guard.assert_writable(conn, project_id, project_guard.EXECUTE)
    catalogue = (await conn.execute(text("select code, api_key_allowed from permissions where scope = 'project'"))).all()
    key_name, sc, ttl = rules.validate_request(
        name,
        scopes,
        days,
        known_project_scopes=frozenset(r[0] for r in catalogue),
        forbidden_scopes=frozenset(r[0] for r in catalogue if not r[1]),
    )
    try:  # a key never exceeds its creator, and there is NO privileged bypass for keys
        check_grant_subset(actor_permissions, sc, privileged=False)
    except GrantSubsetError as e:
        await conn.rollback()
        raise PermissionRequiredError(f"cannot issue a key with permissions you do not hold: {', '.join(e.missing)}") from None
    for _ in range(5):  # the 8-character prefix is unique; a collision is astronomically rare but handled
        new = rules.generate()
        try:
            async with conn.begin_nested():
                key_id = (
                    await conn.execute(
                        text(
                            """insert into api_keys (project_id, name, prefix, secret_hmac, scopes, created_by, expires_at)
                            values (:p, :n, :pre, :h, :s, :u, now() + make_interval(secs => :ttl)) returning id"""
                        ),
                        {
                            "p": project_id,
                            "n": key_name,
                            "pre": new.prefix,
                            "h": rules.digest(pepper, new.secret),
                            "s": sc,
                            "u": actor,
                            "ttl": ttl.total_seconds(),
                        },
                    )
                ).scalar_one()
            break
        except IntegrityError:
            continue
    else:
        await conn.rollback()
        raise ApiKeysUnavailableError("could not allocate a key prefix; retry")
    uid = (
        await conn.execute(
            text(
                "insert into users (kind, display_name, status, approved_by, approved_at) "
                "values ('service', :n, 'approved', :a, now()) returning id"
            ),
            {"n": f"api-key: {key_name}", "a": actor},
        )
    ).scalar_one()
    await conn.execute(
        text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u, :i, :s, 'api-key')"),
        {"u": uid, "i": rules.IDENTITY_ISSUER, "s": str(key_id)},
    )
    rid = (
        await conn.execute(
            text(
                "insert into roles (name, normalized_name, scope, description, managed_by) "
                "values (:n, lower(:n), 'project', 'managed by an API key', 'api_key') returning id"
            ),
            {"n": rules.role_name(key_id)},
        )
    ).scalar_one()
    await conn.execute(
        text(
            "insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
            "select :r, 'project', id, 'project' from permissions where scope = 'project' and code = any(:c)"
        ),
        {"r": rid, "c": sc},
    )
    mid = (
        await conn.execute(
            text("insert into project_memberships (project_id, user_id, added_by) values (:p, :u, :a) returning id"),
            {"p": project_id, "u": uid, "a": actor},
        )
    ).scalar_one()
    await conn.execute(
        text("insert into project_member_roles (membership_id, role_id, project_id, assigned_by) values (:m, :r, :p, :a)"),
        {"m": mid, "r": rid, "p": project_id, "a": actor},
    )
    await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
    row = (
        (await conn.execute(text(f"select {KEY_COLS} from api_keys where id = :i"), {"i": key_id})).mappings().one()  # noqa: S608
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="api_key.create",
        target_type="api_key",
        target_id=str(key_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": key_name, "prefix": new.prefix, "scopes": sc, "expiresAt": row["expires_at"].isoformat()},
    )
    await conn.commit()
    return {**dict(row), "token": new.token}


async def list_keys(conn: AsyncConnection, project_id: UUID) -> list[dict[str, Any]]:
    rows = (
        (
            await conn.execute(
                text(f"select {KEY_COLS} from api_keys where project_id = :p order by created_at, id"),  # noqa: S608
                {"p": project_id},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def revoke(conn: AsyncConnection, *, actor: UUID, project_id: UUID, key_id: UUID, request_id: str | None = None) -> bool:
    """Idempotent. Allowed in EVERY project status: revoking is a security safeguard and must never be blocked. Returns whether
    this call revoked it."""
    row = (
        await conn.execute(
            text("select revoked_at from api_keys where id = :k and project_id = :p for update"), {"k": key_id, "p": project_id}
        )
    ).first()
    if row is None:
        await conn.rollback()
        raise NotFoundError("not found")
    if row[0] is not None:
        await conn.rollback()
        return False
    await conn.execute(text("update api_keys set revoked_at = now() where id = :k"), {"k": key_id})
    await conn.execute(
        text(
            "update users set status = 'disabled', status_reason = 'api key revoked', authz_epoch = authz_epoch + 1 "
            "where id = (select user_id from user_identities where issuer = :i and subject = :s)"
        ),
        {"i": rules.IDENTITY_ISSUER, "s": str(key_id)},
    )
    await conn.execute(text("update projects set authz_epoch = authz_epoch + 1 where id = :p"), {"p": project_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="api_key.revoke",
        target_type="api_key",
        target_id=str(key_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()
    return True


async def authenticate(engine: AsyncEngine, secrets: SecretStore, pepper_name: str, token: str) -> UUID | None:
    """The key id for a valid, unexpired, unrevoked token; None for ANY failure (no hint which check failed). A lookup miss does
    the same HMAC work as a hit, so response time does not reveal whether a prefix exists."""
    parsed = rules.parse(token)
    if parsed is None:
        return None
    try:
        pepper = await load_pepper(secrets, pepper_name)
    except ApiKeysUnavailableError:
        return None
    prefix, secret = parsed
    async with engine.begin() as c:
        row = (
            await c.execute(text("select id, secret_hmac, expires_at, revoked_at from api_keys where prefix = :p"), {"p": prefix})
        ).first()
        ok = rules.matches(pepper, secret, row[1] if row else b"\x00" * 32)
        if row is None or not ok or row[3] is not None or row[2] <= datetime.now(UTC):
            return None
        await c.execute(
            text(
                "update api_keys set last_used_at = now() where id = :i and "
                "(last_used_at is null or last_used_at < now() - make_interval(secs => :s))"
            ),
            {"i": row[0], "s": TOUCH_EVERY_SECONDS},
        )
        return row[0]
