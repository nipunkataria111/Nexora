"""Alembic environment. The migration safety guard runs here AND in the wrapper; there is no bypass."""
from alembic import context
from sqlalchemy import create_engine, text

import nexus.infrastructure.db.models  # noqa: F401
from nexus.core.config import get_settings
from nexus.infrastructure.db.base import Base
from nexus.infrastructure.db.safety import verify_server, verify_settings

ADVISORY_LOCK_KEY = 726_001_001  # serialises concurrent `alembic upgrade`
target_metadata = Base.metadata
settings = get_settings()
verify_settings(settings)
url = settings.database_url("postgresql+psycopg")


def run_offline() -> None:
    context.configure(url=url.render_as_string(hide_password=True), target_metadata=target_metadata,
                      literal_binds=True, dialect_opts={"paramstyle": "named"}, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(url)
    with engine.connect() as conn:
        verify_server(conn)
        conn.execute(text("select pg_advisory_lock(:k)"), {"k": ADVISORY_LOCK_KEY})
        try:
            context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.execute(text("select pg_advisory_unlock(:k)"), {"k": ADVISORY_LOCK_KEY})
            conn.commit()

if context.is_offline_mode():
    run_offline()
else:
    run_online()
