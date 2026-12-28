import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT

RUN_STATUSES = (
    "pending",
    "queued",
    "running",
    "awaiting_approval",
    "awaiting_input",
    "cancelling",
    "cancelled",
    "completed",
    "failed",
    "interrupted",
)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    workflow_version_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    initiated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    principal_kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), server_default="pending")
    current_step_key: Mapped[str | None] = mapped_column(Text)
    instruction: Mapped[str] = mapped_column(Text)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    budget: Mapped[dict[str, Any]] = mapped_column(JSONB)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)  # resolved config, never secrets
    config_snapshot_sha256: Mapped[str] = mapped_column(String(64))
    approval_policy: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    failure_code: Mapped[str | None] = mapped_column(Text)
    failure_detail: Mapped[str | None] = mapped_column(Text)
    last_event_seq: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cancel_requested_at: Mapped[datetime | None]
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None]
    attempt: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "workflow_id"], ["workflows.project_id", "workflows.id"]),
        ForeignKeyConstraint(
            ["project_id", "workflow_version_id"], ["workflow_versions.project_id", "workflow_versions.id"], ondelete="RESTRICT"
        ),
        UniqueConstraint("project_id", "id", name="uq_runs_project_id_id"),
        CheckConstraint("status in (" + ",".join(f"'{s}'" for s in RUN_STATUSES) + ")", name="status"),
        CheckConstraint("principal_kind in ('user','api_key','service')", name="principal_kind"),
        Index(
            "uq_runs_idempotency",
            "project_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key is not null"),
        ),
        Index("ix_runs_project_created", "project_id", text("created_at desc")),
        Index(
            "ix_runs_lease", "status", "lease_expires_at", postgresql_where=text("status in ('queued','running','cancelling')")
        ),
    )


class RunEvent(Base):
    __tablename__ = "run_events"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    type: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    step_key: Mapped[str | None] = mapped_column(Text)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))  # redacted
    sensitive: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # readable only with run:read_sensitive
    __table_args__ = (CheckConstraint("seq > 0", name="seq"), Index("ix_run_events_project_time", "project_id", "occurred_at"))


class RunStep(Base):
    __tablename__ = "run_steps"
    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    step_key: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    error_code: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("run_id", "step_key", "attempt", name="uq_run_steps_run_key_attempt"),)


class RunCheckpoint(Base):
    """MAF checkpoint. Payload is HMAC-signed; verify BEFORE deserialising. Never exposed by the API."""

    __tablename__ = "run_checkpoints"
    checkpoint_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    workflow_name: Mapped[str] = mapped_column(Text)
    graph_signature_hash: Mapped[str] = mapped_column(Text)
    previous_checkpoint_id: Mapped[str | None] = mapped_column(Text)
    iteration_count: Mapped[int] = mapped_column(Integer)
    has_pending_requests: Mapped[bool] = mapped_column(Boolean, server_default="false")
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    payload_hmac: Mapped[bytes] = mapped_column(LargeBinary)
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        Index("ix_run_checkpoints_run_created", "run_id", text("created_at desc")),
        Index("ix_run_checkpoints_workflow", "workflow_name", text("created_at desc")),
    )


class HumanRequest(Base):
    __tablename__ = "human_requests"
    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    maf_request_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    step_key: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(Text)
    arguments: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # redacted
    question: Mapped[str | None] = mapped_column(Text)
    context: Mapped[str | None] = mapped_column(Text)
    options: Mapped[list[Any] | None] = mapped_column(JSONB)
    max_selections: Mapped[int | None]
    requested_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    decided_via: Mapped[str | None] = mapped_column(String(24))
    expires_at: Mapped[datetime | None]
    __table_args__ = (
        UniqueConstraint("run_id", "maf_request_id", name="uq_human_requests_run_maf"),
        CheckConstraint("kind in ('approval','input')", name="kind"),
        CheckConstraint("status in ('pending','approved','rejected','provided','cancelled','expired')", name="status"),
        CheckConstraint("status = 'pending' or decided_at is not null or status in ('cancelled','expired')", name="decided"),
        Index("ix_human_requests_pending", "project_id", "status", postgresql_where=text("status = 'pending'")),
    )


class BudgetUsage(Base):
    __tablename__ = "budget_usage"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    scope_key: Mapped[str] = mapped_column(Text, primary_key=True)  # 'run' or 'agent:<uuid>'
    tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cost: Mapped[Decimal] = mapped_column(Numeric(20, 8), server_default="0")
    turns: Mapped[int] = mapped_column(Integer, server_default="0")
    tool_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    reserved_cost: Mapped[Decimal] = mapped_column(Numeric(20, 8), server_default="0")
    reserved_turns: Mapped[int] = mapped_column(Integer, server_default="0")
    reserved_tool_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    usage_incomplete: Mapped[bool] = mapped_column(Boolean, server_default="false")  # provider omitted usage
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        CheckConstraint(
            "tokens>=0 and cost>=0 and turns>=0 and tool_calls>=0 and reserved_tokens>=0 and "
            "reserved_cost>=0 and reserved_turns>=0 and reserved_tool_calls>=0",
            name="non_negative",
        ),
    )


class ToolInvocation(Base):
    __tablename__ = "tool_invocations"
    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    tool_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tools.id", ondelete="SET NULL"))
    tool_name: Mapped[str] = mapped_column(Text)
    mcp_definition_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mcp_tool_definitions.id"))  # MCP calls only
    step_key: Mapped[str | None] = mapped_column(Text)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    call_id: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    finished_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(Text)
    input_sha256: Mapped[str | None] = mapped_column(String(64))
    output_size: Mapped[int | None]
    truncated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    __table_args__ = (
        UniqueConstraint("run_id", "call_id", name="uq_tool_invocations_run_call"),
        CheckConstraint("status in ('started','succeeded','failed','indeterminate')", name="status"),
    )


class LlmCallUsage(Base):
    """One row per provider request (one model round-trip). Counts are provider-REPORTED only (NULL = not reported); cost is an
    estimate from the run's configured pricing (NULL = unavailable). Agent / run / workflow / project totals are sums of these
    rows, so nothing is counted twice. Append-only by convention; written by the worker, read by the usage APIs."""

    __tablename__ = "llm_call_usage"
    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    step_key: Mapped[str | None] = mapped_column(Text)
    run_attempt: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    streamed: Mapped[bool] = mapped_column(Boolean, server_default="false")
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_write_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger)
    input_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    output_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    total_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    cached_input_priced: Mapped[bool] = mapped_column(Boolean, server_default="false")
    error_code: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column()
    finished_at: Mapped[datetime] = mapped_column()
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE", name="fk_llm_call_usage_run"
        ),
        CheckConstraint("status in ('succeeded','failed','interrupted')", name="status"),
        CheckConstraint(
            "coalesce(input_tokens,0)>=0 and coalesce(output_tokens,0)>=0 and coalesce(total_tokens,0)>=0 and "
            "coalesce(cached_input_tokens,0)>=0 and coalesce(cache_write_tokens,0)>=0 and coalesce(reasoning_tokens,0)>=0 and "
            "coalesce(input_cost,0)>=0 and coalesce(output_cost,0)>=0 and coalesce(total_cost,0)>=0 and duration_ms>=0",
            name="non_negative",
        ),
        CheckConstraint(
            "(input_tokens is null) = (output_tokens is null) and (total_tokens is null) = (input_tokens is null)",
            name="usage_pair",
        ),
        CheckConstraint("total_cost is null or input_tokens is not null", name="cost_needs_usage"),
        Index("ix_llm_call_usage_run", "run_id", "started_at"),
        Index("ix_llm_call_usage_project_time", "project_id", text("started_at desc")),
        Index("ix_llm_call_usage_project_agent_time", "project_id", "agent_id", text("started_at desc")),
    )


class RunSummary(Base):
    """The written account of one finished run (migration 0020). `source_seq` ties it to the journal event that ended the run."""

    __tablename__ = "run_summaries"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    source_seq: Mapped[int] = mapped_column(BigInteger)
    run_status: Mapped[str] = mapped_column(String(24))
    summary: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    claimed_job_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cached_input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    generated_at: Mapped[datetime | None]
    __table_args__ = (
        CheckConstraint("status in ('pending','generating','succeeded','failed')", name="status"),
        Index("ix_run_summaries_project_run", "project_id", "run_id"),
    )


class RunAgentSession(Base):
    __tablename__ = "run_agent_sessions"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    session: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class AgentOutputVersion(Base):
    """The complete original reply of one agent in a run. Append-only (trigger, migration 0010): a different reply for the same
    source is a new version. Removed only with its run."""

    __tablename__ = "agent_output_versions"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    output_id: Mapped[uuid.UUID] = mapped_column(UUIDT)  # stable per (run, step, agent)
    version: Mapped[int] = mapped_column(Integer)
    step_key: Mapped[str] = mapped_column(Text)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_attempt: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE", name="fk_agent_output_versions_run"
        ),
        UniqueConstraint("output_id", "version", name="uq_agent_output_versions_output_version"),
        UniqueConstraint("project_id", "run_id", "id", name="uq_agent_output_versions_project_run_id"),
        CheckConstraint("version >= 1", name="version"),
        Index("ix_agent_output_versions_run_step", "project_id", "run_id", "step_key"),
    )


class AgentHandoff(Base):
    """Metadata describing one output version; the original stays in `agent_output_versions`."""

    __tablename__ = "agent_handoffs"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    output_version_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    schema_version: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(Text)
    size_chars: Mapped[int] = mapped_column(BigInteger)
    estimated_tokens: Mapped[int | None] = mapped_column(BigInteger)
    preview: Mapped[str | None] = mapped_column(Text)
    is_truncated: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "run_id", "output_version_id"],
            ["agent_output_versions.project_id", "agent_output_versions.run_id", "agent_output_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_handoffs_output_version",
        ),
        UniqueConstraint("output_version_id", "schema_version", name="uq_agent_handoffs_version_schema"),
        Index("ix_agent_handoffs_run", "project_id", "run_id"),
    )


class AgentContextHandoff(Base):
    """Which parts of one output version were chosen for one consuming step (character ranges, never the text)."""

    __tablename__ = "agent_context_handoffs"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    output_version_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    cache_key: Mapped[str] = mapped_column(String(64))
    consumer_step_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    selection: Mapped[dict[str, Any]] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "run_id", "output_version_id"],
            ["agent_output_versions.project_id", "agent_output_versions.run_id", "agent_output_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_context_handoffs_output_version",
        ),
        UniqueConstraint("output_version_id", "cache_key", name="uq_agent_context_handoffs_version_key"),
        CheckConstraint("status in ('accepted','rejected')", name="status"),
        Index("ix_agent_context_handoffs_run", "project_id", "run_id"),
    )


class Artifact(Base):
    __tablename__ = "artifacts"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_uri: Mapped[str] = mapped_column(Text)
    partial: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        UniqueConstraint("run_id", "key", name="uq_artifacts_run_key"),
        CheckConstraint("kind in ('inline','file','tabular')", name="kind"),
        Index("ix_artifacts_project_run", "project_id", "run_id"),
    )


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    id: Mapped[uuid.UUID] = uuid_pk()
    queue: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer)
    available_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    trace_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        CheckConstraint("status in ('queued','running','succeeded','failed','dead')", name="status"),
        CheckConstraint("max_attempts > 0", name="max_attempts"),
        Index("ix_background_jobs_claim", "queue", "status", "available_at"),
    )


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    aggregate_type: Mapped[str] = mapped_column(Text)
    aggregate_id: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    published_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_outbox_unpublished", "id", postgresql_where=text("published_at is null")),)


class KnowledgeDocument(Base):
    """The approved copy of ONE run's final output (migration 0013). Unique per (project, run): a run is approved once."""

    __tablename__ = "knowledge_documents"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    run_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)  # Markdown as generated
    content_hash: Mapped[str] = mapped_column(String(64))
    document_type: Mapped[str] = mapped_column(String(16))
    approval_status: Mapped[str] = mapped_column(String(16), server_default="approved")
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE", name="fk_knowledge_documents_run"
        ),
        ForeignKeyConstraint(
            ["project_id", "workflow_id"], ["workflows.project_id", "workflows.id"], name="fk_knowledge_documents_workflow"
        ),
        UniqueConstraint("project_id", "run_id", name="uq_knowledge_documents_project_run"),
        CheckConstraint("approval_status = 'approved'", name="approval_status"),
        CheckConstraint("document_type in ('markdown','text','json')", name="document_type"),
        CheckConstraint("length(btrim(title)) > 0", name="title"),
        Index("uq_knowledge_documents_project_title", "project_id", text("lower(title)"), unique=True),
        Index("ix_knowledge_documents_project_approved", "project_id", text("approved_at desc"), "id"),
        Index("ix_knowledge_documents_workflow", "project_id", "workflow_id"),
    )
