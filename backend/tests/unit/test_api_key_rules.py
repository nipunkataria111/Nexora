import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain import api_keys as k

KNOWN = frozenset(
    {"run:create", "run:read", "agent:read", "api_key:manage", "member:manage", "role:assign", "project:update", "project:delete"}
)

FORBIDDEN = [
    "api_key:manage",
    "member:manage",
    "project:delete",
    "project:update",
    "role:assign",
]  # hard-coded on purpose: never derive expectations from the thing under test


def test_generated_tokens_have_the_issued_shape_and_never_collide():
    seen = {k.generate().token for _ in range(200)}
    assert len(seen) == 200
    for t in seen:
        assert t.startswith("nxs_") and k.parse(t) is not None and len(t) == 4 + 8 + 1 + 43


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "nxs_",
        "nxs_abcdefgh_short",
        "xxx_abcdefgh_" + "A" * 43,
        "nxs_ABCDEFGH_" + "A" * 43,
        "nxs_abcdefgh_" + "A" * 44,
        "nxs_abcdefg_" + "A" * 43,
        "nxs_abcdefgh_" + "A" * 42 + "!",
        "nxs_abcdefgh_" + "A" * 43 + "\n",
        " nxs_abcdefgh_" + "A" * 43,
        "Bearer nxs_abcdefgh_" + "A" * 43,
        "nxs_abcdefgh_" + "A" * 43 + "x" * 100,
    ],
)
def test_anything_but_the_exact_shape_is_rejected_before_lookup(bad):
    assert k.parse(bad) is None


def test_parse_round_trips():
    n = k.generate()
    assert k.parse(n.token) == (n.prefix, n.secret)


def test_hmac_is_keyed_and_constant_time_comparable():
    n = k.generate()
    stored = k.digest("pepper-1", n.secret)
    assert len(stored) == 32 and k.matches("pepper-1", n.secret, stored)
    assert not k.matches("pepper-2", n.secret, stored)  # a different pepper never validates
    assert not k.matches("pepper-1", n.secret + "x", stored)
    assert not k.matches("pepper-1", k.generate().secret, stored)
    assert n.secret.encode() not in stored and n.secret not in stored.hex()


def test_request_validation():
    name, scopes, ttl = k.validate_request(
        " ci ", ["run:read", "run:create", "run:read"], 30, known_project_scopes=KNOWN, forbidden_scopes=frozenset(FORBIDDEN)
    )
    assert (name, scopes, ttl.days) == ("ci", ["run:create", "run:read"], 30)  # trimmed, de-duplicated, sorted
    for bad in (
        dict(name="", scopes=["run:read"], days=1),
        dict(name="x" * 121, scopes=["run:read"], days=1),
        dict(name="a\x01", scopes=["run:read"], days=1),
        dict(name="a", scopes=[], days=1),
        dict(name="a", scopes="run:read", days=1),
        dict(name="a", scopes=[1], days=1),
        dict(name="a", scopes=["nope:x"], days=1),
        dict(name="a", scopes=["run:read"], days=0),
        dict(name="a", scopes=["run:read"], days=366),
        dict(name="a", scopes=["run:read"], days=None),
        dict(name="a", scopes=["run:read"], days=True),
        dict(name="a", scopes=["run:read"], days=1.5),
    ):
        with pytest.raises(ValidationFailedError):
            k.validate_request(
                bad["name"], bad["scopes"], bad["days"], known_project_scopes=KNOWN, forbidden_scopes=frozenset(FORBIDDEN)
            )
    assert (
        k.validate_request("a", ["run:read"], 365, known_project_scopes=KNOWN, forbidden_scopes=frozenset(FORBIDDEN))[2].days
        == 365
    )


@pytest.mark.parametrize("scope", FORBIDDEN)
def test_a_key_can_never_hold_identity_or_project_lifecycle_power(scope):
    with pytest.raises(ValidationFailedError, match="may not hold"):
        k.validate_request("a", ["run:read", scope], 1, known_project_scopes=KNOWN, forbidden_scopes=frozenset(FORBIDDEN))
