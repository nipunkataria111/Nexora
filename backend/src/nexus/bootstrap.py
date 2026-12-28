"""Wiring shared by the API, the worker and the CLI (one place decides which secret store each environment uses)."""

from pathlib import Path

from nexus.application.ports import SecretStore
from nexus.core.config import Settings
from nexus.infrastructure.secrets.stores import FileSecretStore, KeyVaultSecretStore


def default_secret_store(settings: Settings) -> SecretStore:
    if settings.environment in ("local", "test"):
        return FileSecretStore(Path(".local/secrets"), settings.environment)
    return KeyVaultSecretStore(settings.azure_key_vault_url)
