"""API key rules (pure). Token = `nxs_<prefix>_<secret>`: the prefix is public and indexed, the secret is shown ONCE and only
`HMAC-SHA256(pepper, secret)` is stored. Decisions N-39..N-41 (DECISION_REGISTER.md)."""

import hashlib
import hmac
import re
import secrets as pysecrets
from dataclasses import dataclass
from datetime import timedelta

from nexus.core.errors import ValidationFailedError

TOKEN_PREFIX = "nxs_"  # noqa: S105  # nosec B105 - a public marker, not a secret
IDENTITY_ISSUER = "nexus:api-key"
RESERVED_ROLE_PREFIX = "apikey-"  # per-key project roles; the name prefix is reserved so nobody can forge or list them
MAX_DAYS, MAX_NAME, MAX_SCOPES = 365, 120, 60
_TOKEN = re.compile(r"^nxs_([a-z0-9]{8})_([A-Za-z0-9_-]{43})$")


@dataclass(frozen=True)
class NewKey:
    prefix: str
    secret: str

    @property
    def token(self) -> str:
        return f"{TOKEN_PREFIX}{self.prefix}_{self.secret}"


def generate() -> NewKey:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return NewKey("".join(pysecrets.choice(alphabet) for _ in range(8)), pysecrets.token_urlsafe(32))


def parse(token: str) -> tuple[str, str] | None:
    """(prefix, secret) or None. Strict: anything that is not exactly the issued shape is rejected before any lookup."""
    m = _TOKEN.fullmatch(token) if isinstance(token, str) and len(token) < 80 else None
    return (m.group(1), m.group(2)) if m else None


def digest(pepper: str, secret: str) -> bytes:
    return hmac.new(pepper.encode(), secret.encode(), hashlib.sha256).digest()


def matches(pepper: str, secret: str, stored: bytes) -> bool:
    return hmac.compare_digest(digest(pepper, secret), bytes(stored))


def role_name(key_id: object) -> str:
    return f"{RESERVED_ROLE_PREFIX}{key_id}"


def validate_request(
    name: object, scopes: object, days: object, *, known_project_scopes: frozenset[str], forbidden_scopes: frozenset[str]
) -> tuple[str, list[str], timedelta]:
    """`forbidden_scopes`: the permissions a key may never hold (identities, the project's existence), read from the catalogue
    (`permissions.api_key_allowed`), so that rule is changed in the database and never in code."""
    problems: list[str] = []
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME or any(ord(c) < 32 for c in name):
        problems.append(f"name must be 1-{MAX_NAME} printable characters")
    sc: list[str] = []
    if not isinstance(scopes, list) or not scopes or len(scopes) > MAX_SCOPES or not all(isinstance(s, str) for s in scopes):
        problems.append("scopes must be a non-empty list of permission codes")
    else:
        sc = sorted(set(scopes))
        unknown = [s for s in sc if s not in known_project_scopes]
        forbidden = [s for s in sc if s in forbidden_scopes]
        if unknown:
            problems.append(f"unknown project permissions: {', '.join(unknown)}")
        if forbidden:
            problems.append(f"a key may not hold: {', '.join(forbidden)}")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        problems.append(f"expiresInDays is required (1-{MAX_DAYS}); keys always expire")
    if problems:
        raise ValidationFailedError("; ".join(problems))
    return str(name).strip(), sc, timedelta(days=int(days))  # type: ignore[arg-type]
