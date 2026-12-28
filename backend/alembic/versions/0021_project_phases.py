"""Project phases: an ordered plan per project, with dependencies between phases

Revision ID: 0021
Revises: 0020

Two new tables, nothing existing is altered:

* `project_phases`              name, order, status and whether the phase simply follows the one before it
* `project_phase_dependencies`  which phase waits for which; both ends are tied to the SAME project by composite foreign keys

`(project_id, id)` is unique on `project_phases` so that later tables (workflows bound to a phase) can reference a phase of their own
project the same way. No authorization data changes: phases are read with `project.read` and changed with `project.update`.

A project's existing free-text `projects.phase` becomes its first phase, marked in progress. The column itself stays.
downgrade() drops the two tables.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "project_phases",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="not_started"),
        sa.Column("follows_previous", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", UUID),
        sa.Column("updated_by", UUID),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("row_version", sa.Integer, nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name="fk_project_phases_project_id_projects", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_project_phases_created_by_users", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], name="fk_project_phases_updated_by_users", ondelete="SET NULL"),
        sa.UniqueConstraint("project_id", "id", name="uq_project_phases_project_id_id"),
        # deferred: a reorder moves several phases at once and is only unique again when it is finished
        sa.UniqueConstraint("project_id", "position", name="uq_project_phases_position", deferrable=True, initially="DEFERRED"),
        sa.CheckConstraint("position >= 1", name="ck_project_phases_position"),
        sa.CheckConstraint("status in ('not_started','in_progress','completed','failed')", name="ck_project_phases_status"),
    )
    op.create_index("uq_project_phases_name_lower", "project_phases", ["project_id", sa.text("lower(name)")], unique=True)
    op.create_table(
        "project_phase_dependencies",
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("phase_id", UUID, nullable=False),
        sa.Column("depends_on_phase_id", UUID, nullable=False),
        sa.PrimaryKeyConstraint("phase_id", "depends_on_phase_id", name="pk_project_phase_dependencies"),
        sa.ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_dependencies_phase",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "depends_on_phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_dependencies_depends_on",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("phase_id <> depends_on_phase_id", name="ck_project_phase_dependencies_not_self"),
    )
    op.create_index("ix_phase_dependencies_project", "project_phase_dependencies", ["project_id"])
    # An existing single phase becomes the first phase of its project. "discovery" reads as "Discovery"; other spellings are kept.
    op.execute("""
        insert into project_phases (project_id, name, position, status, started_at)
        select id, left(case when phase = lower(phase) then initcap(replace(phase, '_', ' ')) else phase end, 120), 1, 'in_progress', now()
        from projects where btrim(coalesce(phase, '')) <> ''""")


def downgrade() -> None:
    op.drop_table("project_phase_dependencies")
    op.drop_table("project_phases")
