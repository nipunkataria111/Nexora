"""Parsing of the credential-encryption keyring (pure, stdlib only, so Settings can validate it at startup).

Format: CREDENTIAL_ENCRYPTION_KEYS = "<key-id>:<base64 32 bytes>[,<key-id>:<base64 32 bytes>...]"; the first entry is active.
Errors name the problem only, never a value."""

import base64
import binascii
import os
import re

_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def parse_keyring(raw: str) -> list[tuple[str, bytes]]:
    entries: list[tuple[str, bytes]] = []
    for part in (p.strip() for p in raw.split(",")):
        if not part:
            continue
        kid, sep, b64 = part.partition(":")
        if not sep or not _KEY_ID.match(kid):
            raise ValueError(
                "each CREDENTIAL_ENCRYPTION_KEYS entry must be '<key-id>:<base64 key>' (key id: letters, digits, _ or -)"
            )
        try:
            std = b64.strip().replace("-", "+").replace("_", "/")  # standard and URL-safe alphabets both accepted
            key = base64.b64decode(std + "=" * (-len(std) % 4), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("a CREDENTIAL_ENCRYPTION_KEYS key is not valid base64") from None
        if len(key) != 32:
            raise ValueError("every CREDENTIAL_ENCRYPTION_KEYS key must be exactly 32 bytes (AES-256)")
        if any(kid == k for k, _ in entries):
            raise ValueError("CREDENTIAL_ENCRYPTION_KEYS key ids must be unique")
        entries.append((kid, key))
    return entries


def generate_key() -> str:
    """A new random 256-bit key in the keyring's (URL-safe base64) form."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
