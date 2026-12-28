"""Original agent outputs (append-only versions) and their handoff metadata

Revision ID: 0010
Revises: 0009

Additive only: two new tables; no existing table, row or constraint is changed. `agent_output_versions` holds the complete
original reply of each agent in a run; `agent_handoffs` describes one version and holds no copy of it beyond a bounded preview.
Rows are never updated (trigger); they are removed only with their run. downgrade() drops both tables and the originals in them.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _id() -> sa.Column:
    return sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)


def _append_only(table: str) -> None:
    op.execute(f"create trigger trg_{table}_no_update before update on {table} for each row execute function reject_mutation()")


def upgrade() -> None:
    op.create_table(
        "agent_output_versions",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("workflow_id", _UUID, nullable=False),
        sa.Column("output_id", _UUID, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("step_key", sa.Text(), nullable=False),
        sa.Column("agent_id", _UUID, nullable=False),
        sa.Column("run_attempt", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        _created_at(),
        sa.CheckConstraint("version >= 1", name=op.f("ck_agent_output_versions_version")),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE", name="fk_agent_output_versions_run"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_output_versions")),
        sa.UniqueConstraint("output_id", "version", name="uq_agent_output_versions_output_version"),
        sa.UniqueConstraint("project_id", "run_id", "id", name="uq_agent_output_versions_project_run_id"),
    )
    op.create_index("ix_agent_output_versions_run_step", "agent_output_versions", ["project_id", "run_id", "step_key"])
    _append_only("agent_output_versions")

    op.create_table(
        "agent_handoffs",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("output_version_id", _UUID, nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_chars", sa.BigInteger(), nullable=False),
        sa.Column("estimated_tokens", sa.BigInteger(), nullable=True),
        sa.Column("preview", sa.Text(), nullable=True),
        sa.Column("is_truncated", sa.Boolean(), nullable=False),
        _created_at(),
        # the three columns together: a handoff cannot point at another run's (or project's) output
        sa.ForeignKeyConstraint(
            ["project_id", "run_id", "output_version_id"],
            ["agent_output_versions.project_id", "agent_output_versions.run_id", "agent_output_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_handoffs_output_version",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_handoffs")),
        sa.UniqueConstraint("output_version_id", "schema_version", name="uq_agent_handoffs_version_schema"),
    )
    op.create_index("ix_agent_handoffs_run", "agent_handoffs", ["project_id", "run_id"])
    _append_only("agent_handoffs")


def downgrade() -> None:
    op.drop_table("agent_handoffs")
    op.drop_table("agent_output_versions")
