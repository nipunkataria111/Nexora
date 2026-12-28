import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class SecretRef(Base):
    """A credential, held in exactly ONE of two places:

    * external store (older project tool secrets only): `vault_secret_name` points into the SecretStore;
    * database (LLM provider API keys and project tool secrets): `ciphertext` is AES-256-GCM under key `encryption_key_id` (CREDENTIAL_ENCRYPTION_KEYS),
      bound to this row's id. Plaintext is never stored; `key_hint` is at most the last 4 characters, for recognition only."""

    __tablename__ = "secret_refs"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(Text)
    vault_secret_name: Mapped[str | None] = mapped_column(Text)
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str | None] = mapped_column(Text)
    key_hint: Mapped[str | None] = mapped_column(Text)
    secret_updated_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        CheckConstraint("(vault_secret_name is null) <> (ciphertext is null)", name="one_storage"),
        CheckConstraint("(ciphertext is null) = (encryption_key_id is null)", name="ciphertext_key_id"),
        CheckConstraint("key_hint is null or length(key_hint) <= 4", name="key_hint_length"),
        UniqueConstraint("project_id", "id", name="uq_secret_refs_project_id_id"),
        Index(
            "uq_secret_refs_scope_name", text("coalesce(project_id, '00000000-0000-0000-0000-000000000000')"), "name", unique=True
        ),
    )


class LlmConfiguration(TimestampMixin, Base):
    __tablename__ = "llm_configurations"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text, unique=True)
    provider: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str | None] = mapped_column(Text)
    models_path: Mapped[str | None] = mapped_column(Text)
    api_key_header: Mapped[str | None] = mapped_column(Text)
    api_key_prefix: Mapped[str | None] = mapped_column(Text)
    additional_headers: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # NULL only for a keyless configuration of a provider whose auth is optional (e.g. a local Ollama).
    secret_ref_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("secret_refs.id", ondelete="RESTRICT"))
    request_timeout_seconds: Mapped[int | None]  # per-connection model timeout, capped by EGRESS_MODEL_TIMEOUT_CEILING_SECONDS
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        CheckConstraint("provider in ('openai_compatible','azure_openai','anthropic','ollama','foundry')", name="provider"),
        CheckConstraint(
            "provider not in ('openai_compatible','azure_openai','anthropic') or secret_ref_id is not null",
            name="keyed_provider_secret",
        ),
        CheckConstraint("request_timeout_seconds is null or request_timeout_seconds between 1 and 3600", name="request_timeout"),
    )


__all__ = ["SecretRef", "LlmConfiguration", "UUIDT", "ForeignKeyConstraint"]
