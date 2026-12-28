"""LLM provider configurations (OpenAI-compatible, Azure OpenAI, Anthropic, Ollama, ...): the CONNECTION only. Models are
listed live (model_discovery_service); everything chosen for a model lives on the agent.

API keys are write-only. They are entered ONLY through this API, encrypted with the CredentialCipher (AES-256-GCM, key from
CREDENTIAL_ENCRYPTION_KEYS) and persisted as ciphertext in `secret_refs`, bound to that row. They are never stored in plaintext,
never read from the environment, never returned (only `secretConfigured`, a 4-character hint and the last-change time), never
written to audit details and never logged. All outbound calls go through EgressPolicy.

A provider whose descriptor allows it (`auth == "optional"`, e.g. a local Ollama) may have NO key: then no secret_refs row
exists at all (no placeholder credential is ever stored) and nothing is sent. Keyed providers can never become keyless (the
service refuses, and a database CHECK enforces it too)."""

import json
import time
import uuid
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service
from nexus.application.ports import CredentialCipher
from nexus.application.secret_service import credential_context as _context
from nexus.core.errors import ConflictError, DomainError, NotFoundError, PreconditionFailedError, ValidationFailedError
from nexus.domain.llm import (
    validate_additional_headers,
    validate_base_url,
    validate_models_path,
    validate_provider,
)
from nexus.domain.llm_providers import REGISTRY, ProviderDescriptor
from nexus.domain.model_discovery import PARSERS, parse_openai_data
from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy

log = structlog.get_logger()

_COLS = (
    "l.id, l.name, l.provider, l.base_url, l.models_path, l.api_key_header, l.api_key_prefix, l.additional_headers, l.revision, "
    "l.row_version, l.secret_ref_id, l.request_timeout_seconds, l.created_at, l.updated_at, "
    "s.ciphertext is not null as secret_configured, s.key_hint, s.secret_updated_at"
)
_FROM = "llm_configurations l left join secret_refs s on s.id = l.secret_ref_id"  # keyless configurations have no row
HINT_MIN_KEY_LENGTH = 20  # shorter keys get no hint at all: 4 characters must stay a negligible fraction of the key


class CredentialMissingError(DomainError):
    code = "llm.credential_missing"
    status_hint = 409


def key_hint(api_key: str) -> str | None:
    key = api_key.strip()
    return key[-4:] if len(key) >= HINT_MIN_KEY_LENGTH else None


def _checked_key(api_key: str) -> str:
    if not api_key.strip():
        raise ValidationFailedError("apiKey must not be empty")
    if len(api_key) > 4096:
        raise ValidationFailedError("apiKey is too long")
    return api_key.strip()


def _key_for(d: ProviderDescriptor, api_key: str | None) -> str | None:
    """The key to store, or None for a keyless configuration (only where the provider's auth is optional)."""
    if api_key is None:
        if d.auth == "required":
            raise ValidationFailedError("apiKey is required")
        return None
    if not api_key.strip():
        raise ValidationFailedError("apiKey is required" if d.auth == "required" else "apiKey must not be empty")
    return _checked_key(api_key)


def _checked_timeout(egress: EgressPolicy, seconds: int | None) -> int | None:
    if seconds is None:
        return None
    ceiling = egress.model_timeout_ceiling
    if not 1 <= seconds <= ceiling:
        raise ValidationFailedError(
            f"requestTimeoutSeconds must be between 1 and {int(ceiling)} "
            "(an operator can raise EGRESS_MODEL_TIMEOUT_CEILING_SECONDS)"
        )
    return seconds


async def _insert_secret(conn: AsyncConnection, cipher: CredentialCipher, *, cfg_id: UUID, actor: UUID, api_key: str) -> UUID:
    ref_id = uuid.uuid4()
    kid, blob = cipher.encrypt(api_key, context=_context(ref_id))  # encrypt BEFORE the write: no cipher = nothing stored
    await conn.execute(
        text("""insert into secret_refs (id, project_id, name, ciphertext, encryption_key_id, key_hint, secret_updated_at,
                created_by) values (:i, null, :n, :c, :k, :h, now(), :a)"""),
        {"i": ref_id, "n": f"llm-{cfg_id}", "c": blob, "k": kid, "h": key_hint(api_key), "a": actor},
    )
    return ref_id


async def _store_key(conn: AsyncConnection, cipher: CredentialCipher, ref_id: UUID, api_key: str) -> None:
    kid, blob = cipher.encrypt(api_key, context=_context(ref_id))
    await conn.execute(
        text("""update secret_refs set ciphertext = :c, encryption_key_id = :k, key_hint = :h, secret_updated_at = now(),
                vault_secret_name = null where id = :i"""),
        {"c": blob, "k": kid, "h": key_hint(api_key), "i": ref_id},
    )


async def load_api_key(conn: AsyncConnection, cipher: CredentialCipher, cfg_id: UUID) -> str | None:
    """The decrypted key of one configuration. The ONLY way any component (API, worker, CLI) obtains a provider key.
    None only for a keyless configuration of a provider whose auth is optional; a keyed provider without a key raises."""
    row = (
        await conn.execute(
            text(
                "select l.provider, l.secret_ref_id, s.ciphertext, s.encryption_key_id from llm_configurations l "
                "left join secret_refs s on s.id = l.secret_ref_id where l.id = :i"
            ),
            {"i": cfg_id},
        )
    ).first()
    if row is None:
        raise NotFoundError("not found")
    provider, ref_id, blob, kid = row
    if ref_id is None:
        d = REGISTRY.get(provider)
        if d is not None and d.auth == "optional":
            return None
        raise CredentialMissingError("this configuration has no API key; set one with PATCH apiKey")
    if blob is None:
        raise CredentialMissingError("this configuration has no API key; set one with PATCH apiKey")
    return cipher.decrypt(kid, blob, context=_context(ref_id))


async def reencrypt_all(conn: AsyncConnection, cipher: CredentialCipher) -> int:
    """Key rotation: re-encrypt every database-held credential that is not under the active key. Idempotent."""
    rows = (
        await conn.execute(
            text(
                "select id, ciphertext, encryption_key_id from secret_refs "
                "where ciphertext is not null and encryption_key_id <> :k"
            ),
            {"k": cipher.active_key_id},
        )
    ).all()
    for ref_id, blob, kid in rows:
        plain = cipher.decrypt(kid, blob, context=_context(ref_id))
        new_kid, new_blob = cipher.encrypt(plain, context=_context(ref_id))
        await conn.execute(
            text("update secret_refs set ciphertext = :c, encryption_key_id = :k where id = :i"),
            {"c": new_blob, "k": new_kid, "i": ref_id},
        )
    await conn.commit()
    return len(rows)


async def _used_by(conn: AsyncConnection, cfg_id: UUID) -> int:
    return (
        await conn.execute(
            text("""
        select (select count(*) from agents where llm_configuration_id = :c and deleted_at is null)
             + (select count(*) from project_settings where default_llm_configuration_id = :c)"""),
            {"c": cfg_id},
        )
    ).scalar_one()


def _public(r, used: int) -> dict[str, Any]:
    d = REGISTRY.get(r["provider"])
    return {
        "id": r["id"],
        "name": r["name"],
        "provider": r["provider"],
        "provider_display_name": d.display_name if d else r["provider"],
        "auth_mode": d.auth if d else "required",
        "request_timeout_seconds": r["request_timeout_seconds"],
        "base_url": r["base_url"],
        "models_path": r["models_path"],
        "api_key_header": r["api_key_header"],
        "api_key_prefix": r["api_key_prefix"],
        "additional_headers": r["additional_headers"],
        "revision": r["revision"],
        "row_version": r["row_version"],
        "secret_configured": bool(r["secret_configured"]),
        "api_key_hint": r["key_hint"],
        "api_key_updated_at": r["secret_updated_at"],
        "used_by_agents": used,
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


async def _row(conn: AsyncConnection, cfg_id: UUID):
    stmt = text(f"select {_COLS} from {_FROM} where l.id = :i")  # noqa: S608  (_COLS/_FROM are module constants)
    r = (await conn.execute(stmt, {"i": cfg_id})).mappings().first()
    if r is None:
        raise NotFoundError("not found")
    return r


async def get_config(conn: AsyncConnection, cfg_id: UUID) -> dict[str, Any]:
    r = await _row(conn, cfg_id)
    return _public(r, await _used_by(conn, cfg_id))


async def list_configs(conn: AsyncConnection, limit: int, after: tuple[Any, UUID] | None) -> list[dict[str, Any]]:
    rows = (
        (
            await conn.execute(
                text(f"""
        select {_COLS} from {_FROM}
        where (cast(:ts as timestamptz) is null or (l.created_at, l.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
        order by l.created_at, l.id limit :n"""),  # noqa: S608
                {
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    return [_public(r, 0) for r in rows]


def _validated(provider: str, base_url: str, models_path: str | None, headers: dict[str, str]):
    profile = validate_provider(provider)
    validate_base_url(provider, base_url)
    path = validate_models_path(models_path)
    if (path or profile.models_path) is None:
        raise ValidationFailedError(f"modelsPath is required for provider '{provider}'")
    return profile, path, validate_additional_headers(headers)


async def create_config(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    egress: EgressPolicy,
    *,
    actor: UUID,
    name: str,
    provider: str,
    base_url: str,
    models_path: str | None,
    api_key_header: str | None,
    api_key_prefix: str | None,
    additional_headers: dict[str, str],
    api_key: str | None,
    request_timeout_seconds: int | None = None,
    request_id: str | None = None,
) -> UUID:
    descriptor, _, _ = _validated(provider, base_url, models_path, additional_headers)
    api_key = _key_for(descriptor, api_key)
    timeout = _checked_timeout(egress, request_timeout_seconds)
    await egress.validate(base_url)
    cfg_id = uuid.uuid4()
    try:
        # Encrypt BEFORE any write: without a configured cipher nothing is stored (503); there is never a plaintext fallback.
        ref_id = await _insert_secret(conn, cipher, cfg_id=cfg_id, actor=actor, api_key=api_key) if api_key else None
        await conn.execute(
            text("""
            insert into llm_configurations (id, name, provider, base_url, models_path, api_key_header, api_key_prefix,
                additional_headers, secret_ref_id, request_timeout_seconds, created_by, updated_by)
            values (:i, :n, :p, :b, :mp, :h, :pre, cast(:ah as jsonb), :s, :t, :a, :a)"""),
            {
                "i": cfg_id,
                "n": name.strip(),
                "p": provider,
                "b": base_url,
                "mp": models_path,
                "h": api_key_header,
                "pre": api_key_prefix,
                "ah": json.dumps(additional_headers),
                "s": ref_id,
                "t": timeout,
                "a": actor,
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"an LLM configuration named '{name}' already exists") from None
    try:  # one transaction: configuration, encrypted credential and audit row commit together or not at all
        await audit_service.record(
            conn,
            actor=actor,
            action="llm_configuration.create",
            target_type="llm_configuration",
            target_id=str(cfg_id),
            request_id=request_id,
            details={
                "name": name,
                "provider": provider,
                "baseUrl": base_url,
                "keyHint": key_hint(api_key) if api_key else None,
                "keyless": api_key is None,
            },
        )
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
    return cfg_id


async def update_config(
    conn: AsyncConnection,
    cipher: CredentialCipher,
    egress: EgressPolicy,
    *,
    actor: UUID,
    cfg_id: UUID,
    expected_version: int,
    fields: dict[str, Any],
    api_key: str | None,
    remove_api_key: bool = False,
    request_id: str | None = None,
) -> int:
    if api_key is not None:
        api_key = _checked_key(api_key)  # validated BEFORE anything is written
    r = await _row(conn, cfg_id)
    if r["row_version"] != expected_version:
        raise PreconditionFailedError("configuration was modified by someone else")
    merged = {
        k: fields.get(k, r[k])
        for k in (
            "name",
            "provider",
            "base_url",
            "models_path",
            "api_key_header",
            "api_key_prefix",
            "additional_headers",
            "request_timeout_seconds",
        )
    }
    descriptor, _, _ = _validated(merged["provider"], merged["base_url"], merged["models_path"], merged["additional_headers"])
    if remove_api_key and (api_key is not None or descriptor.auth == "required"):
        raise ValidationFailedError(f"the API key of a {descriptor.display_name} configuration cannot be removed")
    _checked_timeout(egress, merged["request_timeout_seconds"])
    if "base_url" in fields:
        await egress.validate(merged["base_url"])
    try:
        new_version = (
            await conn.execute(
                text("""
            update llm_configurations set name = :n, provider = :p, base_url = :b, models_path = :mp, api_key_header = :h,
                api_key_prefix = :pre, additional_headers = cast(:ah as jsonb), request_timeout_seconds = :t, updated_by = :a,
                revision = revision + :bump, row_version = row_version + 1
            where id = :i and row_version = :v returning row_version"""),
                {
                    "n": merged["name"],
                    "p": merged["provider"],
                    "b": merged["base_url"],
                    "mp": merged["models_path"],
                    "h": merged["api_key_header"],
                    "pre": merged["api_key_prefix"],
                    "ah": json.dumps(merged["additional_headers"]),
                    "t": merged["request_timeout_seconds"],
                    "a": actor,
                    "i": cfg_id,
                    "v": expected_version,
                    "bump": 1,
                },
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("an LLM configuration with that name already exists") from None
    if api_key is not None and r["secret_ref_id"] is not None:  # replacement: overwritten in the same transaction
        await _store_key(conn, cipher, r["secret_ref_id"], api_key)
    elif api_key is not None:  # a keyless configuration gets its first key
        ref_id = await _insert_secret(conn, cipher, cfg_id=cfg_id, actor=actor, api_key=api_key)
        await conn.execute(text("update llm_configurations set secret_ref_id = :s where id = :i"), {"s": ref_id, "i": cfg_id})
    elif remove_api_key and r["secret_ref_id"] is not None:  # the credential itself is deleted, not just unlinked
        await conn.execute(text("update llm_configurations set secret_ref_id = null where id = :i"), {"i": cfg_id})
        await conn.execute(text("delete from secret_refs where id = :i"), {"i": r["secret_ref_id"]})
    await audit_service.record(
        conn,
        actor=actor,
        action="llm_configuration.update",
        target_type="llm_configuration",
        target_id=str(cfg_id),
        request_id=request_id,
        details={
            "fields": sorted(fields),
            "keyRotated": api_key is not None,
            "keyRemoved": remove_api_key,
            **({"keyHint": key_hint(api_key)} if api_key is not None else {}),
        },
    )
    await conn.commit()
    return new_version


async def delete_config(conn: AsyncConnection, *, actor: UUID, cfg_id: UUID, request_id: str | None = None) -> None:
    """Deleting the configuration deletes its secret_refs row, i.e. the encrypted key itself."""
    r = await _row(conn, cfg_id)
    if await _used_by(conn, cfg_id):
        raise ConflictError("configuration is used by agents or projects (llm_configuration.in_use)")
    await conn.execute(text("delete from llm_configurations where id = :i"), {"i": cfg_id})
    if r["secret_ref_id"] is not None:
        await conn.execute(text("delete from secret_refs where id = :i"), {"i": r["secret_ref_id"]})
    await audit_service.record(
        conn,
        actor=actor,
        action="llm_configuration.delete",
        target_type="llm_configuration",
        target_id=str(cfg_id),
        request_id=request_id,
        details={"name": r["name"]},
    )
    await conn.commit()


def auth_headers(r, d: ProviderDescriptor, key: str | None) -> dict[str, str]:
    """Headers for a plain-HTTP call to the provider (discovery, connection test). No credential header when keyless."""
    headers = {**r["additional_headers"], **d.static_headers}
    if key is not None:
        prefix = r["api_key_prefix"] if r["api_key_prefix"] is not None else d.auth_prefix
        headers[r["api_key_header"] or d.auth_header] = f"{prefix}{key}"
    return headers


async def _request(conn: AsyncConnection, cipher: CredentialCipher, egress: EgressPolicy, cfg_id: UUID):
    r = await _row(conn, cfg_id)
    d = validate_provider(r["provider"])
    key = await load_api_key(conn, cipher, cfg_id)
    path = r["models_path"] or d.models_path or ""  # _validated() guarantees one of them at save time
    query = f"?{d.models_query}" if d.models_query and "?" not in path else ""
    return r, auth_headers(r, d, key), r["base_url"].rstrip("/") + path + query


_LIMIT_REASONS = {"timeout": "timeout", "total_timeout": "timeout", "connection_failed": "unreachable"}
_STATUS_REASONS = {401: "auth_failed", 403: "auth_failed", 404: "not_found", 408: "timeout", 429: "rate_limited"}


async def test_connection(conn: AsyncConnection, cipher: CredentialCipher, egress: EgressPolicy, cfg_id: UUID) -> dict[str, Any]:
    """Result carries no upstream body, header or address: ok / latency / status class / a categorized reason / model count.
    The probe is the provider's own discovery request, so a pass proves the API (not just the port) answers."""
    r, headers, url = await _request(conn, cipher, egress, cfg_id)
    started = time.monotonic()

    def result(ok: bool, status_class: str, reason: str | None, count: int | None = None) -> dict[str, Any]:
        latency = int((time.monotonic() - started) * 1000)
        return {"ok": ok, "latency_ms": latency, "status_class": status_class, "reason": reason, "model_count": count}

    try:
        resp = await egress.fetch("GET", url, headers=headers)
    except EgressDeniedError as e:
        return result(False, "egress_denied", "dns_failure" if e.reason == "dns_failure" else f"egress_denied:{e.reason}")
    except EgressLimitError as e:
        return result(False, e.reason, _LIMIT_REASONS.get(e.reason, e.reason))
    status_class = f"{resp.status // 100}xx"
    if not 200 <= resp.status < 300:
        return result(
            False, status_class, _STATUS_REASONS.get(resp.status, "upstream_error" if resp.status >= 500 else "rejected")
        )
    try:
        count: int | None = len(PARSERS[validate_provider(r["provider"]).discovery](resp.body))
    except DomainError:  # reachable and authorised (2xx) but not a listing we understand: ok stays status-based
        count = None
    return result(True, status_class, None, count)


def _parse_models(body: bytes) -> list[tuple[str, str | None]]:
    """Compatibility shim (operator probe): the OpenAI/Anthropic `data[]` listing as (model id, display name) pairs."""
    return [(m.model_id, m.display_name) for m in parse_openai_data(body)]
