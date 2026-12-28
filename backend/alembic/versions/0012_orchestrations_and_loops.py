"""Orchestration workflow types, bounded loops and their system ceilings

Revision ID: 0012
Revises: 0011

Additive only; existing rows are not touched:
* workflow_steps.type also accepts the orchestration step types (group_chat, handoff, magentic);
* workflow_steps.config (nullable JSONB): an orchestration step's settings (roles, routes, limits, responsibilities);
* workflow_edges.max_iterations (nullable): a router branch that may go back to an earlier step, at most this many times;
* system_limits.max_orchestration_rounds / max_loop_iterations (nullable): the ceilings for those per-workflow limits.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

OLD = "type in ('tool','agent','human_input','router','agentic_router','terminal')"
NEW = "type in ('tool','agent','human_input','router','agentic_router','terminal','group_chat','handoff','magentic')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", type_="check")
    op.create_check_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", NEW)
    op.add_column("workflow_steps", sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("workflow_edges", sa.Column("max_iterations", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_workflow_edges_max_iterations_positive"), "workflow_edges", "max_iterations is null or max_iterations > 0"
    )
    op.add_column("system_limits", sa.Column("max_orchestration_rounds", sa.Integer(), nullable=True))
    op.add_column("system_limits", sa.Column("max_loop_iterations", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("system_limits", "max_loop_iterations")
    op.drop_column("system_limits", "max_orchestration_rounds")
    op.drop_constraint(op.f("ck_workflow_edges_max_iterations_positive"), "workflow_edges", type_="check")
    op.drop_column("workflow_edges", "max_iterations")
    op.drop_column("workflow_steps", "config")
    op.execute("delete from workflow_steps where type in ('group_chat','handoff','magentic')")  # cannot be represented by OLD
    op.drop_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", type_="check")
    op.create_check_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", OLD)
