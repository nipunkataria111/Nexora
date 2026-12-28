"""Workflows bound to project phases, runs made in a phase, and "run the whole phase"

Revision ID: 0022
Revises: 0021

Three new tables, nothing existing is altered, so a workflow that is bound to no phase behaves exactly as before:

* `project_phase_workflows`  which workflows a phase has, in order, and whether the phase needs them to be completed
* `phase_run_chains`         one "run this phase" request: its workflows are started one after another by the worker
* `run_phases`               the phase a run was made in, and the approved outputs of earlier phases it was given

Composite foreign keys keep every link inside one project. No authorization data changes. downgrade() drops the three tables.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "project_phase_workflows",
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("phase_id", UUID, nullable=False),
        sa.Column("workflow_id", UUID, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("required", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_by", UUID),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("phase_id", "workflow_id", name="pk_project_phase_workflows"),
        sa.ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_workflows_phase",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflows.project_id", "workflows.id"],
            name="fk_phase_workflows_workflow",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_phase_workflows_created_by_users", ondelete="SET NULL"),
    )
    op.create_index("ix_phase_workflows_workflow", "project_phase_workflows", ["project_id", "workflow_id"])
    op.create_table(
        "phase_run_chains",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("phase_id", UUID, nullable=False),
        sa.Column("instruction", sa.Text, nullable=False),
        sa.Column("initiated_by", UUID, nullable=False),
        sa.Column("queue", sa.Text, nullable=False),  # only workers of this queue continue it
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


def downgrade() -> None:
    op.drop_table("run_phases")
    op.drop_table("phase_run_chains")
    op.drop_table("project_phase_workflows")
