"""Checkpoint signing keys: ONE source for every API instance and worker that shares a database.

* The signing key is derived (HKDF-SHA256, domain separated) from CREDENTIAL_ENCRYPTION_KEYS, the keyring every node
  already needs in order to read the LLM credentials stored in that database (in staging/production it comes from the
  deployment's secret management). Nothing is generated per machine and no key is ever written to the database.
* The key id of the keyring entry is the key VERSION. The first entry signs; every entry verifies. A signature also
  carries a short fingerprint of its key, so "this node has a different key" is told apart from "the data was altered".
* A signature binds the owner of the checkpoint (run, project, workflow, user) as well as its content.
* Older signatures (a bare 32-byte HMAC made with the `checkpoint-hmac` secret) are VERIFY ONLY.

No error or log message contains key material.
"""

import hashlib
import hmac
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

import structlog
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from nexus.application.ports import SecretNotFoundError, SecretStore
from nexus.core.config import Settings
from nexus.core.errors import DomainError
from nexus.core.keyring import parse_keyring

log = structlog.get_logger()

LEGACY = "legacy"
_SCHEME = b"v2"
_MAC_BYTES = 32
_MIN_LEGACY_KEY = 32
_DERIVE_INFO = b"nexus-checkpoint-signing-v2"


class CheckpointIntegrityError(DomainError):
    """The signature does not match: the checkpoint is not what was written. It is never deserialised."""

    code = "checkpoint.integrity_failed"
    status_hint = 500


class CheckpointKeyUnavailableError(DomainError):
    """This node does not hold the key that signed the checkpoint, so it can say nothing about it. Never deserialised;
    another node (or a corrected keyring) may be able to verify it."""

    code = "checkpoint.key_unavailable"
    status_hint = 500


@dataclass(frozen=True)
class CheckpointContext:
    """Who a run's checkpoints belong to."""

    run_id: UUID
    project_id: UUID
    workflow_id: UUID
    user_id: UUID


def _derive(master: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_DERIVE_INFO).derive(master)


def _fingerprint(key: bytes) -> str:
    return hmac.new(key, b"nexus-checkpoint-key-fingerprint", hashlib.sha256).hexdigest()[:12]


def _framed(*parts: bytes) -> bytes:
    """Length-prefixed, so no two different field lists produce the same message."""
    return b"".join(len(p).to_bytes(8, "big") + p for p in parts)


def _message(kid: str, ctx: CheckpointContext, checkpoint_id: str, workflow_name: str, payload: bytes) -> bytes:
    owner = (str(v).encode() for v in (ctx.run_id, ctx.project_id, ctx.workflow_id, ctx.user_id))
    return _framed(_SCHEME, kid.encode(), *owner, checkpoint_id.encode(), workflow_name.encode(), payload)


def _legacy_mac(key: bytes, run_id: UUID, checkpoint_id: str, workflow_name: str, payload: bytes) -> bytes:
    msg = b"\x00".join([str(run_id).encode(), checkpoint_id.encode(), workflow_name.encode(), payload])
    return hmac.new(key, msg, hashlib.sha256).digest()


class CheckpointKeyring:
    def __init__(self, keyring: Sequence[tuple[str, bytes]], legacy_keys: Sequence[bytes] = ()) -> None:
        if not keyring:
            raise CheckpointKeyUnavailableError("no checkpoint signing key is configured (CREDENTIAL_ENCRYPTION_KEYS)")
        self._keys = {kid: _derive(master) for kid, master in keyring}
        self.active_key_id = keyring[0][0]
        self._legacy = tuple(k for k in legacy_keys if len(k) >= _MIN_LEGACY_KEY)

    def __repr__(self) -> str:  # never shows key material
        return f"CheckpointKeyring(active={self.active_key_id!r}, keys={len(self._keys)}, legacy={len(self._legacy)})"

    def describe(self) -> dict[str, object]:
        """Safe to log: ids and one-way fingerprints. Two nodes that agree here can verify each other."""
        return {
            "active_key_id": self.active_key_id,
            "key_fingerprints": {kid: _fingerprint(k) for kid, k in self._keys.items()},
            "legacy_verification": bool(self._legacy),
        }

    def sign(self, ctx: CheckpointContext, checkpoint_id: str, workflow_name: str, payload: bytes) -> bytes:
        kid = self.active_key_id
        key = self._keys[kid]
        mac = hmac.new(key, _message(kid, ctx, checkpoint_id, workflow_name, payload), hashlib.sha256).digest()
        return b":".join([_SCHEME, kid.encode(), _fingerprint(key).encode(), b""]) + mac

    def verify(self, ctx: CheckpointContext, checkpoint_id: str, workflow_name: str, payload: bytes, stored: bytes) -> str:
        """Returns the key id that verified (or LEGACY). Raises otherwise; comparison is constant time."""
        if len(stored) == _MAC_BYTES:
            for key in self._legacy:
                if hmac.compare_digest(_legacy_mac(key, ctx.run_id, checkpoint_id, workflow_name, payload), stored):
                    return LEGACY
            # A bare MAC names no key: it may have been signed on another machine, so this node cannot judge it.
            raise CheckpointKeyUnavailableError(f"checkpoint {checkpoint_id} was signed with an older key not held here")
        header, mac = stored[:-_MAC_BYTES].split(b":"), stored[-_MAC_BYTES:]
        if len(header) != 4 or header[0] != _SCHEME or header[3] != b"":
            raise CheckpointIntegrityError(f"checkpoint {checkpoint_id} failed integrity verification")
        kid, fp = header[1].decode("ascii", "replace"), header[2].decode("ascii", "replace")
        held = self._keys.get(kid)
        if held is None or _fingerprint(held) != fp:
            raise CheckpointKeyUnavailableError(f"checkpoint {checkpoint_id} was signed with key '{kid}', not held here")
        expected = hmac.new(held, _message(kid, ctx, checkpoint_id, workflow_name, payload), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, mac):
            raise CheckpointIntegrityError(f"checkpoint {checkpoint_id} failed integrity verification")
        return kid


async def load_checkpoint_keyring(settings: Settings, secrets: SecretStore) -> CheckpointKeyring:
    """The older `checkpoint-hmac` secret is optional and only ever used to verify checkpoints written before v2."""
    legacy: list[bytes] = []
    try:
        legacy.append((await secrets.get(settings.checkpoint_hmac_secret_name)).encode())
    except SecretNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001 - optional: never print store details
        log.warning("checkpoint_legacy_key_unreadable", error_type=type(e).__name__)
    return CheckpointKeyring(parse_keyring(settings.credential_encryption_keys.get_secret_value()), legacy)
