"""Local demo sign-in: one fixed identity for people who try the application without a Microsoft Entra tenant.

It exists only while `Settings.demo_login_enabled` is true (ENVIRONMENT=local and AUTH_MODE=local-dev); Settings refuses
`local-dev` in staging/production. Demo tokens go through the same `TokenValidator` as Microsoft tokens, but with their own
issuer, audience and tenant, and an RSA key generated in memory when the API starts. So a demo token is worthless to any other
deployment, a Microsoft token is refused here, and restarting the API ends every demo session. What the demo user may do is
still decided by the application's own roles (`nexus demo seed` makes them the administrator)."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from nexus.infrastructure.auth.jwt_validator import REQUIRED_SCOPE, TokenValidator

DEMO_ISSUER = "urn:nexora:local-demo"
DEMO_AUDIENCE = "urn:nexora:local-demo:api"
DEMO_TENANT = "local-demo"
DEMO_SUBJECT = "demo-user"
DEMO_NAME = "Demo User"
DEMO_EMAIL = "demo@nexora.local"
TOKEN_LIFETIME_SECONDS = 3600


class DemoIdentity:
    """The signing key and the token of the demo user. One per API process."""

    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def signing_key(self, token: str) -> Any:  # noqa: ARG002 - KeyProvider protocol: one key signs every demo token
        return self._key.public_key()

    def issue(self) -> str:
        now = int(time.time())
        claims = {
            "iss": DEMO_ISSUER,
            "aud": DEMO_AUDIENCE,
            "tid": DEMO_TENANT,
            "oid": DEMO_SUBJECT,
            "scp": REQUIRED_SCOPE,
            "name": DEMO_NAME,
            "preferred_username": DEMO_EMAIL,
            "iat": now,
            "nbf": now,
            "exp": now + TOKEN_LIFETIME_SECONDS,
        }
        return jwt.encode(claims, self._key, algorithm="RS256")

    def validator(self) -> TokenValidator:
        return TokenValidator(
            self, issuers=[DEMO_ISSUER], audience=DEMO_AUDIENCE, tenants={DEMO_TENANT}, required_scope=REQUIRED_SCOPE
        )
