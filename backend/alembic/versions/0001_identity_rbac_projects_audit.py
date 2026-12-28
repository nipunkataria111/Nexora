"""initial identity, rbac, projects, audit schema + permission/role seed

Revision ID: 0001
Revises:
"""
import uuid

import sqlalchemy as sa
from alembic import op

from nexus.infrastructure.db.seed_catalogue import BUILT_IN_ROLES, PERMISSIONS

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # fixed namespace -> deterministic, idempotent ids


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


def upgrade() -> None:
    op.create_table('audit_logs',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actor_user_id', sa.UUID(), nullable=True),
    sa.Column('actor_kind', sa.String(length=16), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('target_type', sa.Text(), nullable=False),
    sa.Column('target_id', sa.Text(), nullable=True),
    sa.Column('outcome', sa.String(length=16), nullable=False),
    sa.Column('request_id', sa.Text(), nullable=True),
    sa.Column('ip', sa.dialects.postgresql.INET(), nullable=True),
    sa.Column('details', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index('ix_audit_logs_action', 'audit_logs', ['action'], unique=False)
    op.create_index('ix_audit_logs_actor_occurred', 'audit_logs', ['actor_user_id', 'occurred_at'], unique=False)
    op.create_index('ix_audit_logs_project_occurred', 'audit_logs', ['project_id', 'occurred_at'], unique=False)
    op.create_table('domains',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_domains')),
    sa.UniqueConstraint('name', name=op.f('uq_domains_name'))
    )
    op.create_table('permissions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('scope', sa.String(length=8), nullable=False),
    sa.Column('category', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.CheckConstraint("scope in ('system','project')", name=op.f('ck_permissions_scope')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_permissions')),
    sa.UniqueConstraint('code', name=op.f('uq_permissions_code')),
    sa.UniqueConstraint('id', 'scope', name='uq_permissions_id_scope')
    )
    op.create_table('roles',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('normalized_name', sa.Text(), nullable=False),
    sa.Column('scope', sa.String(length=8), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('built_in', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("scope in ('system','project')", name=op.f('ck_roles_scope')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_roles')),
    sa.UniqueConstraint('id', 'scope', name='uq_roles_id_scope'),
    sa.UniqueConstraint('scope', 'normalized_name', name='uq_roles_scope_normalized_name')
    )
    op.create_table('tenants',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenants')),
    sa.UniqueConstraint('name', name=op.f('uq_tenants_name'))
    )
    op.create_table('users',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('kind', sa.String(length=16), server_default='user', nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('email', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('status_reason', sa.Text(), nullable=True),
    sa.Column('approved_by', sa.UUID(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('authz_epoch', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('legacy_subject', sa.Text(), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind in ('user','service')", name=op.f('ck_users_kind')),
    sa.CheckConstraint("status in ('pending','approved','rejected','disabled')", name=op.f('ck_users_status')),
    sa.ForeignKeyConstraint(['approved_by'], ['users.id'], name=op.f('fk_users_approved_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    op.create_index('ix_users_status', 'users', ['status'], unique=False)
    op.create_table('projects',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('phase', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=True),
    sa.Column('domain_id', sa.UUID(), nullable=True),
    sa.Column('project_manager_id', sa.UUID(), nullable=True),
    sa.Column('start_date', sa.DateTime(timezone=True), nullable=True),
    sa.Column('config_revision', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('authz_epoch', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('active','inactive','archived')", name=op.f('ck_projects_status')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_projects_created_by_users')),
    sa.ForeignKeyConstraint(['domain_id'], ['domains.id'], name=op.f('fk_projects_domain_id_domains')),
    sa.ForeignKeyConstraint(['project_manager_id'], ['users.id'], name=op.f('fk_projects_project_manager_id_users')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_projects_tenant_id_tenants')),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_projects_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_projects'))
    )
    op.create_index('ix_projects_status', 'projects', ['status'], unique=False)
    op.create_table('role_permissions',
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('permission_id', sa.UUID(), nullable=False),
    sa.Column('role_scope', sa.String(length=8), nullable=False),
    sa.Column('permission_scope', sa.String(length=8), nullable=False),
    sa.CheckConstraint('role_scope = permission_scope', name=op.f('ck_role_permissions_scope_match')),
    sa.ForeignKeyConstraint(['permission_id', 'permission_scope'], ['permissions.id', 'permissions.scope'], name=op.f('fk_role_permissions_permission_id_permissions'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['role_id', 'role_scope'], ['roles.id', 'roles.scope'], name=op.f('fk_role_permissions_role_id_roles'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('role_id', 'permission_id', name=op.f('pk_role_permissions'))
    )
    op.create_table('system_role_assignments',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('role_scope', sa.String(length=8), server_default='system', nullable=False),
    sa.Column('assigned_by', sa.UUID(), nullable=True),
    sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role_scope = 'system'", name=op.f('ck_system_role_assignments_system_scope')),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], name=op.f('fk_system_role_assignments_assigned_by_users')),
    sa.ForeignKeyConstraint(['role_id', 'role_scope'], ['roles.id', 'roles.scope'], name=op.f('fk_system_role_assignments_role_id_roles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_system_role_assignments_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'role_id', name=op.f('pk_system_role_assignments'))
    )
    op.create_table('user_identities',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('issuer', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False),
    sa.Column('tenant_id', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_identities_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_identities')),
    sa.UniqueConstraint('issuer', 'subject', name='uq_user_identities_issuer_subject')
    )
    op.create_index(op.f('ix_user_identities_user_id'), 'user_identities', ['user_id'], unique=False)
    op.create_table('api_keys',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('prefix', sa.Text(), nullable=False),
    sa.Column('secret_hmac', sa.LargeBinary(), nullable=False),
    sa.Column('scopes', sa.dialects.postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_api_keys_created_by_users')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_api_keys_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_api_keys')),
    sa.UniqueConstraint('prefix', name=op.f('uq_api_keys_prefix'))
    )
    op.create_index(op.f('ix_api_keys_project_id'), 'api_keys', ['project_id'], unique=False)
    op.create_table('project_memberships',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('functional_role', sa.Text(), nullable=True),
    sa.Column('added_by', sa.UUID(), nullable=True),
    sa.Column('added_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('active','suspended')", name=op.f('ck_project_memberships_status')),
    sa.ForeignKeyConstraint(['added_by'], ['users.id'], name=op.f('fk_project_memberships_added_by_users')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_project_memberships_project_id_projects'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_project_memberships_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_memberships')),
    sa.UniqueConstraint('project_id', 'id', name='uq_project_memberships_project_id_id'),
    sa.UniqueConstraint('project_id', 'user_id', name='uq_project_memberships_project_user')
    )
    op.create_index(op.f('ix_project_memberships_user_id'), 'project_memberships', ['user_id'], unique=False)
    op.create_table('project_member_roles',
    sa.Column('membership_id', sa.UUID(), nullable=False),
    sa.Column('role_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('role_scope', sa.String(length=8), server_default='project', nullable=False),
    sa.Column('assigned_by', sa.UUID(), nullable=True),
    sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role_scope = 'project'", name=op.f('ck_project_member_roles_project_scope')),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], name=op.f('fk_project_member_roles_assigned_by_users')),
    sa.ForeignKeyConstraint(['project_id', 'membership_id'], ['project_memberships.project_id', 'project_memberships.id'], name=op.f('fk_project_member_roles_project_id_project_memberships'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['role_id', 'role_scope'], ['roles.id', 'roles.scope'], name=op.f('fk_project_member_roles_role_id_roles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('membership_id', 'role_id', name=op.f('pk_project_member_roles'))
    )

    op.execute("create unique index uq_users_email_lower on users (lower(email)) where email is not null")
    op.execute("create unique index uq_projects_name_lower on projects (lower(name)) where deleted_at is null")
    op.execute("""
        create function set_updated_at() returns trigger language plpgsql as $$
        begin new.updated_at = now(); return new; end $$""")
    for t in ("users", "roles", "projects"):
        op.execute(f"create trigger trg_{t}_updated_at before update on {t} "
                   f"for each row execute function set_updated_at()")
    op.execute("""
        create function reject_mutation() returns trigger language plpgsql as $$
        begin raise exception 'table % is append-only', tg_table_name; end $$""")
    op.execute("create trigger trg_audit_logs_append_only before update or delete on audit_logs "
               "for each row execute function reject_mutation()")
    op.execute("""
        create function protect_built_in_roles() returns trigger language plpgsql as $$
        begin
          if old.built_in then raise exception 'built-in roles are immutable'; end if;
          return coalesce(new, old);
        end $$""")
    op.execute("create trigger trg_roles_protect before update or delete on roles "
               "for each row execute function protect_built_in_roles()")

    perm_ids = {c: _id("permission", c) for c, *_ in PERMISSIONS}
    for code, scope, category, desc in PERMISSIONS:
        op.execute(sa.text("insert into permissions (id, code, scope, category, description) "
                           "values (cast(:i as uuid), :c, :s, :cat, :d) on conflict (code) do nothing")
                   .bindparams(i=perm_ids[code], c=code, s=scope, cat=category, d=desc))
    for name, scope, desc, codes in BUILT_IN_ROLES:
        rid = _id("role", f"{scope}:{name}")
        op.execute(sa.text("insert into roles (id, name, normalized_name, scope, description, built_in) "
                           "values (cast(:i as uuid), :n, :n, :s, :d, true) on conflict do nothing")
                   .bindparams(i=rid, n=name, s=scope, d=desc))
        for code in codes:
            op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                               "values (cast(:r as uuid), :s, cast(:p as uuid), :s) on conflict do nothing")
                       .bindparams(r=rid, s=scope, p=perm_ids[code]))


def downgrade() -> None:
    # Dev-only safety: data migration of seed rows is dropped with the tables.
    for t in ("audit_logs", "roles", "projects"):
        op.execute(f"drop trigger if exists trg_{t}_append_only on {t}")
    op.execute("drop function if exists protect_built_in_roles() cascade")
    op.execute("drop function if exists reject_mutation() cascade")
    op.execute("drop function if exists set_updated_at() cascade")
    op.drop_table('project_member_roles')
    op.drop_table('project_memberships')
    op.drop_table('api_keys')
    op.drop_table('user_identities')
    op.drop_table('system_role_assignments')
    op.drop_table('role_permissions')
    op.drop_table('projects')
    op.drop_table('users')
    op.drop_table('tenants')
    op.drop_table('roles')
    op.drop_table('permissions')
    op.drop_table('domains')
    op.drop_table('audit_logs')
