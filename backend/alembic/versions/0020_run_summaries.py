"""Run summaries: the model-written account of what a finished run did, kept with the run

Revision ID: 0020
Revises: 0019

One row per run. `source_seq` is the journal sequence of the event that ended the run (run.completed / run.failed /
run.cancelled): a retried or re-delivered job for the same ending finds its row already claimed, and a resumed run that ends
again (a later event) replaces the earlier summary. Only the summary text and token counts are stored, never the prompt.
downgrade() drops the table.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "run_summaries",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("source_seq", sa.BigInteger, nullable=False),
        sa.Column("run_status", sa.String(24), nullable=False),
        sa.Column("summary", sa.Text),
        sa.Column("error_code", sa.Text),
        sa.Column("claimed_job_id", postgresql.UUID(as_uuid=True)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("provider", sa.Text),
        sa.Column("model", sa.Text),
        sa.Column("input_tokens", sa.BigInteger),
        sa.Column("cached_input_tokens", sa.BigInteger),
        sa.Column("output_tokens", sa.BigInteger),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("generated_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="fk_run_summaries_run_id_runs"),
        sa.CheckConstraint("status in ('pending','generating','succeeded','failed')", name="status"),
    )
    op.create_index("ix_run_summaries_project_run", "run_summaries", ["project_id", "run_id"])


def downgrade() -> None:
    op.drop_index("ix_run_summaries_project_run", table_name="run_summaries")
    op.drop_table("run_summaries")
