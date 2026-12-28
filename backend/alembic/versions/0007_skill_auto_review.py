"""skills: no manual review. Backfill reviewed versions, make each skill's latest version current, drop skill:review

Revision ID: 0007
Revises: 0006

Data-only (no table, column or constraint changes). Every skill version is now written reviewed and current by the backend, so:
* unreviewed versions are marked reviewed (reviewed_by = the version's author, else the skill's creator; reviewed_at = created_at).
  The skill_versions immutability trigger allows exactly these review fields to change; body/hash/frontmatter are untouched.
* each skill's current_version_id is moved to its latest version (row_version bumped, so stale ETags are refused). Agent pins
  (agent_skills.pinned_version_id) are not touched. NOTE: content that was waiting for review becomes live for attached agents.
* the system permission skill:review (and its role grants) is removed; nothing checks it any more.
No version, history or audit row is deleted. downgrade() restores the permission (granted to system_admin only, as seeded by 0001);
the review backfill and current-version moves are NOT reverted (the earlier state cannot be told apart).
"""
import uuid

import sqlalchemy as sa
from alembic import op

from nexus.infrastructure.db.seed_catalogue import PERMISSIONS, REMOVALS_0007

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # same namespace as 0001 -> same deterministic ids


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


def upgrade() -> None:
    op.execute("""
        update skill_versions v
           set reviewed = true, reviewed_by = coalesce(v.created_by, s.created_by), reviewed_at = v.created_at
          from skills s
         where s.id = v.skill_id and not v.reviewed and coalesce(v.created_by, s.created_by) is not null""")
    op.execute("""
        update skills s set current_version_id = l.id, row_version = s.row_version + 1
          from (select distinct on (skill_id) id, skill_id from skill_versions order by skill_id, version desc) l
         where l.skill_id = s.id and s.current_version_id is distinct from l.id""")
    for code in REMOVALS_0007:
        op.execute(sa.text("delete from role_permissions where permission_id = (select id from permissions where code = :c)")
                   .bindparams(c=code))
        op.execute(sa.text("delete from permissions where code = :c").bindparams(c=code))


def downgrade() -> None:
    seeded = {c: (s, cat, d) for c, s, cat, d in PERMISSIONS}
    for code in REMOVALS_0007:
        scope, category, desc = seeded[code]
        op.execute(sa.text("insert into permissions (id, code, scope, category, description) "
                           "values (cast(:i as uuid), :c, :s, :cat, :d) on conflict (code) do nothing")
                   .bindparams(i=_id("permission", code), c=code, s=scope, cat=category, d=desc))
        op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                           "select cast(:r as uuid), :s, id, :s from permissions where code = :c on conflict do nothing")
                   .bindparams(r=_id("role", f"{scope}:system_admin"), s=scope, c=code))
