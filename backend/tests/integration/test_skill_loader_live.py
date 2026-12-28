import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.core.config import get_settings
from nexus.infrastructure.db.safety import verify_target
from nexus.maf.skills import load_agent_skill_records

s = get_settings()
verify_target(s.database_host, s.database_port, s.database_name, s.database_user)


@pytest.fixture
async def conn():
    eng = create_async_engine(s.database_url("postgresql+asyncpg"))
    async with eng.connect() as c:
        yield c
        await c.rollback()
    await eng.dispose()


async def seed(c, pinned: bool):
    ids = {k: str(uuid.uuid4()) for k in ("u", "p", "a", "s", "v1", "v2")}
    await c.execute(text("insert into users (id, display_name) values (:u, 'u')"), ids)
    await c.execute(text("insert into projects (id, name) values (:p, :pn)"), {**ids, "pn": "p" + ids["p"]})
    await c.execute(text("insert into agents (id, project_id, name) values (:a, :p, 'ag')"), ids)
    await c.execute(
        text("insert into skills (id, scope, name, status) values (:s, 'library', :n, 'active')"), {**ids, "n": "sk" + ids["s"]}
    )
    await c.execute(
        text(
            "insert into skill_versions (id, skill_id, version, body, body_sha256, reviewed, reviewed_by, reviewed_at)"
            " values (:v1, :s, 1, 'REVIEWED-V1', repeat('a',64), true, :u, now())"
        ),
        ids,
    )
    await c.execute(
        text(
            "insert into skill_versions (id, skill_id, version, body, body_sha256)"
            " values (:v2, :s, 2, 'UNREVIEWED-V2', repeat('b',64))"
        ),
        ids,
    )
    await c.execute(text("update skills set current_version_id = :v2 where id = :s"), ids)
    await c.execute(
        text(
            "insert into agent_skills (agent_id, skill_id, project_id, pinned_version_id)"
            " values (:a, :s, :p, case when :pin then cast(:v1 as uuid) end)"
        ),
        {**ids, "pin": pinned},
    )
    return ids


async def test_current_version_is_served_with_no_review_gate(conn):
    ids = await seed(conn, pinned=False)
    recs = await load_agent_skill_records(conn, uuid.UUID(ids["a"]))
    assert [r.body for r in recs] == ["UNREVIEWED-V2"]  # even a legacy unreviewed row: review no longer gates execution


async def test_pinned_version_is_served_not_the_newer_current_one(conn):
    ids = await seed(conn, pinned=True)
    recs = await load_agent_skill_records(conn, uuid.UUID(ids["a"]))
    assert [r.body for r in recs] == ["REVIEWED-V1"]


async def test_inactive_or_deleted_skill_excluded(conn):
    ids = await seed(conn, pinned=True)
    await conn.execute(text("update skills set status='inactive' where id=:s"), ids)
    assert await load_agent_skill_records(conn, uuid.UUID(ids["a"])) == []
