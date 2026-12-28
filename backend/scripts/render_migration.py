"""Render create-table ops for the current models (diff vs an EMPTY in-memory SQLite). No PostgreSQL access."""
import sys

import sqlalchemy as sa
from alembic.autogenerate import produce_migrations, render_python_code
from alembic.migration import MigrationContext

import nexus.infrastructure.db.models  # noqa: F401
from nexus.infrastructure.db.base import Base

EXISTING = set(sys.argv[1:])  # tables already created by earlier migrations (excluded from the diff)


def include(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in EXISTING) and not (
        type_ in ("index", "unique_constraint", "foreign_key_constraint")
        and getattr(getattr(obj, "table", None), "name", None) in EXISTING)


with sa.create_engine("sqlite://").connect() as c:
    ctx = MigrationContext.configure(c, opts={"compare_type": True, "include_object": include})
    script = produce_migrations(ctx, Base.metadata)
    sys.stdout.write(render_python_code(script.upgrade_ops, render_as_batch=False, sqlalchemy_module_prefix="sa."))
