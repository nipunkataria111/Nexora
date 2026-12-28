"""add project permission secret:manage (create/delete secret references) and grant it to project_admin

Revision ID: 0003
Revises: 0002
"""
import uuid

import sqlalchemy as sa
from alembic import op

from nexus.infrastructure.db.seed_catalogue import ADDITIONS_0003, ROLE_ADDITIONS_0003

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # same namespace as 0001 -> same deterministic ids


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


def upgrade() -> None:
    for code, scope, category, desc in ADDITIONS_0003:
        op.execute(sa.text("insert into permissions (id, code, scope, category, description) "
                           "values (cast(:i as uuid), :c, :s, :cat, :d) on conflict (code) do nothing")
                   .bindparams(i=_id("permission", code), c=code, s=scope, cat=category, d=desc))
    scopes = {c: s for c, s, *_ in ADDITIONS_0003}
    for role, codes in ROLE_ADDITIONS_0003.items():
        for code in codes:
            op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                               "values (cast(:r as uuid), :s, cast(:p as uuid), :s) on conflict do nothing")
                       .bindparams(r=_id("role", f"{scopes[code]}:{role}"), s=scopes[code], p=_id("permission", code)))


def downgrade() -> None:
    for code, *_ in ADDITIONS_0003:
        op.execute(sa.text("delete from role_permissions where permission_id = cast(:p as uuid)").bindparams(p=_id("permission", code)))
        op.execute(sa.text("delete from permissions where code = :c").bindparams(c=code))
