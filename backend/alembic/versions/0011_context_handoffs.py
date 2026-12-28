"""Consumer-specific handoff selections (cache and provenance)

Revision ID: 0011
Revises: 0010

Additive only: one new table. A row says which parts of one stored output were chosen for one consuming step, as character
ranges: no output text is copied. Rows are never updated (trigger) and are removed with their run.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "agent_context_handoffs",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("output_version_id", _UUID, nullable=False),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("consumer_step_key", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("selection", postgresql.JSONB(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status in ('accepted','rejected')", name=op.f("ck_agent_context_handoffs_status")),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id", "output_version_id"],
            ["agent_output_versions.project_id", "agent_output_versions.run_id", "agent_output_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_context_handoffs_output_version",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_context_handoffs")),
        sa.UniqueConstraint("output_version_id", "cache_key", name="uq_agent_context_handoffs_version_key"),
    )
    op.create_index("ix_agent_context_handoffs_run", "agent_context_handoffs", ["project_id", "run_id"])
    op.execute(
        "create trigger trg_agent_context_handoffs_no_update before update on agent_context_handoffs "
        "for each row execute function reject_mutation()"
    )


def downgrade() -> None:
    op.drop_table("agent_context_handoffs")
