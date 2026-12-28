"""Checkpoint signatures: shared across nodes, versioned by key id, bound to the owner, safe to describe."""

import dataclasses
import uuid

import pytest
from pydantic import SecretStr

from nexus.core.config import get_settings
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from nexus.maf.checkpoint_keys import (
    LEGACY,
    CheckpointContext,
    CheckpointIntegrityError,
    CheckpointKeyring,
    CheckpointKeyUnavailableError,
    _legacy_mac,
    load_checkpoint_keyring,
)

K1, K2 = b"1" * 32, b"2" * 32
CTX = CheckpointContext(*(uuid.uuid4() for _ in range(4)))
ARGS = (CTX, "cp1", "wf", b"payload")


def ring(*entries, legacy=()):
    return CheckpointKeyring(list(entries), legacy)


def test_a_signature_from_one_node_verifies_on_another_with_the_same_keyring():
    assert ring(("k1", K1)).verify(*ARGS, ring(("k1", K1)).sign(*ARGS)) == "k1"


@pytest.mark.parametrize("field", ["run_id", "project_id", "workflow_id", "user_id"])
def test_a_signature_is_bound_to_each_part_of_the_owner(field):
    mac = ring(("k1", K1)).sign(*ARGS)
    other = dataclasses.replace(CTX, **{field: uuid.uuid4()})
    with pytest.raises(CheckpointIntegrityError):
        ring(("k1", K1)).verify(other, "cp1", "wf", b"payload", mac)


@pytest.mark.parametrize("args", [("cp2", "wf", b"payload"), ("cp1", "other", b"payload"), ("cp1", "wf", b"payloaX")])
def test_altered_content_is_an_integrity_failure(args):
    r = ring(("k1", K1))
    with pytest.raises(CheckpointIntegrityError):
        r.verify(CTX, *args, r.sign(*ARGS))


def test_altered_mac_or_header_never_verifies():
    r = ring(("k1", K1))
    mac = r.sign(*ARGS)
    with pytest.raises(CheckpointIntegrityError):
        r.verify(*ARGS, mac[:-1] + bytes([mac[-1] ^ 1]))
    with pytest.raises(CheckpointIntegrityError):
        r.verify(*ARGS, b"junk" * 20)


def test_rotation_signs_with_the_first_key_and_verifies_with_all():
    old = ring(("k1", K1)).sign(*ARGS)
    rotated = ring(("k2", K2), ("k1", K1))
    assert rotated.verify(*ARGS, old) == "k1" and rotated.verify(*ARGS, rotated.sign(*ARGS)) == "k2"
    with pytest.raises(CheckpointKeyUnavailableError):  # old key removed
        ring(("k2", K2)).verify(*ARGS, old)


def test_the_same_key_id_with_a_different_key_is_reported_as_unavailable_not_tampering():
    with pytest.raises(CheckpointKeyUnavailableError):
        ring(("k1", K2)).verify(*ARGS, ring(("k1", K1)).sign(*ARGS))


def test_older_signatures_verify_only_where_the_older_key_is_held():
    legacy = b"L" * 40
    mac = _legacy_mac(legacy, CTX.run_id, "cp1", "wf", b"payload")
    assert ring(("k1", K1), legacy=[legacy]).verify(*ARGS, mac) == LEGACY
    for keys in (ring(("k1", K1)), ring(("k1", K1), legacy=[b"M" * 40])):
        with pytest.raises(CheckpointKeyUnavailableError):
            keys.verify(*ARGS, mac)


def test_nothing_describing_the_keyring_contains_key_material():
    r = ring(("k1", K1), legacy=[b"L" * 40])
    text = repr(r) + str(r.describe())
    assert "k1" in text and "1" * 32 not in text and "L" * 40 not in text and K1.hex() not in text


def test_no_configured_keyring_fails_closed():
    with pytest.raises(CheckpointKeyUnavailableError):
        CheckpointKeyring([])


async def test_the_local_secret_file_is_optional_and_never_the_signing_key():
    s = get_settings().model_copy(update={"credential_encryption_keys": SecretStr("k1:" + "dHR0" * 10 + "dHQ=")})
    with_file, without = InMemorySecretStore(), InMemorySecretStore()
    with_file.values["checkpoint-hmac"] = "m" * 40
    a, b = await load_checkpoint_keyring(s, with_file), await load_checkpoint_keyring(s, without)
    assert b.verify(*ARGS, a.sign(*ARGS)) == "k1"
