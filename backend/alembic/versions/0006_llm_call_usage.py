"""llm_call_usage: one row per LLM provider request (token usage + estimated cost) for the usage APIs

Revision ID: 0006
Revises: 0005

New table only; no existing table, row or constraint is changed. Approved by the user on 2026-11-27 (Langfuse token tracking).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_call_usage",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workflow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_key", sa.Text(), nullable=True),
        sa.Column("run_attempt", sa.Integer(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("streamed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cached_input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cache_write_tokens", sa.BigInteger(), nullable=True),
        sa.Column("reasoning_tokens", sa.BigInteger(), nullable=True),
        sa.Column("input_cost", sa.Numeric(20, 8), nullable=True),
        sa.Column("output_cost", sa.Numeric(20, 8), nullable=True),
        sa.Column("total_cost", sa.Numeric(20, 8), nullable=True),
        sa.Column("cached_input_priced", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status in ('succeeded','failed','interrupted')", name=op.f("ck_llm_call_usage_status")),
        sa.CheckConstraint(
            "coalesce(input_tokens,0)>=0 and coalesce(output_tokens,0)>=0 and coalesce(total_tokens,0)>=0 and "
            "coalesce(cached_input_tokens,0)>=0 and coalesce(cache_write_tokens,0)>=0 and coalesce(reasoning_tokens,0)>=0 and "
            "coalesce(input_cost,0)>=0 and coalesce(output_cost,0)>=0 and coalesce(total_cost,0)>=0 and duration_ms>=0",
            name=op.f("ck_llm_call_usage_non_negative"),
        ),
        sa.CheckConstraint(
            "(input_tokens is null) = (output_tokens is null) and (total_tokens is null) = (input_tokens is null)",
            name=op.f("ck_llm_call_usage_usage_pair"),
        ),
        sa.CheckConstraint("total_cost is null or input_tokens is not null", name=op.f("ck_llm_call_usage_cost_needs_usage")),
        sa.ForeignKeyConstraint(["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE",
                                name="fk_llm_call_usage_run"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_call_usage")),
    )
    op.create_index("ix_llm_call_usage_run", "llm_call_usage", ["run_id", "started_at"])
    op.create_index("ix_llm_call_usage_project_time", "llm_call_usage", ["project_id", sa.text("started_at desc")])
    op.create_index("ix_llm_call_usage_project_agent_time", "llm_call_usage",
                    ["project_id", "agent_id", sa.text("started_at desc")])


def downgrade() -> None:
    op.drop_index("ix_llm_call_usage_project_agent_time", table_name="llm_call_usage")
    op.drop_index("ix_llm_call_usage_project_time", table_name="llm_call_usage")
    op.drop_index("ix_llm_call_usage_run", table_name="llm_call_usage")
    op.drop_table("llm_call_usage")
