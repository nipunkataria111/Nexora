"""Knowledge documents: no two documents of one project may have the same title (ignoring letter case)

Revision ID: 0019
Revises: 0018

Documents that already share a title are kept and renamed first, or the unique index could not be built: the earliest keeps
its title, each later one gets " (2)", " (3)", … Only `title` and `updated_at` of those rows change. downgrade() drops the
index; it does not undo the renames.
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_INDEX = "uq_knowledge_documents_project_title"


def _rename_duplicates(conn: sa.Connection) -> None:
    duplicates = conn.execute(
        sa.text(
            "select id, project_id, title from (select id, project_id, title, row_number() over "
            "(partition by project_id, lower(title) order by approved_at, id) as n from knowledge_documents) d "
            "where n > 1 order by project_id, title, id"
        )
    ).all()
    for doc in duplicates:
        number = 2
        while True:
            suffix = f" ({number})"
            title = doc.title[: 300 - len(suffix)] + suffix
            taken = conn.execute(
                sa.text("select 1 from knowledge_documents where project_id = :p and lower(title) = lower(:t)"),
                {"p": doc.project_id, "t": title},
            ).first()
            if taken is None:
                break
            number += 1
        conn.execute(
            sa.text("update knowledge_documents set title = :t, updated_at = now() where id = :i"), {"t": title, "i": doc.id}
        )


def upgrade() -> None:
    conn = op.get_bind()
    # No save may slip in between the renames and the index.
    conn.execute(sa.text("lock table knowledge_documents in share row exclusive mode"))
    if not context.is_offline_mode():  # a generated SQL script (`--sql`) cannot look for duplicates
        _rename_duplicates(conn)
    op.create_index(_INDEX, "knowledge_documents", ["project_id", sa.text("lower(title)")], unique=True)


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="knowledge_documents")
