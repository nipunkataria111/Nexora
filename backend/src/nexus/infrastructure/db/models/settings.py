"""System ceilings, project configuration, reference data. All limits nullable: absent => fail closed (N-3/N-4)."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class SystemLimits(TimestampMixin, Base):
    """Single row (id=1). NULL = not configured; run submission fails closed until set by an admin."""

    __tablename__ = "system_limits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    max_output_tokens: Mapped[int | None]
    max_run_tokens: Mapped[int | None]
    max_run_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    max_turns: Mapped[int | None]
    max_tool_calls: Mapped[int | None]
    max_concurrent_runs: Mapped[int | None]
    max_temperature: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    max_orchestration_rounds: Mapped[int | None]  # 0012: ceiling of a Group Chat / Handoff / Magentic workflow's own limits
    max_loop_iterations: Mapped[int | None]  # 0012: ceiling of a loop branch's max_iterations
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint(
            "coalesce(max_output_tokens,1)>0 and coalesce(max_run_tokens,1)>0 and "
            "coalesce(max_turns,1)>0 and coalesce(max_tool_calls,1)>0 and "
            "coalesce(max_concurrent_runs,1)>0 and coalesce(max_run_cost,1)>0",
            name="positive",
        ),
    )


class ProjectSettings(TimestampMixin, Base):
    """Project defaults and ceilings. NULL = inherit from system ceiling; never an arbitrary fallback."""

    __tablename__ = "project_settings"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    default_llm_configuration_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("llm_configurations.id"))
    default_model_id: Mapped[str | None] = mapped_column(Text)
    temperature: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    max_output_tokens: Mapped[int | None]
    max_run_tokens: Mapped[int | None]
    max_run_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    max_turns: Mapped[int | None]
    max_tool_calls: Mapped[int | None]
    max_concurrent_runs: Mapped[int | None]
    max_concurrent_agents: Mapped[int | None]
    request_timeout_seconds: Mapped[int | None]
    retry_policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tool_limits: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    forbid_self_approval: Mapped[bool] = mapped_column(server_default="false")
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        CheckConstraint(
            "coalesce(temperature,0)>=0 and coalesce(max_output_tokens,1)>0 and "
            "coalesce(max_run_tokens,1)>0 and coalesce(max_turns,1)>0 and "
            "coalesce(max_tool_calls,1)>0 and coalesce(max_concurrent_runs,1)>0 and "
            "coalesce(request_timeout_seconds,1)>0",
            name="positive",
        ),
    )


class WorkflowType(Base):
    __tablename__ = "workflow_types"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))


__all__ = ["SystemLimits", "ProjectSettings", "WorkflowType", "UUIDT"]
