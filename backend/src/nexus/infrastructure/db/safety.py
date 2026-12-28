"""Fail-closed migration target guard. Used by the wrapper CLI and by alembic/env.py.

The target database, port and user come ONLY from .env (DATABASE_NAME / DATABASE_PORT / DATABASE_USER); nothing about
the target is hardcoded here. The guard still enforces: a loopback host (or the one remote host named in
DATABASE_REMOTE_HOST, reached over TLS), all target values present, and that the live connection is really that
database/user/port (plus the pinned server identity, if a pin exists).
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from nexus.core.config import Settings, get_settings
from nexus.core.errors import MigrationGuardError

APPROVED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
IDENTITY_PIN = Path(".local/db-identity")


def verify_target(
    host: str | None, port: int | None, database: str | None, user: str | None, *, approved_remote_host: str = ""
) -> None:
    """Static check of the configured URL parts. Messages never contain the password."""
    problems = []
    if host not in APPROVED_HOSTS and not (approved_remote_host and host == approved_remote_host):
        problems.append("host")
    if not port:
        problems.append("port")
    if not database:
        problems.append("database")
    if not user:
        problems.append("user")
    if problems:
        raise MigrationGuardError(f"Migration target not approved (mismatched: {', '.join(problems)})")


def verify_settings(s: Settings) -> None:
    """`verify_target` for the configured database, honouring the explicitly approved remote host."""
    verify_target(
        s.database_host,
        s.database_port,
        s.database_name,
        s.database_user,
        approved_remote_host=s.approved_remote_database_host,
    )


def verify_server(conn: Connection, pin_path: Path = IDENTITY_PIN) -> Mapping[str, Any]:
    """Live check: the connected server must be the database/user/port configured in .env; compares pinned identity."""
    s = get_settings()
    row = (
        conn.execute(
            text(
                "select current_database() as db, current_user as usr, inet_server_port() as port, "
                "(select system_identifier::text from pg_control_system()) as sysid"
            )
        )
        .mappings()
        .one()
    )
    if (row["db"], row["usr"], row["port"]) != (s.database_name, s.database_user, s.database_port):
        raise MigrationGuardError("Connected server does not match the configured target")
    if pin_path.exists() and pin_path.read_text().strip() != row["sysid"]:
        raise MigrationGuardError("PostgreSQL server identity differs from the pinned identity")
    return row
