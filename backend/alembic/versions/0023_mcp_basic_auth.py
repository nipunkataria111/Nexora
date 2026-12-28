"""MCP authentication type `basic`: the user enters a user name (often an e-mail) and an API token, the server builds the header

Revision ID: 0023
Revises: 0022

Only two check constraints are widened (`mcp_servers.auth_type`, `mcp_credentials.kind`); no row is changed, so every existing
connection and credential behaves exactly as before. downgrade() refuses while a connection or credential uses `basic`: it would
otherwise have to delete someone's integration or stored account. Change those connections to another authentication type first.
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

OLD_AUTH = "auth_type in ('none','bearer','headers')"
NEW_AUTH = "auth_type in ('none','bearer','headers','basic')"
OLD_KIND = "kind in ('bearer','headers')"
NEW_KIND = "kind in ('bearer','headers','basic')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", type_="check")
    op.create_check_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", NEW_AUTH)
    op.drop_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", type_="check")
    op.create_check_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", NEW_KIND)


def downgrade() -> None:
    conn = op.get_bind()
    in_use = conn.execute(
        sa.text(
            "select (select count(*) from mcp_servers where auth_type = 'basic') "
            "+ (select count(*) from mcp_credentials where kind = 'basic')"
        )
    ).scalar_one()
    if in_use:
        raise RuntimeError(
            f"{in_use} MCP connection(s) or credential(s) use authentication type 'basic': change them to another type first"
        )
    op.drop_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", type_="check")
    op.create_check_constraint(op.f("ck_mcp_credentials_kind"), "mcp_credentials", OLD_KIND)
    op.drop_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", type_="check")
    op.create_check_constraint(op.f("ck_mcp_servers_auth_type"), "mcp_servers", OLD_AUTH)
