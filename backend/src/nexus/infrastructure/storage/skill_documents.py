"""Skill document storage (port of C# ISkillDocumentStorage / AzureBlobSkillDocumentStorage).

Blob names match C# exactly: ``skills/{projectId}/{skillId}/{guid:N}-{fileName}``. Backends: a local directory (local/test only)
and Azure Blob Storage. Nothing here is executed or parsed: documents are opaque attachments, as in C#.
"""

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from nexus.core.config import Settings


class SkillDocumentStorageError(Exception):
    """C# PlatformException(config.invalid) from the storage adapter (unconfigured, or no usable file name)."""


@dataclass(frozen=True)
class StoredSkillDocument:
    blob_name: str
    content_type: str
    length: int
    sha256: str
    uploaded_at: datetime


class SkillDocumentStorage(Protocol):
    async def upload(
        self, project_id: str, skill_id: str, file_name: str, content_type: str | None, data: bytes
    ) -> StoredSkillDocument: ...


def safe_file_name(file_name: str) -> str:
    """C# Path.GetFileName: drop any directory part the client sent."""
    return file_name.replace("\\", "/").rsplit("/", 1)[-1]


def _blob_name(project_id: str, skill_id: str, file_name: str) -> str:
    name = safe_file_name(file_name)
    if not name.strip() or name in (".", ".."):
        raise SkillDocumentStorageError("A document file name is required.")
    return f"skills/{project_id}/{skill_id}/{uuid.uuid4().hex}-{name}"


def _stored(blob: str, content_type: str | None, data: bytes) -> StoredSkillDocument:
    return StoredSkillDocument(
        blob, content_type or "application/octet-stream", len(data), hashlib.sha256(data).hexdigest(), datetime.now(UTC)
    )


class LocalSkillDocumentStorage:
    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    async def upload(self, project_id, skill_id, file_name, content_type, data) -> StoredSkillDocument:
        blob = _blob_name(project_id, skill_id, file_name)
        target = (self._root / blob).resolve()
        if not target.is_relative_to(self._root):  # defence in depth; ids are server-generated
            raise SkillDocumentStorageError("A document file name is required.")

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as f:
                f.write(data)

        await asyncio.to_thread(write)
        return _stored(blob, content_type, data)

    def path_of(self, blob_name: str) -> Path:
        return self._root / blob_name


class AzureBlobSkillDocumentStorage:
    def __init__(self, container: str, *, connection_string: str = "", account_url: str = "") -> None:
        self._container, self._conn, self._url = container, connection_string, account_url

    def _upload_sync(self, blob: str, content_type: str, data: bytes) -> None:
        # Sync SDK in a worker thread: the async SDK needs aiohttp, which is not a dependency.
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import BlobServiceClient, ContentSettings

        if self._conn:
            service = BlobServiceClient.from_connection_string(self._conn)
        else:
            from azure.identity import DefaultAzureCredential

            service = BlobServiceClient(self._url, credential=DefaultAzureCredential())
        with service:
            container = service.get_container_client(self._container)
            try:  # C# CreateIfNotExistsAsync
                container.create_container()
            except ResourceExistsError:
                pass
            container.upload_blob(blob, data, content_settings=ContentSettings(content_type=content_type))

    async def upload(self, project_id, skill_id, file_name, content_type, data) -> StoredSkillDocument:
        blob = _blob_name(project_id, skill_id, file_name)
        stored = _stored(blob, content_type, data)
        await asyncio.to_thread(self._upload_sync, blob, stored.content_type, data)
        return stored


class UnconfiguredSkillDocumentStorage:
    async def upload(self, project_id, skill_id, file_name, content_type, data) -> StoredSkillDocument:
        raise SkillDocumentStorageError(
            "Skill document storage is not configured. Set SKILL_DOCUMENT_STORAGE and SKILL_DOCUMENT_CONTAINER "
            "(with AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL)."
        )


def storage_from_settings(settings: Settings) -> SkillDocumentStorage:
    backend = settings.skill_document_backend
    if backend == "local":
        return LocalSkillDocumentStorage(settings.skill_document_local_dir)
    conn = settings.azure_storage_connection_string.get_secret_value()
    if backend == "azure" and settings.skill_document_container and (conn or settings.azure_storage_account_url):
        return AzureBlobSkillDocumentStorage(
            settings.skill_document_container, connection_string=conn, account_url=settings.azure_storage_account_url
        )
    return UnconfiguredSkillDocumentStorage()
