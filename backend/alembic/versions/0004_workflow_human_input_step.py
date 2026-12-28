"""workflow step type `human_input`: fixed question + optional choices stored on workflow_steps

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

OLD = "type in ('tool','agent','router','agentic_router','terminal')"
NEW = "type in ('tool','agent','human_input','router','agentic_router','terminal')"


def upgrade() -> None:
    op.add_column("workflow_steps", sa.Column("question", sa.Text(), nullable=True))
    op.add_column("workflow_steps", sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.drop_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", type_="check")
    op.create_check_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", NEW)
    op.create_check_constraint(op.f("ck_workflow_steps_human_input_question"), "workflow_steps",
                               "type <> 'human_input' or (question is not null and length(question) > 0)")


def downgrade() -> None:
    op.execute("delete from workflow_steps where type = 'human_input'")   # cannot be represented by the old check
    op.drop_constraint(op.f("ck_workflow_steps_human_input_question"), "workflow_steps", type_="check")
    op.drop_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", type_="check")
    op.create_check_constraint(op.f("ck_workflow_steps_type"), "workflow_steps", OLD)
    op.drop_column("workflow_steps", "options")
    op.drop_column("workflow_steps", "question")
