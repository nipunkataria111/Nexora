"""workflow assigned roles: which project roles may see a workflow

Revision ID: 0016
Revises: 0015

Additive; older code keeps working against this schema (it ignores the assignment and shows every workflow of the project).

* workflows.role_restricted   false (every existing workflow): visible to everyone who may read workflows, exactly as before.
                              true: only the assigned roles, the creator and holders of `workflow:read_all`. The flag, not the number
                              of assigned rows, decides, so losing the last assigned role closes a workflow instead of opening it.
* workflow_roles              the assigned project roles.
* permission `workflow:read_all` (action `workflow.view_all`) granted to the built-in project administrator role.

All literals are frozen in this file so migration history cannot drift.
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # same namespace as 0001 -> same deterministic ids
CODE, ACTION = "workflow:read_all", "workflow.view_all"
DESCRIPTION = "See every workflow of the project, including those assigned to other roles"


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


def upgrade() -> None:
    op.execute("alter table workflows add column role_restricted boolean not null default false")
    op.execute("""create table workflow_roles (
        workflow_id uuid not null,
        project_id uuid not null,
        role_id uuid not null,
        role_scope varchar(8) not null default 'project',
        constraint pk_workflow_roles primary key (workflow_id, role_id),
        constraint ck_workflow_roles_project_scope check (role_scope = 'project'),
        constraint fk_workflow_roles_workflow foreign key (project_id, workflow_id)
            references workflows (project_id, id) on delete cascade,
        constraint fk_workflow_roles_role foreign key (role_id, role_scope) references roles (id, scope) on delete restrict)""")
    op.execute("create index ix_workflow_roles_role_id on workflow_roles (role_id)")

    pid = _id("permission", CODE)
    op.execute(sa.text("insert into permissions (id, code, scope, category, description) values "
                       "(cast(:i as uuid), :c, 'project', 'workflow', :d) on conflict (code) do nothing")
               .bindparams(i=pid, c=CODE, d=DESCRIPTION))
    op.execute(sa.text("insert into authz_actions (id, scope, resource_type, description) values (:a, 'project', 'workflow', :d) "
                       "on conflict do nothing").bindparams(a=ACTION, d=DESCRIPTION))
    op.execute(sa.text("insert into authz_action_requirements (action_id, permission_code, mode) values (:a, :c, 'all') "
                       "on conflict do nothing").bindparams(a=ACTION, c=CODE))
    op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                       "values (cast(:r as uuid), 'project', cast(:p as uuid), 'project') on conflict do nothing")
               .bindparams(r=_id("role", "project:project_admin"), p=pid))


def downgrade() -> None:
    op.execute(sa.text("delete from authz_actions where id = :a").bindparams(a=ACTION))
    op.execute(sa.text("delete from role_permissions where permission_id = (select id from permissions where code = :c)").bindparams(c=CODE))
    op.execute(sa.text("delete from permissions where code = :c").bindparams(c=CODE))
    op.execute("drop table workflow_roles")
    op.execute("alter table workflows drop column role_restricted")
