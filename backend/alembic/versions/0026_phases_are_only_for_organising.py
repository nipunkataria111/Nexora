"""Phases are only a way to organise a project: no status, no "run this phase", no output handover

Revision ID: 0026
Revises: 0025

A phase has a name, an order, roles and workflows, and never decides whether a workflow may run. Removed:

* `run_phases`                         the phase a run was made in and the outputs it was handed from earlier phases
* `phase_run_chains`                   "run this phase" requests
* `project_phases.status/started_at/completed_at`   a phase's state
* `project_phase_workflows.required`   whether a phase needed a workflow completed

Runs themselves are untouched. downgrade() puts the tables and columns back, empty: every phase comes back `not_started` and every
workflow `required`, as the columns were defined, and past runs are not tied to phases again.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
NOW = sa.func.now()


def upgrade() -> None:
    op.drop_table("run_phases")
    op.drop_table("phase_run_chains")
    op.execute("alter table project_phases drop constraint if exists ck_project_phases_status")
    op.execute("alter table project_phases drop column status, drop column started_at, drop column completed_at")
    op.execute("alter table project_phase_workflows drop column required")


def downgrade() -> None:
    op.execute("alter table project_phase_workflows add column required boolean not null default true")
    op.execute("alter table project_phases add column status varchar(16) not null default 'not_started'")
    op.execute("alter table project_phases add column started_at timestamptz, add column completed_at timestamptz")
    op.execute(
        "alter table project_phases add constraint ck_project_phases_status "
        "check (status in ('not_started','in_progress','completed','failed'))"
    )
    op.create_table(
        "phase_run_chains",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("phase_id", UUID, nullable=False),
        sa.Column("instruction", sa.Text, nullable=False),
        sa.Column("initiated_by", UUID, nullable=False),
        sa.Column("queue", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("stop_reason", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_run_chains_phase",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["initiated_by"], ["users.id"], name="fk_phase_run_chains_initiated_by", ondelete="CASCADE"),
        sa.CheckConstraint("status in ('active','finished','stopped')", name="ck_phase_run_chains_status"),
    )
    op.create_index(
        "uq_phase_run_chains_active", "phase_run_chains", ["phase_id"], unique=True, postgresql_where=sa.text("status = 'active'")
    )
    op.create_table(
        "run_phases",
        sa.Column("run_id", UUID, primary_key=True),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("phase_id", UUID, nullable=False),
        sa.Column("chain_id", UUID),
        sa.Column("handover", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], name="fk_run_phases_run", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_run_phases_phase",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["chain_id"], ["phase_run_chains.id"], name="fk_run_phases_chain", ondelete="SET NULL"),
    )
    op.create_index("ix_run_phases_phase", "run_phases", ["project_id", "phase_id"])
    op.create_index("ix_run_phases_chain", "run_phases", ["chain_id"])
