"""authorization engine: action registry, permission lifecycle, designations, policy epoch

Revision ID: 0015
Revises: 0014

EXPAND step (additive; nothing existing is altered destructively, so older code keeps working against this schema):

* permissions.status / status_reason / kind      permission lifecycle (active | reserved | deprecated | retired) and the two permissions
                                                  that are enforced by the engine itself rather than by a route
* authz_actions + authz_action_requirements      WHAT each action needs, as data (all-of / any-of / foreign-resource permissions)
* authz_policy_epoch (sequence) + triggers       bumped by ANY change to permissions, actions, requirements or role links, even direct SQL
* role_designations                              which role the first administrator / a project's creator receives (replaces name lookups)
* roles.managed_by                               roles owned by another subsystem (per-API-key roles); replaces the `apikey-` name prefix check
* permissions.api_key_allowed                    which permissions an API key may NEVER hold (identities, project existence): data, not a list in code
* role link `project_operator` -> `workflow:execute` the operator role ("operates runs") could never start a run: `run.start` needs both
                                                  `run:create` and `workflow:execute` (BUG-01)
* permission `platform:administer`               the explicit platform exception (all project permissions in every live project),
                                                  granted to the built-in administrator role so existing administrators behave identically

All literals are frozen in this file (not imported from a live module) so migration history cannot drift.
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

NS = uuid.UUID("6b1e2c53-0f4a-4d57-9b8e-3a5d1c7e9f20")  # same namespace as 0001 -> same deterministic ids


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


# (code, scope, category, description): every permission that gets a plain one-permission action named code.replace(":", ".")
DEFAULT_ACTIONS = [
    ("audit_log:read", "system", "audit", "Read audit logs"),
    ("llm_configuration:manage", "system", "llm", "Manage LLM configurations"),
    ("llm_configuration:read", "system", "llm", "View LLM configurations"),
    ("permission:read", "system", "role", "View the permission catalogue"),
    ("reference_data:manage", "system", "reference", "Manage tenants and domains"),
    ("role:manage", "system", "role", "Create, edit and delete roles"),
    ("role:read", "system", "role", "View roles"),
    ("skill:manage", "system", "skill", "Create and edit global skills"),
    ("skill:read", "system", "skill", "Read the global skill library"),
    ("system_admin:grant", "system", "user", "Grant or revoke the system administrator role"),
    ("user:approve", "system", "user", "Approve pending users"),
    ("user:disable", "system", "user", "Disable users"),
    ("user:enable", "system", "user", "Re-enable users"),
    ("user:read", "system", "user", "View users"),
    ("user:reject", "system", "user", "Reject pending users"),
    ("agent:create", "project", "agent", "Create agents"),
    ("agent:delete", "project", "agent", "Delete agents"),
    ("agent:read", "project", "agent", "View agents"),
    ("agent:update", "project", "agent", "Update agents"),
    ("api_key:manage", "project", "api_key", "Manage project API keys"),
    ("artifact:read", "project", "artifact", "Read artifacts"),
    ("member:manage", "project", "member", "Add, update and remove members"),
    ("member:read", "project", "member", "View project members"),
    ("project:delete", "project", "project", "Delete the project"),
    ("project:read", "project", "project", "Read the project"),
    ("project:update", "project", "project", "Update the project"),
    ("role:assign", "project", "role", "Assign project roles to members"),
    ("run:approve", "project", "run", "Approve or reject tool calls"),
    ("run:cancel", "project", "run", "Cancel own runs"),
    ("run:provide_input", "project", "run", "Answer agent input requests"),
    ("run:read", "project", "run", "View runs, events and usage"),
    ("run:resume", "project", "run", "Resume runs"),
    ("secret:manage", "project", "secret", "Create and delete project secret references"),
    ("secret:use", "project", "secret", "Attach secret references to tools"),
    ("tool:create", "project", "tool", "Create tools"),
    ("tool:delete", "project", "tool", "Delete tools"),
    ("tool:execute", "project", "tool", "Execute tools on behalf of a run"),
    ("tool:read", "project", "tool", "View tools"),
    ("tool:update", "project", "tool", "Update tools"),
    ("workflow:create", "project", "workflow", "Create workflows"),
    ("workflow:delete", "project", "workflow", "Delete workflows"),
    ("workflow:publish", "project", "workflow", "Publish, pause and activate workflows"),
    ("workflow:read", "project", "workflow", "View workflows"),
    ("workflow:update", "project", "workflow", "Update workflows"),
]

# Compound / owner-aware / platform actions: (id, scope, resource_type, description, [(permission, mode)])
EXPLICIT_ACTIONS = [
    ("run.start", "project", "run", "Start a workflow run", [("run:create", "all"), ("workflow:execute", "all")]),
    ("project.create", "platform", "project", "Create a project", [("project:create", "all"), ("platform:administer", "all")]),
    ("platform.administer", "platform", "platform", "Platform-level administration", [("platform:administer", "all")]),
    # Who counts as a project's "administrator" for the last-administrator rule: whoever holds both. Data, not a role name.
    ("project.govern", "project", "project", "Govern a project's members and roles", [("member:manage", "all"), ("role:assign", "all")]),
    ("knowledge.approve", "project", "knowledge", "Save a run's final output to knowledge", [("artifact:write", "all"), ("run:read", "all")]),
    ("knowledge.delete", "project", "knowledge", "Delete a knowledge document", [("artifact:write", "all"), ("project:update", "foreign_resource")]),
]
# the plain run actions that also have an owner rule: someone else's run needs one more permission
FOREIGN_EXTRAS = [("run.cancel", "run:cancel_any"), ("run.resume", "run:cancel_any")]
# A key may never hold power over identities or the project's existence: it cannot mint other keys, add members, assign roles,
# edit or delete the project (a leaked key must not become a persistent foothold).
NOT_FOR_API_KEYS = ["api_key:manage", "member:manage", "role:assign", "project:update", "project:delete"]


def upgrade() -> None:
    # --- permission lifecycle ------------------------------------------------------------------------------------------------
    op.execute("alter table permissions add column status text not null default 'active', "
               "add column status_reason text, add column kind text not null default 'standard'")
    op.execute("alter table permissions add constraint ck_permissions_status check (status in ('active','reserved','deprecated','retired'))")
    op.execute("alter table permissions add constraint ck_permissions_kind check (kind in ('standard','platform_exception','grant_bypass'))")
    op.execute("alter table permissions add constraint ck_permissions_status_reason check (status = 'active' or status_reason is not null)")
    op.execute("alter table permissions add column api_key_allowed boolean not null default true")
    for code in NOT_FOR_API_KEYS:
        op.execute(sa.text("update permissions set api_key_allowed = false where code = :c").bindparams(c=code))

    # --- registry -----------------------------------------------------------------------------------------------------------
    op.execute("""create table authz_actions (
        id text primary key,
        scope text not null check (scope in ('platform','project')),
        resource_type text,
        description text not null default '',
        status text not null default 'active' check (status in ('active','reserved')),
        status_reason text,
        constraint ck_authz_actions_status_reason check (status = 'active' or status_reason is not null))""")
    op.execute("""create table authz_action_requirements (
        action_id text not null references authz_actions(id) on delete cascade,
        permission_code text not null references permissions(code) on delete restrict on update cascade,
        mode text not null check (mode in ('all','any','foreign_resource')),
        primary key (action_id, permission_code, mode))""")
    op.execute("""create function authz_check_requirement_scope() returns trigger language plpgsql as $$
        declare a_scope text; p_scope text;
        begin
          select scope into a_scope from authz_actions where id = new.action_id;
          select scope into p_scope from permissions where code = new.permission_code;
          if new.mode = 'foreign_resource' then
            if p_scope <> 'project' then raise exception 'a foreign-resource permission must be project scoped'; end if;
          elsif (a_scope = 'platform' and p_scope <> 'system') or (a_scope = 'project' and p_scope <> 'project') then
            raise exception 'permission scope % does not match action scope %', p_scope, a_scope;
          end if;
          return new;
        end $$""")
    op.execute("create trigger trg_authz_requirement_scope before insert or update on authz_action_requirements "
               "for each row execute function authz_check_requirement_scope()")

    # --- policy epoch: a lock-free sequence (no row to contend on), bumped by ANY policy change, even direct SQL ----------------
    op.execute("create sequence authz_policy_epoch")
    op.execute("select nextval('authz_policy_epoch')")
    op.execute("""create function bump_authz_policy_epoch() returns trigger language plpgsql as $$
        begin perform nextval('authz_policy_epoch'); return null; end $$""")
    for t in ("permissions", "authz_actions", "authz_action_requirements", "role_permissions"):
        op.execute(f"create trigger trg_{t}_policy_epoch after insert or update or delete on {t} "
                   f"for each statement execute function bump_authz_policy_epoch()")

    # --- designations and managed roles ---------------------------------------------------------------------------------------
    op.execute("""create table role_designations (
        designation text primary key check (designation in ('platform_bootstrap','project_creator')),
        role_id uuid not null references roles(id) on delete restrict)""")
    op.execute("alter table roles add column managed_by text")
    op.execute("alter table roles add constraint ck_roles_managed_by check (managed_by in ('api_key'))")
    op.execute("update roles set managed_by = 'api_key' where not built_in and name like 'apikey-%'")

    # --- the platform exception permission, granted to the built-in administrator role -----------------------------------------
    pid = _id("permission", "platform:administer")
    op.execute(sa.text("insert into permissions (id, code, scope, category, description, kind) values "
                       "(cast(:i as uuid), 'platform:administer', 'system', 'platform', "
                       "'Platform administrator: acts in every live project with every project permission and may administer the platform', "
                       "'platform_exception') on conflict (code) do nothing").bindparams(i=pid))
    op.execute(sa.text("update permissions set kind = 'grant_bypass' where code = 'role:assign_privileged'"))
    op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                       "values (cast(:r as uuid), 'system', cast(:p as uuid), 'system') on conflict do nothing")
               .bindparams(r=_id("role", "system:system_admin"), p=pid))
    op.execute(sa.text("update permissions set status = 'reserved', status_reason = :why where code = 'run:read_sensitive'")
               .bindparams(why="Reserved: no API returns unredacted tool input/output yet. It becomes enforceable the moment one does."))
    op.execute(sa.text("insert into role_designations (designation, role_id) values "
                       "('platform_bootstrap', cast(:a as uuid)), ('project_creator', cast(:b as uuid)) on conflict do nothing")
               .bindparams(a=_id("role", "system:system_admin"), b=_id("role", "project:project_admin")))

    # --- the action registry ----------------------------------------------------------------------------------------------------
    for code, scope, category, desc in DEFAULT_ACTIONS:
        action_id = code.replace(":", ".")
        op.execute(sa.text("insert into authz_actions (id, scope, resource_type, description) values (:i, :s, :r, :d) on conflict do nothing")
                   .bindparams(i=action_id, s="platform" if scope == "system" else "project", r=category, d=desc))
        op.execute(sa.text("insert into authz_action_requirements (action_id, permission_code, mode) values (:i, :p, 'all') on conflict do nothing")
                   .bindparams(i=action_id, p=code))
    for action_id, scope, resource, desc, reqs in EXPLICIT_ACTIONS:
        op.execute(sa.text("insert into authz_actions (id, scope, resource_type, description) values (:i, :s, :r, :d) on conflict do nothing")
                   .bindparams(i=action_id, s=scope, r=resource, d=desc))
        for perm, mode in reqs:
            op.execute(sa.text("insert into authz_action_requirements (action_id, permission_code, mode) values (:i, :p, :m) on conflict do nothing")
                       .bindparams(i=action_id, p=perm, m=mode))
    for action_id, perm in FOREIGN_EXTRAS:
        op.execute(sa.text("insert into authz_action_requirements (action_id, permission_code, mode) values (:i, :p, 'foreign_resource') on conflict do nothing")
                   .bindparams(i=action_id, p=perm))

    # --- BUG-01: the operator role can start runs ------------------------------------------------------------------------------
    op.execute(sa.text("insert into role_permissions (role_id, role_scope, permission_id, permission_scope) "
                       "values (cast(:r as uuid), 'project', cast(:p as uuid), 'project') on conflict do nothing")
               .bindparams(r=_id("role", "project:project_operator"), p=_id("permission", "workflow:execute")))


def downgrade() -> None:
    op.execute(sa.text("delete from role_permissions where role_id = cast(:r as uuid) and permission_id = cast(:p as uuid)")
               .bindparams(r=_id("role", "project:project_operator"), p=_id("permission", "workflow:execute")))
    pid = _id("permission", "platform:administer")
    op.execute(sa.text("delete from role_permissions where permission_id = cast(:p as uuid)").bindparams(p=pid))
    op.execute("drop table if exists role_designations")
    for t in ("permissions", "authz_actions", "authz_action_requirements", "role_permissions"):
        op.execute(f"drop trigger if exists trg_{t}_policy_epoch on {t}")
    op.execute("drop function if exists bump_authz_policy_epoch()")
    op.execute("drop sequence if exists authz_policy_epoch")
    op.execute("drop table if exists authz_action_requirements")
    op.execute("drop function if exists authz_check_requirement_scope()")
    op.execute("drop table if exists authz_actions")
    op.execute("delete from permissions where code = 'platform:administer'")
    op.execute("alter table roles drop constraint if exists ck_roles_managed_by")
    op.execute("alter table roles drop column if exists managed_by")
    op.execute("alter table permissions drop constraint if exists ck_permissions_status_reason")
    op.execute("alter table permissions drop constraint if exists ck_permissions_kind")
    op.execute("alter table permissions drop constraint if exists ck_permissions_status")
    op.execute("alter table permissions drop column if exists api_key_allowed")
    op.execute("alter table permissions drop column if exists kind, drop column if exists status_reason, drop column if exists status")
