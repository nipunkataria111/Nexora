"""Knowledge documents: generated documents a person approved from a completed run

Revision ID: 0013
Revises: 0012

Additive only: one new table; no existing table, row or constraint is changed. A row is the approved copy of the final
output of ONE run (never of a workflow), so `(project_id, run_id)` is unique: approving the same run twice cannot create a
second document. The row is tied to its run by a composite foreign key, so it cannot point at another project's run.
downgrade() drops the table and the approved documents in it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "knowledge_documents",
        sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("workflow_id", _UUID, nullable=False),
        sa.Column("run_id", _UUID, nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("document_type", sa.String(length=16), nullable=False),
        sa.Column("approval_status", sa.String(length=16), server_default="approved", nullable=False),
        sa.Column("approved_by", _UUID, nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", _UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("approval_status = 'approved'", name=op.f("ck_knowledge_documents_approval_status")),
        sa.CheckConstraint("document_type in ('markdown','text','json')", name=op.f("ck_knowledge_documents_document_type")),
        sa.CheckConstraint("length(btrim(title)) > 0", name=op.f("ck_knowledge_documents_title")),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], ondelete="CASCADE", name="fk_knowledge_documents_run"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "workflow_id"], ["workflows.project_id", "workflows.id"], name="fk_knowledge_documents_workflow"
        ),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], name="fk_knowledge_documents_approved_by"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_knowledge_documents_created_by"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_documents")),
        sa.UniqueConstraint("project_id", "run_id", name="uq_knowledge_documents_project_run"),
    )
    op.create_index(
        "ix_knowledge_documents_project_approved", "knowledge_documents", ["project_id", sa.text("approved_at desc"), "id"]
    )
    op.create_index("ix_knowledge_documents_workflow", "knowledge_documents", ["project_id", "workflow_id"])


def downgrade() -> None:
    op.drop_table("knowledge_documents")
