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
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class Workflow(TimestampMixin, Base):
    __tablename__ = "workflows"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    workflow_type_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflow_types.id"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    entry_step_key: Mapped[str | None] = mapped_column(Text)
    budget: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    input_definitions: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    draft_revision: Mapped[int] = mapped_column(Integer, server_default="1")
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "workflow_versions.id", use_alter=True, name="fk_workflows_published_version", deferrable=True, initially="DEFERRED"
        )
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    # true: only the roles in workflow_roles, the creator and view-all holders see it (migration 0016)
    role_restricted: Mapped[bool] = mapped_column(Boolean, server_default="false")
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_workflows_project_id_id"),
        CheckConstraint("status in ('draft','active','paused')", name="status"),
        Index(
            "uq_workflows_name_lower", "project_id", text("lower(name)"), unique=True, postgresql_where=text("deleted_at is null")
        ),
    )


class WorkflowRole(Base):
    """A project role a restricted workflow is assigned to."""

    __tablename__ = "workflow_roles"
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    role_scope: Mapped[str] = mapped_column(String(8), server_default="project")
    __table_args__ = (
        CheckConstraint("role_scope = 'project'", name="project_scope"),
        ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflows.project_id", "workflows.id"],
            ondelete="CASCADE",
            name="fk_workflow_roles_workflow",
        ),
        ForeignKeyConstraint(
            ["role_id", "role_scope"], ["roles.id", "roles.scope"], ondelete="RESTRICT", name="fk_workflow_roles_role"
        ),
        Index("ix_workflow_roles_role_id", "role_id"),
    )


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    id: Mapped[uuid.UUID] = uuid_pk()
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    step_key: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(16))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    tool_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    reads: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    writes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    question: Mapped[str | None] = mapped_column(Text)
    options: Mapped[list[str] | None] = mapped_column(JSONB)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # orchestration steps: roles, routes, limits (0012)
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "workflow_id"], ["workflows.project_id", "workflows.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["project_id", "agent_id"], ["agents.project_id", "agents.id"]),
        ForeignKeyConstraint(["project_id", "tool_id"], ["tools.project_id", "tools.id"], ondelete="RESTRICT"),
        UniqueConstraint("workflow_id", "step_key", name="uq_workflow_steps_workflow_key"),
        UniqueConstraint("workflow_id", "id", name="uq_workflow_steps_workflow_id_id"),
        # Reserved types (loop, approval, sub_workflow, parallel) are rejected until implemented (ADR-005).
        CheckConstraint(
            "type in ('tool','agent','human_input','router','agentic_router','terminal','group_chat','handoff','magentic')",
            name="type",
        ),
        CheckConstraint("type <> 'human_input' or (question is not null and length(question) > 0)", name="human_input_question"),
        CheckConstraint("type <> 'tool' or tool_id is not null", name="tool_requires_tool"),
        CheckConstraint("type not in ('agent','agentic_router') or agent_id is not null", name="agent_requires_agent"),
        Index("ix_workflow_steps_workflow_position", "workflow_id", "position"),
    )


class WorkflowStepAgent(Base):
    __tablename__ = "workflow_step_agents"
    step_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    __table_args__ = (
        ForeignKeyConstraint(["step_id"], ["workflow_steps.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["project_id", "agent_id"], ["agents.project_id", "agents.id"]),
    )


class WorkflowEdge(Base):
    __tablename__ = "workflow_edges"
    id: Mapped[uuid.UUID] = uuid_pk()
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    from_step_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    to_step_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    label: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, server_default="false")
    max_iterations: Mapped[int | None]  # a loop branch (back to an earlier step): how many times it may be taken (0012)
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "from_step_id"],
            ["workflow_steps.workflow_id", "workflow_steps.id"],
            ondelete="CASCADE",
            name="fk_workflow_edges_from_step",
        ),
        ForeignKeyConstraint(
            ["workflow_id", "to_step_id"],
            ["workflow_steps.workflow_id", "workflow_steps.id"],
            ondelete="CASCADE",
            name="fk_workflow_edges_to_step",
        ),
        CheckConstraint("from_step_id <> to_step_id", name="no_self_loop"),
        CheckConstraint("max_iterations is null or max_iterations > 0", name="max_iterations_positive"),
        Index("uq_workflow_edges_label", "workflow_id", "from_step_id", text("coalesce(label,'')"), unique=True),
        Index("uq_workflow_edges_default", "from_step_id", unique=True, postgresql_where=text("is_default")),
    )


class WorkflowVersion(Base):
    """Immutable published snapshot (trigger in migration)."""

    __tablename__ = "workflow_versions"
    id: Mapped[uuid.UUID] = uuid_pk()
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    definition_sha256: Mapped[str] = mapped_column(String(64))
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    notes: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("workflow_id", "version", name="uq_workflow_versions_workflow_version"),
        UniqueConstraint("project_id", "id", name="uq_workflow_versions_project_id_id"),
        ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflows.project_id", "workflows.id"],
            ondelete="CASCADE",
            name="fk_workflow_versions_project_workflow",
        ),
    )
