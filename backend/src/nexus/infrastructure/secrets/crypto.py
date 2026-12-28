"""Application-level encryption of credentials stored in PostgreSQL (LLM provider API keys).

* AES-256-GCM (authenticated): a modified or swapped ciphertext fails to decrypt instead of yielding garbage.
* A fresh random 96-bit nonce per encryption. Stored blob = version byte || nonce || ciphertext+tag.
* Associated data binds a ciphertext to the row that owns it (`context`), so copying one row's ciphertext into
  another row does not decrypt.
* Keyring from CREDENTIAL_ENCRYPTION_KEYS = "<key-id>:<base64 32 bytes>[,<key-id>:<base64 32 bytes>...]".
  The FIRST entry encrypts; every entry decrypts (rotation: put the new key first, run
  `nexus credentials reencrypt`, then remove the old key).
* No error message ever contains a key, a plaintext, a ciphertext or the cryptography library's own text.
"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from nexus.application.ports import CredentialDecryptionError, CredentialEncryptionUnavailableError
from nexus.core.keyring import generate_key, parse_keyring

_VERSION = b"\x01"
_NONCE_BYTES = 12
_AAD_PREFIX = b"nexus-credential-v1:"


class AesGcmCredentialCipher:
    def __init__(self, keyring: list[tuple[str, bytes]]) -> None:
        if not keyring:
            raise ValueError("at least one key is required")
        self._active = keyring[0][0]
        self._keys = {kid: AESGCM(key) for kid, key in keyring}

    @classmethod
    def from_text(cls, raw: str) -> "AesGcmCredentialCipher":
        return cls(parse_keyring(raw))

    @property
    def active_key_id(self) -> str:
        return self._active

    def __repr__(self) -> str:  # never shows key material
        return f"AesGcmCredentialCipher(active={self._active!r}, keys={len(self._keys)})"

    @staticmethod
    def _aad(context: str) -> bytes:
        return _AAD_PREFIX + context.encode()

    def encrypt(self, plaintext: str, *, context: str) -> tuple[str, bytes]:
        nonce = os.urandom(_NONCE_BYTES)
        sealed = self._keys[self._active].encrypt(nonce, plaintext.encode(), self._aad(context))
        return self._active, _VERSION + nonce + sealed

    def decrypt(self, key_id: str, blob: bytes, *, context: str) -> str:
        aead = self._keys.get(key_id)
        if aead is None:
            raise CredentialDecryptionError("credential was encrypted with a key that is not configured")
        blob = bytes(blob)
        if len(blob) < 1 + _NONCE_BYTES + 16 or blob[:1] != _VERSION:
            raise CredentialDecryptionError("stored credential is malformed")
        try:
            return aead.decrypt(blob[1 : 1 + _NONCE_BYTES], blob[1 + _NONCE_BYTES :], self._aad(context)).decode()
        except (InvalidTag, UnicodeDecodeError):
            raise CredentialDecryptionError("stored credential could not be decrypted") from None


class UnconfiguredCredentialCipher:
    """Stands in when CREDENTIAL_ENCRYPTION_KEYS is empty (allowed only in local/test): the API starts, but storing or reading a
    provider credential is a clear 503 instead of a silent plaintext fallback."""

    active_key_id = ""

    def encrypt(self, plaintext: str, *, context: str) -> tuple[str, bytes]:  # noqa: ARG002
        raise CredentialEncryptionUnavailableError("credential encryption is not configured (CREDENTIAL_ENCRYPTION_KEYS)")

    def decrypt(self, key_id: str, blob: bytes, *, context: str) -> str:  # noqa: ARG002
        raise CredentialEncryptionUnavailableError("credential encryption is not configured (CREDENTIAL_ENCRYPTION_KEYS)")


def cipher_from_settings(settings) -> AesGcmCredentialCipher | UnconfiguredCredentialCipher:
    raw = settings.credential_encryption_keys.get_secret_value()
    return AesGcmCredentialCipher.from_text(raw) if raw.strip() else UnconfiguredCredentialCipher()


__all__ = ["AesGcmCredentialCipher", "UnconfiguredCredentialCipher", "cipher_from_settings", "generate_key", "parse_keyring"]
