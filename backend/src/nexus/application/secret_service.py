"""Project secret references. The value is stored in PostgreSQL, encrypted (write-only through the API).

Rows created before this change hold a pointer into the SecretStore instead; they keep working until a new value is set."""

import uuid
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, project_guard
from nexus.application.ports import CredentialCipher, SecretStore
from nexus.core.errors import ConflictError, NotFoundError, ValidationFailedError


def credential_context(ref_id: UUID) -> str:
    """Associated data for the ciphertext: a ciphertext copied into another row does not decrypt."""
    return f"secret_ref:{ref_id}"


def _checked_value(value: str) -> str:
    if not value.strip():
        raise ValidationFailedError("value is required")
    return value


async def create_ref(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    *,
    actor: UUID,
    project_id: UUID,
    name: str,
    value: str,
    request_id: str | None = None,
) -> UUID:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    _checked_value(value)
    if not 1 <= len(name.strip()) <= 120:
        raise ValidationFailedError("name must be 1-120 characters")
    ref_id = uuid.uuid4()
    kid, blob = cipher.encrypt(value, context=credential_context(ref_id))  # before the write: no cipher = nothing stored
    try:
        await conn.execute(
            text(
                "insert into secret_refs (id, project_id, name, ciphertext, encryption_key_id, secret_updated_at, created_by) "
                "values (:i, :p, :n, :c, :k, now(), :a)"
            ),
            {"i": ref_id, "p": project_id, "n": name.strip(), "c": blob, "k": kid, "a": actor},
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a secret reference named '{name}' already exists in this project") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="secret_ref.create",
        target_type="secret_ref",
        target_id=str(ref_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": name},
    )
    await conn.commit()
    return ref_id


async def set_value(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    secrets: SecretStore,
    *,
    actor: UUID,
    project_id: UUID,
    ref_id: UUID,
    value: str,
    request_id: str | None = None,
) -> None:
    """Replace the value, keeping the reference (and the tools using it). Moves a SecretStore-backed row into the database."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    _checked_value(value)
    row = (
        await conn.execute(
            text("select vault_secret_name, name from secret_refs where id = :i and project_id = :p for update"),
            {"i": ref_id, "p": project_id},
        )
    ).first()
    if row is None:
        raise NotFoundError("not found")
    old_vault, name = row
    kid, blob = cipher.encrypt(value, context=credential_context(ref_id))
    await conn.execute(
        text(
            "update secret_refs set ciphertext = :c, encryption_key_id = :k, secret_updated_at = now(), "
            "vault_secret_name = null where id = :i"
        ),
        {"c": blob, "k": kid, "i": ref_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="secret_ref.update",
        target_type="secret_ref",
        target_id=str(ref_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": name},
    )
    await conn.commit()
    if old_vault:
        await secrets.delete(old_vault)


async def list_refs(conn: AsyncConnection, project_id: UUID) -> list[dict]:
    rows = (
        await conn.execute(
            text("select id, name, created_at from secret_refs where project_id = :p order by name"), {"p": project_id}
        )
    ).all()
    return [{"id": r[0], "name": r[1], "created_at": r[2]} for r in rows]


async def delete_ref(
    conn: AsyncConnection, secrets: SecretStore, *, actor: UUID, project_id: UUID, ref_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    row = (
        await conn.execute(
            text("select vault_secret_name, name from secret_refs where id = :i and project_id = :p"),
            {"i": ref_id, "p": project_id},
        )
    ).first()
    if row is None:
        raise NotFoundError("not found")
    stmt = text("select count(*) from tools where secret_ref_id = :i and deleted_at is null")
    used = (await conn.execute(stmt, {"i": ref_id})).scalar_one()
    if used:
        raise ConflictError("secret reference is used by tools (secret_ref.in_use)")
    try:
        await conn.execute(text("delete from secret_refs where id = :i"), {"i": ref_id})
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("secret reference is still referenced (secret_ref.in_use)") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="secret_ref.delete",
        target_type="secret_ref",
        target_id=str(ref_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": row[1]},
    )
    await conn.commit()
    if row[0]:
        await secrets.delete(row[0])
