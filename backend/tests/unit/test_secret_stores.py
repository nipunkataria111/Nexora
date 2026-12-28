import os
import stat
from types import SimpleNamespace

import pytest

from nexus.application.ports import SecretNotFoundError, SecretStoreError
from nexus.infrastructure.secrets.stores import FileSecretStore, InMemorySecretStore, KeyVaultSecretStore


@pytest.mark.parametrize("name", ["../etc/passwd", "a/b", "a b", "", "x" * 128, "a.b", "a\\b", "ключ", "a\nb"])
async def test_invalid_secret_names_rejected_by_every_adapter(tmp_path, name):
    for store in (InMemorySecretStore(), FileSecretStore(tmp_path / "s", "test"), KeyVaultSecretStore(client=SimpleNamespace())):
        with pytest.raises(SecretStoreError):
            await store.put(name, "v")


async def test_file_store_roundtrip_permissions_and_delete(tmp_path):
    s = FileSecretStore(tmp_path / "s", "local")
    await s.put("llm-1", "value-1")
    assert await s.get("llm-1") == "value-1"
    p = tmp_path / "s" / "llm-1"
    if os.name == "posix":  # Windows has no owner/group/other mode bits
        assert stat.S_IMODE(p.stat().st_mode) == 0o600 and stat.S_IMODE((tmp_path / "s").stat().st_mode) == 0o700
    await s.put("llm-1", "value-2")  # overwrite = rotation
    assert await s.get("llm-1") == "value-2"
    await s.delete("llm-1")
    await s.delete("llm-1")  # idempotent
    with pytest.raises(SecretNotFoundError):
        await s.get("llm-1")


@pytest.mark.parametrize("env", ["staging", "production"])
def test_file_store_refuses_non_local_environments(tmp_path, env):
    with pytest.raises(SecretStoreError):
        FileSecretStore(tmp_path / "s", env)


class FakeVault:
    def __init__(self):
        self.data = {}
        self.fail = None

    async def set_secret(self, name, value):
        if self.fail:
            raise self.fail
        self.data[name] = value

    async def get_secret(self, name):
        if self.fail:
            raise self.fail
        if name not in self.data:
            raise type("ResourceNotFoundError", (Exception,), {})("secret https://vault.example/secrets/x not found")
        return SimpleNamespace(value=self.data[name])

    async def delete_secret(self, name):
        if self.fail:
            raise self.fail
        self.data.pop(name, None)


async def test_key_vault_adapter_roundtrip_and_not_found_mapping():
    s = KeyVaultSecretStore(client=FakeVault())
    await s.put("llm-1", "v")
    assert await s.get("llm-1") == "v"
    await s.delete("llm-1")
    with pytest.raises(SecretNotFoundError) as e:
        await s.get("llm-1")
    assert "vault.example" not in str(e.value)


async def test_key_vault_errors_never_leak_vendor_detail():
    vault = FakeVault()
    vault.fail = RuntimeError("401 from https://myvault.vault.azure.net/secrets/llm-1?api-version=7.4 request-id abc")
    s = KeyVaultSecretStore(client=vault)
    for call in (lambda: s.put("llm-1", "v"), lambda: s.get("llm-1"), lambda: s.delete("llm-1")):
        with pytest.raises(SecretStoreError) as e:
            await call()
        assert "vault.azure.net" not in str(e.value) and "request-id" not in str(e.value) and e.value.__cause__ is None
