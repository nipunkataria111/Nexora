"""Roles on project phases: a phase decides who sees the workflows in it

Revision ID: 0025
Revises: 0024

Additive, nothing existing is rewritten, no permission or authorization data changes (an older backend keeps starting):

* project_phases.role_restricted  false for every existing phase: its workflows stay visible exactly as before. true: only the
                                  roles in project_phase_roles, the workflow's creator and holders of `workflow:read_all`. The flag,
                                  not the number of rows, decides, so emptying a phase can never open it.
* project_phase_roles             the project roles of a phase (a phase may have several).
* uq_phase_workflows_workflow     a workflow belongs to ONE phase. Another phase gets a copy of it. If a database already holds a
                                  workflow in several phases, this migration stops and lists them: nothing is guessed or removed.

downgrade() drops the index, the table and the column.
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def _refuse_shared_workflows() -> None:
    clash = (
        op.get_bind()
        .execute(
            sa.text(
                """select w.name, p.name from project_phase_workflows pw
                   join workflows w on w.id = pw.workflow_id join project_phases p on p.id = pw.phase_id
                   where pw.workflow_id in (select workflow_id from project_phase_workflows group by workflow_id having count(*) > 1)
                   order by w.name, p.position"""
            )
        )
        .all()
    )
    if clash:
        listed = "; ".join(f"workflow '{w}' is in phase '{p}'" for w, p in clash)
        raise RuntimeError(
            "0025 needs every workflow in at most one phase. Remove the extra bindings (or copy the workflow) and run it again: " + listed
        )


def upgrade() -> None:
    if not context.is_offline_mode():  # a generated SQL script has no database to check
        _refuse_shared_workflows()
    op.execute("alter table project_phases add column role_restricted boolean not null default false")
    op.execute("""create table project_phase_roles (
        phase_id uuid not null,
        project_id uuid not null,
        role_id uuid not null,
        role_scope varchar(8) not null default 'project',
        constraint pk_project_phase_roles primary key (phase_id, role_id),
        constraint ck_project_phase_roles_project_scope check (role_scope = 'project'),
        constraint fk_phase_roles_phase foreign key (project_id, phase_id)
            references project_phases (project_id, id) on delete cascade,
        constraint fk_phase_roles_role foreign key (role_id, role_scope) references roles (id, scope) on delete restrict)""")
    op.execute("create index ix_phase_roles_role_id on project_phase_roles (role_id)")
    op.execute("create unique index uq_phase_workflows_workflow on project_phase_workflows (workflow_id)")


def downgrade() -> None:
    op.execute("drop index uq_phase_workflows_workflow")
    op.execute("drop table project_phase_roles")
    op.execute("alter table project_phases drop column role_restricted")
