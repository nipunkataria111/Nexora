"""permissions of the Documents page

Revision ID: 0017
Revises: 0016

The Documents page was open to platform administrators only. It now has its own project permissions, given to roles like any other:

* `document:read`   (action `document.read`)    see the page and a project's uploaded documents
* `document:delete` (action `document.delete`)  delete one there

Both go to the built-in project administrator role, which holds every project permission. No other role receives them here.
The documents live in the separate RAG service, so these actions decide what the application offers; no route of this API serves them.

All literals are frozen in this file so migration history cannot drift.
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # same namespace as 0001 -> same deterministic ids
PERMISSIONS = [
    ("document:read", "document.read", "View a project's uploaded documents"),
    ("document:delete", "document.delete", "Delete a project's uploaded documents"),
]


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


def upgrade() -> None:
    for code, action, description in PERMISSIONS:
        pid = _id("permission", code)
        op.execute(sa.text("insert into permissions (id, code, scope, category, description) values "
                           "(cast(:i as uuid), :c, 'project', 'document', :d) on conflict (code) do nothing")
                   .bindparams(i=pid, c=code, d=description))
        op.execute(sa.text("insert into authz_actions (id, scope, resource_type, description) values (:a, 'project', 'document', :d) "
                           "on conflict do nothing").bindparams(a=action, d=description))
        op.execute(sa.text("insert into authz_action_requirements (action_id, permission_code, mode) values (:a, :c, 'all') "
                           "on conflict do nothing").bindparams(a=action, c=code))
        op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                           "values (cast(:r as uuid), 'project', cast(:p as uuid), 'project') on conflict do nothing")
                   .bindparams(r=_id("role", "project:project_admin"), p=pid))


def downgrade() -> None:
    for code, action, _ in PERMISSIONS:
        op.execute(sa.text("delete from authz_actions where id = :a").bindparams(a=action))
        op.execute(sa.text("delete from role_permissions where permission_id = (select id from permissions where code = :c)")
                   .bindparams(c=code))
        op.execute(sa.text("delete from permissions where code = :c").bindparams(c=code))
