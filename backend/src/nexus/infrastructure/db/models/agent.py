import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class Agent(TimestampMixin, Base):
    __tablename__ = "agents"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    instructions: Mapped[str] = mapped_column(Text, server_default="")
    llm_configuration_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    model_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    # Agent-level overrides; NULL = inherit from project/system. Must not exceed ceilings (service-validated).
    temperature: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    max_output_tokens: Mapped[int | None]
    # The agent's own context budget (<= the model's context capacity). NULL = the model's capacity (pre-0008 behaviour).
    context_tokens: Mapped[int | None]
    model_context_tokens: Mapped[int | None]  # discovered capacity of the selected model; NULL = unknown
    max_tokens: Mapped[int | None]
    max_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    max_turns: Mapped[int | None]
    max_tool_calls: Mapped[int | None]
    generation_options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_agents_project_id_id"),
        ForeignKeyConstraint(["llm_configuration_id"], ["llm_configurations.id"]),
        CheckConstraint("status in ('active','inactive')", name="status"),
        CheckConstraint(
            "coalesce(temperature,0)>=0 and coalesce(max_output_tokens,1)>0 and coalesce(max_tokens,1)>0 and "
            "coalesce(max_cost,1)>0 and coalesce(max_turns,1)>0 and coalesce(max_tool_calls,1)>0",
            name="positive",
        ),
        CheckConstraint("context_tokens is null or context_tokens > 0", name="context_tokens_positive"),
        CheckConstraint("model_context_tokens is null or model_context_tokens > 0", name="model_context_tokens_positive"),
        Index(
            "uq_agents_name_lower", "project_id", text("lower(name)"), unique=True, postgresql_where=text("deleted_at is null")
        ),
        Index("ix_agents_project_status", "project_id", "status"),
    )


class Tool(TimestampMixin, Base):
    __tablename__ = "tools"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[str | None] = mapped_column(Text)
    parameters_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effect: Mapped[str] = mapped_column(String(24))
    result_shaping: Mapped[str] = mapped_column(String(24), server_default="default")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    timeout_seconds: Mapped[int | None]
    max_retries: Mapped[int | None]
    retry_base_delay_seconds: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    is_idempotent: Mapped[bool] = mapped_column(Boolean, server_default="false")
    requires_approval: Mapped[bool] = mapped_column(Boolean, server_default="false")
    secret_ref_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    # kind 'mcp' only: the discovered tool and the APPROVED definition version this tool uses
    mcp_catalog_tool_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    mcp_definition_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_tools_project_id_id"),
        ForeignKeyConstraint(["project_id", "secret_ref_id"], ["secret_refs.project_id", "secret_refs.id"]),
        ForeignKeyConstraint(
            ["project_id", "mcp_catalog_tool_id"],
            ["mcp_catalog_tools.project_id", "mcp_catalog_tools.id"],
            name="fk_tools_mcp_catalog_tool",
        ),
        ForeignKeyConstraint(
            ["project_id", "mcp_definition_id"],
            ["mcp_tool_definitions.project_id", "mcp_tool_definitions.id"],
            name="fk_tools_mcp_definition",
        ),
        CheckConstraint("(mcp_catalog_tool_id is null) = (mcp_definition_id is null)", name="mcp_pair"),
        CheckConstraint("mcp_catalog_tool_id is null or kind = 'mcp'", name="mcp_kind"),
        CheckConstraint("kind in ('native','rest','mcp')", name="kind"),
        CheckConstraint(
            "effect in ('read','compute','write_artifact','write_workspace','external','destructive')", name="effect"
        ),
        CheckConstraint("result_shaping in ('default','text_head_tail','artifact_file')", name="result_shaping"),
        CheckConstraint(
            "coalesce(timeout_seconds,1) between 1 and 3600 and coalesce(max_retries,0) between 0 and 5", name="limits"
        ),
        Index("uq_tools_name_lower", "project_id", text("lower(name)"), unique=True, postgresql_where=text("deleted_at is null")),
        Index("ix_tools_project_enabled", "project_id", "enabled"),
        Index(
            "uq_tools_mcp_catalog_tool",
            "mcp_catalog_tool_id",
            unique=True,
            postgresql_where=text("deleted_at is null and mcp_catalog_tool_id is not null"),
        ),
    )


class AgentTool(Base):
    __tablename__ = "agent_tools"
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    tool_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "agent_id"], ["agents.project_id", "agents.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["project_id", "tool_id"], ["tools.project_id", "tools.id"], ondelete="RESTRICT"),
    )
