"""MCP authentication type `entra`: each person signs in with Microsoft (Entra ID); the access token is refreshed for them

Revision ID: 0024
Revises: 0023

Additive only, so every existing connection and credential behaves exactly as before:

* `mcp_servers.auth_type` and `mcp_credentials.kind` accept `'entra'`
* `mcp_servers.oauth_scopes`  what a Microsoft sign-in for the connection asks for (NULL for every other type)
* `mcp_oauth_flows`           a sign-in that was started and not yet completed: single use, ten minutes. `id` is the SHA-256 of
                              the `state` sent to Microsoft, so the table never holds a value that completes a sign-in by itself;
                              the flow (PKCE verifier, nonce) is encrypted like credentials.

downgrade() refuses while a connection or credential uses `entra`, rather than deleting someone's integration or sign-in.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)

OLD_AUTH = "auth_type in ('none','bearer','headers','basic')"
NEW_AUTH = "auth_type in ('none','bearer','headers','basic','entra')"
OLD_KIND = "kind in ('bearer','headers','basic')"
NEW_KIND = "kind in ('bearer','headers','basic','entra')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", type_="check")
    op.create_check_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", NEW_AUTH)
    op.drop_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", type_="check")
    op.create_check_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", NEW_KIND)

    op.add_column("mcp_servers", sa.Column("oauth_scopes", postgresql.ARRAY(sa.Text()), nullable=True))
    op.create_check_constraint(
        op.f("ck_mcp_servers_oauth_scopes"),
        "mcp_servers",
        "(auth_type = 'entra') = (oauth_scopes is not null) and coalesce(cardinality(oauth_scopes), 1) between 1 and 10",
    )

    op.create_table(
        "mcp_oauth_flows",
        sa.Column("id", sa.String(length=64), nullable=False),  # hex SHA-256 of the state
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("server_id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("encryption_key_id", sa.Text(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "server_id"],
            ["mcp_servers.project_id", "mcp_servers.id"],
            name=op.f("fk_mcp_oauth_flows_project_id_mcp_servers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_mcp_oauth_flows_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_oauth_flows")),
    )
    op.create_index("ix_mcp_oauth_flows_expires_at", "mcp_oauth_flows", ["expires_at"])


def downgrade() -> None:
    conn = op.get_bind()
    in_use = conn.execute(
        sa.text(
            "select (select count(*) from mcp_servers where auth_type = 'entra') "
            "+ (select count(*) from mcp_credentials where kind = 'entra')"
        )
    ).scalar_one()
    if in_use:
        raise RuntimeError(
            f"{in_use} MCP connection(s) or credential(s) use authentication type 'entra': change them to another type first"
        )
    op.drop_index("ix_mcp_oauth_flows_expires_at", table_name="mcp_oauth_flows")
    op.drop_table("mcp_oauth_flows")
    op.drop_constraint(op.f("ck_mcp_servers_oauth_scopes"), "mcp_servers", type_="check")
    op.drop_column("mcp_servers", "oauth_scopes")
    op.drop_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", type_="check")
    op.create_check_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", OLD_KIND)
    op.drop_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", type_="check")
    op.create_check_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", OLD_AUTH)
