"""Dynamic MCP integrations: connections, credentials, discovered tool catalogue and versioned definitions

Revision ID: 0009
Revises: 0008

Additive only: four new tables, two nullable columns on `tools`, one on `tool_invocations`. No existing row is read or changed,
and the existing constraints on `tools` stay (`kind` already allowed 'mcp'). downgrade() removes the integrations: tools that
came from a connection are soft-deleted first (history keeps referring to them), then the new columns and tables are dropped.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _id() -> sa.Column:
    return sa.Column("id", _UUID, server_default=sa.text("gen_random_uuid()"), nullable=False)


def _time(name: str, *, now: bool = False) -> sa.Column:
    default = sa.text("now()") if now else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=not now)


def _user(table: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([name], ["users.id"], name=op.f(f"fk_{table}_{name}_users"))


def upgrade() -> None:
    op.create_table(
        "mcp_servers",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("alias", sa.String(length=24), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("auth_type", sa.String(length=16), nullable=False),
        sa.Column("credential_scope", sa.String(length=16), server_default="project", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=16), server_default="unverified", nullable=False),
        sa.Column("protocol_version", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        _time("last_error_at"),
        _time("last_tested_at"),
        _time("last_synced_at"),
        sa.Column("sync_lease_owner", sa.Text(), nullable=True),
        _time("sync_lease_expires_at"),
        sa.Column("created_by", _UUID, nullable=True),
        sa.Column("updated_by", _UUID, nullable=True),
        _time("deleted_at"),
        sa.Column("row_version", sa.Integer(), server_default="1", nullable=False),
        _time("created_at", now=True),
        _time("updated_at", now=True),
        sa.CheckConstraint("auth_type in ('none','bearer','headers')", name=op.f("ck_mcp_servers_auth_type")),
        sa.CheckConstraint("credential_scope in ('project','user')", name=op.f("ck_mcp_servers_credential_scope")),
        sa.CheckConstraint("state in ('unverified','connected','error','disconnected')", name=op.f("ck_mcp_servers_state")),
        sa.CheckConstraint("coalesce(timeout_seconds,1) between 1 and 3600", name=op.f("ck_mcp_servers_timeout")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_mcp_servers_project_id_projects"),
                                ondelete="RESTRICT"),
        _user("mcp_servers", "created_by"),
        _user("mcp_servers", "updated_by"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_servers")),
        sa.UniqueConstraint("project_id", "id", name="uq_mcp_servers_project_id_id"),
    )
    op.execute("create unique index uq_mcp_servers_name_lower on mcp_servers (project_id, lower(name)) where deleted_at is null")
    op.create_index("uq_mcp_servers_alias", "mcp_servers", ["project_id", "alias"], unique=True,
                    postgresql_where=sa.text("deleted_at is null"))

    op.create_table(
        "mcp_credentials",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("server_id", _UUID, nullable=False),
        sa.Column("scope", sa.String(length=16), server_default="project", nullable=False),
        sa.Column("user_id", _UUID, nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("encryption_key_id", sa.Text(), nullable=True),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=True),
        _time("expires_at"),
        sa.Column("granted_scopes", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("generation", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_by", _UUID, nullable=True),
        sa.Column("updated_by", _UUID, nullable=True),
        sa.Column("row_version", sa.Integer(), server_default="1", nullable=False),
        _time("created_at", now=True),
        _time("updated_at", now=True),
        sa.CheckConstraint("scope in ('project','user')", name=op.f("ck_mcp_credentials_scope")),
        sa.CheckConstraint("(scope = 'user') = (user_id is not null)", name=op.f("ck_mcp_credentials_scope_user")),
        sa.CheckConstraint("kind in ('bearer','headers')", name=op.f("ck_mcp_credentials_kind")),
        sa.CheckConstraint("state in ('active','expired','revoked','reauth_required')", name=op.f("ck_mcp_credentials_state")),
        sa.CheckConstraint("(ciphertext is null) = (encryption_key_id is null)", name=op.f("ck_mcp_credentials_ciphertext_pair")),
        sa.CheckConstraint("state <> 'active' or ciphertext is not null", name=op.f("ck_mcp_credentials_active_has_value")),
        sa.ForeignKeyConstraint(["project_id", "server_id"], ["mcp_servers.project_id", "mcp_servers.id"],
                                name=op.f("fk_mcp_credentials_project_id_mcp_servers"), ondelete="CASCADE"),
        _user("mcp_credentials", "user_id"),
        _user("mcp_credentials", "created_by"),
        _user("mcp_credentials", "updated_by"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_credentials")),
    )
    op.create_index("uq_mcp_credentials_project_scope", "mcp_credentials", ["server_id"], unique=True,
                    postgresql_where=sa.text("scope = 'project'"))
    op.create_index("uq_mcp_credentials_user_scope", "mcp_credentials", ["server_id", "user_id"], unique=True,
                    postgresql_where=sa.text("scope = 'user'"))

    op.create_table(
        "mcp_catalog_tools",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("server_id", _UUID, nullable=False),
        sa.Column("remote_name", sa.Text(), nullable=False),
        sa.Column("present", sa.Boolean(), server_default="true", nullable=False),
        _time("last_seen_at"),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("current_fingerprint", sa.String(length=64), nullable=True),
        _time("meaning_changed_at"),
        _time("created_at", now=True),
        sa.ForeignKeyConstraint(["project_id", "server_id"], ["mcp_servers.project_id", "mcp_servers.id"],
                                name=op.f("fk_mcp_catalog_tools_project_id_mcp_servers"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_catalog_tools")),
        sa.UniqueConstraint("project_id", "id", name="uq_mcp_catalog_tools_project_id_id"),
        sa.UniqueConstraint("server_id", "remote_name", name="uq_mcp_catalog_tools_server_name"),
    )

    op.create_table(
        "mcp_tool_definitions",
        _id(),
        sa.Column("project_id", _UUID, nullable=False),
        sa.Column("catalog_tool_id", _UUID, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("input_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("annotations", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("review_state", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("reviewed_by", _UUID, nullable=True),
        _time("reviewed_at"),
        _time("created_at", now=True),
        sa.CheckConstraint("review_state in ('pending','approved','rejected')", name=op.f("ck_mcp_tool_definitions_review_state")),
        sa.CheckConstraint("review_state = 'pending' or reviewed_at is not null", name=op.f("ck_mcp_tool_definitions_reviewed")),
        sa.ForeignKeyConstraint(["project_id", "catalog_tool_id"], ["mcp_catalog_tools.project_id", "mcp_catalog_tools.id"],
                                name="fk_mcp_tool_definitions_catalog_tool", ondelete="CASCADE"),
        _user("mcp_tool_definitions", "reviewed_by"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_tool_definitions")),
        sa.UniqueConstraint("project_id", "id", name="uq_mcp_tool_definitions_project_id_id"),
        sa.UniqueConstraint("catalog_tool_id", "version", name="uq_mcp_tool_definitions_version"),
        sa.UniqueConstraint("catalog_tool_id", "fingerprint", name="uq_mcp_tool_definitions_fingerprint"),
    )

    for table in ("mcp_servers", "mcp_credentials"):
        op.execute(f"create trigger trg_{table}_updated_at before update on {table} for each row execute function set_updated_at()")
    # A definition version is what a reviewer saw: only the review columns may change.
    op.execute("""
        create function protect_mcp_definition() returns trigger language plpgsql as $$
        begin
          if new.catalog_tool_id <> old.catalog_tool_id or new.version <> old.version or new.fingerprint <> old.fingerprint
             or new.name <> old.name or new.description <> old.description or new.input_schema <> old.input_schema
             or new.output_schema is distinct from old.output_schema or new.annotations <> old.annotations then
            raise exception 'MCP tool definitions are immutable; record a new version';
          end if;
          return new;
        end $$""")
    op.execute("create trigger trg_mcp_tool_definitions_immutable before update on mcp_tool_definitions "
               "for each row execute function protect_mcp_definition()")

    op.add_column("tools", sa.Column("mcp_catalog_tool_id", _UUID, nullable=True))
    op.add_column("tools", sa.Column("mcp_definition_id", _UUID, nullable=True))
    op.create_foreign_key("fk_tools_mcp_catalog_tool", "tools", "mcp_catalog_tools",
                          ["project_id", "mcp_catalog_tool_id"], ["project_id", "id"])
    op.create_foreign_key("fk_tools_mcp_definition", "tools", "mcp_tool_definitions",
                          ["project_id", "mcp_definition_id"], ["project_id", "id"])
    op.create_check_constraint(op.f("ck_tools_mcp_pair"), "tools", "(mcp_catalog_tool_id is null) = (mcp_definition_id is null)")
    op.create_check_constraint(op.f("ck_tools_mcp_kind"), "tools", "mcp_catalog_tool_id is null or kind = 'mcp'")
    op.create_index("uq_tools_mcp_catalog_tool", "tools", ["mcp_catalog_tool_id"], unique=True,
                    postgresql_where=sa.text("deleted_at is null and mcp_catalog_tool_id is not null"))

    op.add_column("tool_invocations", sa.Column("mcp_definition_id", _UUID, nullable=True))
    op.create_foreign_key(op.f("fk_tool_invocations_mcp_definition_id_mcp_tool_definitions"), "tool_invocations",
                          "mcp_tool_definitions", ["mcp_definition_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint(op.f("fk_tool_invocations_mcp_definition_id_mcp_tool_definitions"), "tool_invocations",
                       type_="foreignkey")
    op.drop_column("tool_invocations", "mcp_definition_id")

    op.execute("update tools set deleted_at = coalesce(deleted_at, now()), enabled = false where mcp_catalog_tool_id is not null")
    op.drop_index("uq_tools_mcp_catalog_tool", table_name="tools")
    op.drop_constraint(op.f("ck_tools_mcp_kind"), "tools", type_="check")
    op.drop_constraint(op.f("ck_tools_mcp_pair"), "tools", type_="check")
    op.drop_constraint("fk_tools_mcp_definition", "tools", type_="foreignkey")
    op.drop_constraint("fk_tools_mcp_catalog_tool", "tools", type_="foreignkey")
    op.drop_column("tools", "mcp_definition_id")
    op.drop_column("tools", "mcp_catalog_tool_id")

    op.drop_table("mcp_tool_definitions")
    op.execute("drop function protect_mcp_definition()")
    op.drop_table("mcp_catalog_tools")
    op.drop_table("mcp_credentials")
    op.drop_table("mcp_servers")
