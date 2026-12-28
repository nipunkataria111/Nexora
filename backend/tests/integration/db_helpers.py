"""Committed throw-away run rows (needed for real concurrency across connections); deleted in teardown."""

import uuid
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.core.config import get_settings
from nexus.infrastructure.db.safety import verify_target


def make_engine(pool_size: int = 30):
    s = get_settings()
    verify_target(s.database_host, s.database_port, s.database_name, s.database_user)
    return create_async_engine(s.database_url("postgresql+asyncpg"), pool_size=pool_size, max_overflow=0)


@asynccontextmanager
async def temp_run(engine):
    ids = {k: str(uuid.uuid4()) for k in ("user", "project", "workflow", "version", "run")}
    async with engine.begin() as c:
        await c.execute(text("insert into users (id, display_name) values (:user, 'tmp')"), ids)
        await c.execute(text("insert into projects (id, name) values (:project, :n)"), {**ids, "n": "tmp-" + ids["project"]})
        await c.execute(text("insert into workflows (id, project_id, name) values (:workflow, :project, 'w')"), ids)
        await c.execute(
            text(
                "insert into workflow_versions (id, workflow_id, project_id, version, definition,"
                " definition_sha256) values (:version, :workflow, :project, 1, '{}', repeat('a',64))"
            ),
            ids,
        )
        await c.execute(
            text(
                "insert into runs (id, project_id, workflow_id, workflow_version_id, initiated_by,"
                " principal_kind, instruction, budget, config_snapshot, config_snapshot_sha256) values (:run,"
                " :project, :workflow, :version, :user, 'user', 'i', '{}', '{}', repeat('a',64))"
            ),
            ids,
        )
    try:
        yield ids["run"]
    finally:
        async with engine.begin() as c:
            await c.execute(text("delete from runs where id = :run"), ids)
            await c.execute(text("delete from workflows where id = :workflow"), ids)
            await c.execute(text("delete from projects where id = :project"), ids)
            await c.execute(text("delete from users where id = :user"), ids)
