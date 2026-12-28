"""SecretStore adapters. Production uses Key Vault (managed identity); the file store is for local development only."""

import asyncio
import os
import re
from pathlib import Path
from typing import Any

from nexus.application.ports import SecretNotFoundError, SecretStoreError

_NAME = re.compile(r"^[A-Za-z0-9-]{1,127}$")  # valid for both Key Vault and the local file store


def check_name(name: str) -> str:
    if not _NAME.match(name):
        raise SecretStoreError("invalid secret name")
    return name


class InMemorySecretStore:
    """Tests only."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def put(self, name: str, value: str) -> None:
        self.values[check_name(name)] = value

    async def get(self, name: str) -> str:
        try:
            return self.values[check_name(name)]
        except KeyError:
            raise SecretNotFoundError("secret not found") from None

    async def delete(self, name: str) -> None:
        self.values.pop(check_name(name), None)


class FileSecretStore:
    """Local development only: one 0600 file per secret in a gitignored directory. Refuses non-local environments."""

    def __init__(self, directory: Path, environment: str) -> None:
        if environment not in ("local", "test"):
            raise SecretStoreError("FileSecretStore is only available in local/test environments")
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, name: str) -> Path:
        return self._dir / check_name(name)

    async def put(self, name: str, value: str) -> None:
        def write() -> None:
            tmp = self._path(name).with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(value)
            os.replace(tmp, self._path(name))

        await asyncio.to_thread(write)

    async def get(self, name: str) -> str:
        p = self._path(name)
        if not p.exists():
            raise SecretNotFoundError("secret not found")
        return await asyncio.to_thread(p.read_text)

    async def delete(self, name: str) -> None:
        await asyncio.to_thread(self._path(name).unlink, True)


class KeyVaultSecretStore:
    """Azure Key Vault via managed identity. `client` is injectable for tests; NOT yet verified against a real vault."""

    def __init__(self, vault_url: str | None = None, client: Any = None) -> None:
        if client is None:
            from azure.identity.aio import DefaultAzureCredential
            from azure.keyvault.secrets.aio import SecretClient

            client = SecretClient(vault_url=vault_url, credential=DefaultAzureCredential())
        self._c = client

    async def put(self, name: str, value: str) -> None:
        try:
            await self._c.set_secret(check_name(name), value)
        except Exception:  # noqa: BLE001  never surface vault/SDK details (they can echo names or request ids)
            raise SecretStoreError("secret store unavailable") from None

    async def get(self, name: str) -> str:
        try:
            return (await self._c.get_secret(check_name(name))).value
        except SecretStoreError:
            raise
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "ResourceNotFoundError":
                raise SecretNotFoundError("secret not found") from None
            raise SecretStoreError("secret store unavailable") from None

    async def delete(self, name: str) -> None:
        try:
            await self._c.delete_secret(check_name(name))
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ != "ResourceNotFoundError":
                raise SecretStoreError("secret store unavailable") from None
