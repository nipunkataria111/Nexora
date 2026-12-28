"""MCP connections, their credentials and the discovered tool catalogue. Rules: nexus.domain.mcp_lifecycle."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class McpServer(TimestampMixin, Base):
    """A project's connection to one MCP server. Soft-deleted: history refers to its tools."""

    __tablename__ = "mcp_servers"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(Text)
    alias: Mapped[str] = mapped_column(String(24))  # immutable: part of every local tool name
    url: Mapped[str] = mapped_column(Text)
    auth_type: Mapped[str] = mapped_column(String(16))
    oauth_scopes: Mapped[list[str] | None] = mapped_column(ARRAY(Text))  # what a Microsoft sign-in asks for ('entra' only)
    credential_scope: Mapped[str] = mapped_column(String(16), server_default="project")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    timeout_seconds: Mapped[int | None]  # per request; NULL = the platform's request timeout
    state: Mapped[str] = mapped_column(String(16), server_default="unverified")
    protocol_version: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)  # a stable code, never server text
    last_error_at: Mapped[datetime | None]
    last_tested_at: Mapped[datetime | None]
    last_synced_at: Mapped[datetime | None]
    sync_lease_owner: Mapped[str | None] = mapped_column(Text)  # one synchronisation per connection at a time
    sync_lease_expires_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")  # of the configuration (If-Match)
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_mcp_servers_project_id_id"),
        CheckConstraint("auth_type in ('none','bearer','headers','basic','entra')", name="auth_type"),
        CheckConstraint(
            "(auth_type = 'entra') = (oauth_scopes is not null) and coalesce(cardinality(oauth_scopes), 1) between 1 and 10",
            name="oauth_scopes",
        ),
        CheckConstraint("credential_scope in ('project','user')", name="credential_scope"),
        CheckConstraint("state in ('unverified','connected','error','disconnected')", name="state"),
        CheckConstraint("coalesce(timeout_seconds,1) between 1 and 3600", name="timeout"),
        Index(
            "uq_mcp_servers_name_lower",
            "project_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("deleted_at is null"),
        ),
        Index("uq_mcp_servers_alias", "project_id", "alias", unique=True, postgresql_where=text("deleted_at is null")),
    )


class McpCredential(TimestampMixin, Base):
    """Write-only credential, encrypted and bound to its row and the server's origin. A destroyed one keeps no ciphertext."""

    __tablename__ = "mcp_credentials"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    server_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    scope: Mapped[str] = mapped_column(String(16), server_default="project")
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    encryption_key_id: Mapped[str | None] = mapped_column(Text)
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime | None]
    granted_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    state: Mapped[str] = mapped_column(String(16), server_default="active")
    generation: Mapped[int] = mapped_column(Integer, server_default="1")  # raised whenever the stored value changes
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "server_id"], ["mcp_servers.project_id", "mcp_servers.id"], ondelete="CASCADE"),
        CheckConstraint("scope in ('project','user')", name="scope"),
        CheckConstraint("(scope = 'user') = (user_id is not null)", name="scope_user"),
        CheckConstraint("kind in ('bearer','headers','basic','entra')", name="kind"),
        CheckConstraint("state in ('active','expired','revoked','reauth_required')", name="state"),
        CheckConstraint("(ciphertext is null) = (encryption_key_id is null)", name="ciphertext_pair"),
        CheckConstraint("state <> 'active' or ciphertext is not null", name="active_has_value"),
        Index("uq_mcp_credentials_project_scope", "server_id", unique=True, postgresql_where=text("scope = 'project'")),
        Index("uq_mcp_credentials_user_scope", "server_id", "user_id", unique=True, postgresql_where=text("scope = 'user'")),
    )


class McpCatalogTool(Base):
    """One tool name a server has listed. `current_fingerprint` points at the definition version listed now."""

    __tablename__ = "mcp_catalog_tools"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    server_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    remote_name: Mapped[str] = mapped_column(Text)
    present: Mapped[bool] = mapped_column(Boolean, server_default="true")
    last_seen_at: Mapped[datetime | None]
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    current_fingerprint: Mapped[str | None] = mapped_column(String(64))
    # when what an approval referred to last changed (another definition approved, another server address)
    meaning_changed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "server_id"], ["mcp_servers.project_id", "mcp_servers.id"], ondelete="CASCADE"),
        UniqueConstraint("project_id", "id", name="uq_mcp_catalog_tools_project_id_id"),
        UniqueConstraint("server_id", "remote_name", name="uq_mcp_catalog_tools_server_name"),
    )


class McpToolDefinitionVersion(Base):
    """Immutable version of a tool definition, exactly as discovery returned it (trigger in migration 0009). Only the review
    columns change."""

    __tablename__ = "mcp_tool_definitions"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    catalog_tool_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    version: Mapped[int] = mapped_column(Integer)
    fingerprint: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(Text)  # the server's own name, used on the wire
    description: Mapped[str] = mapped_column(Text)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    annotations: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    review_state: Mapped[str] = mapped_column(String(16), server_default="pending")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "catalog_tool_id"],
            ["mcp_catalog_tools.project_id", "mcp_catalog_tools.id"],
            ondelete="CASCADE",
            name="fk_mcp_tool_definitions_catalog_tool",
        ),
        UniqueConstraint("project_id", "id", name="uq_mcp_tool_definitions_project_id_id"),
        UniqueConstraint("catalog_tool_id", "version", name="uq_mcp_tool_definitions_version"),
        UniqueConstraint("catalog_tool_id", "fingerprint", name="uq_mcp_tool_definitions_fingerprint"),
        CheckConstraint("review_state in ('pending','approved','rejected')", name="review_state"),
        CheckConstraint("review_state = 'pending' or reviewed_at is not null", name="reviewed"),
    )


class McpOAuthFlow(Base):
    """A Microsoft sign-in that was started and not yet completed: single use, short-lived. `id` is the SHA-256 of the `state`
    sent to the identity provider; the flow itself (PKCE verifier, nonce) is encrypted."""

    __tablename__ = "mcp_oauth_flows"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    server_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    encryption_key_id: Mapped[str] = mapped_column(Text)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "server_id"], ["mcp_servers.project_id", "mcp_servers.id"], ondelete="CASCADE"),
        Index("ix_mcp_oauth_flows_expires_at", "expires_at"),
    )
