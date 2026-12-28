import asyncio

from pydantic import SecretStr

from nexus import cli
from nexus.core.config import get_settings
from nexus.infrastructure.secrets.stores import InMemorySecretStore


async def test_init_checkpoint_key_creates_a_strong_key_once_and_never_overwrites():
    store = InMemorySecretStore()
    assert await cli.init_checkpoint_key(store, "checkpoint-hmac") is True
    first = store.values["checkpoint-hmac"]
    assert len(first) == 64 and int(first, 16) >= 0  # 32 random bytes, hex
    assert await cli.init_checkpoint_key(store, "checkpoint-hmac") is False
    assert store.values["checkpoint-hmac"] == first  # rotating would orphan every checkpoint


def test_cli_never_prints_the_key(monkeypatch, capsys):
    store = InMemorySecretStore()
    monkeypatch.setattr("nexus.bootstrap.default_secret_store", lambda s: store)
    assert cli.main(["keys", "init-checkpoint"]) == 0
    out = capsys.readouterr()
    assert store.values["checkpoint-hmac"] not in out.out + out.err and "created" in out.out
    assert cli.main(["keys", "init-checkpoint"]) == 0
    assert "already exists" in capsys.readouterr().out


def test_pepper_cli_creates_once_never_overwrites_and_never_prints(monkeypatch, capsys):
    store = InMemorySecretStore()
    monkeypatch.setattr("nexus.bootstrap.default_secret_store", lambda s: store)
    assert cli.main(["keys", "init-api-pepper"]) == 0
    out = capsys.readouterr()
    pepper = store.values["api-key-pepper"]
    assert len(pepper) >= 32 and pepper not in out.out + out.err and "created" in out.out
    assert "checkpoint-hmac" not in store.values  # a different secret, untouched
    assert cli.main(["keys", "init-api-pepper"]) == 0
    assert (
        "already exists" in capsys.readouterr().out and store.values["api-key-pepper"] == pepper
    )  # rotating would kill every key


def test_worker_refuses_to_start_without_the_shared_keyring(monkeypatch, capsys):
    from nexus.worker import __main__ as w

    store = InMemorySecretStore()
    store.values["checkpoint-hmac"] = "m" * 40  # a machine-local key file is no longer enough to sign checkpoints
    monkeypatch.setattr(w, "default_secret_store", lambda s: store)
    monkeypatch.setattr(
        w, "get_settings", lambda: get_settings().model_copy(update={"credential_encryption_keys": SecretStr("")})
    )
    monkeypatch.setattr(w, "verify_settings", lambda s: None)
    assert asyncio.run(w.main()) == 2
    err = capsys.readouterr().err
    assert "checkpoint signing key" in err and "CREDENTIAL_ENCRYPTION_KEYS" in err and "m" * 40 not in err
