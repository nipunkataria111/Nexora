import uuid
from decimal import Decimal as D

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.application.config_service import resolve_agent_config
from nexus.core.config import get_settings
from nexus.core.errors import NotFoundError
from nexus.domain.config_resolution import ConfigResolutionError
from nexus.infrastructure.db.safety import verify_target

s = get_settings()
verify_target(s.database_host, s.database_port, s.database_name, s.database_user)


@pytest.fixture
async def conn():
    eng = create_async_engine(s.database_url("postgresql+asyncpg"))
    async with eng.connect() as c:
        yield c
        await c.rollback()
    await eng.dispose()


async def seed(c):
    i = {k: str(uuid.uuid4()) for k in ("p", "a", "sr", "cfg")}
    await c.execute(text("insert into projects (id, name) values (:p, :n)"), {**i, "n": "p" + i["p"]})
    await c.execute(
        text("insert into secret_refs (id, name, vault_secret_name) values (:sr, :n, 'v')"), {**i, "n": "s" + i["sr"]}
    )
    await c.execute(
        text("insert into llm_configurations (id, name, provider, secret_ref_id) values (:cfg, :n, 'openai_compatible', :sr)"),
        {**i, "n": "c" + i["cfg"]},
    )
    await c.execute(text("insert into agents (id, project_id, name, model_context_tokens) values (:a, :p, 'ag', 128000)"), i)
    return i


def uid(x):
    return uuid.UUID(x)


async def test_fresh_system_fails_closed_with_all_issues_reported(conn):
    i = await seed(conn)
    with pytest.raises(ConfigResolutionError) as e:
        await resolve_agent_config(conn, uid(i["p"]), uid(i["a"]))  # system_limits all NULL, project_settings absent
    codes = {c.code for c in e.value.issues}
    assert {"config.ceiling_missing", "config.missing"} <= codes


async def test_full_chain_resolves_and_agent_override_wins(conn):
    i = await seed(conn)
    await conn.execute(
        text(
            "update system_limits set max_output_tokens=4000, max_run_tokens=100000, max_run_cost=50,"
            " max_turns=40, max_tool_calls=100, max_concurrent_runs=10, max_temperature=1.5"
        )
    )
    await conn.execute(
        text(
            "insert into project_settings (project_id, default_llm_configuration_id, default_model_id,"
            " temperature, max_output_tokens, max_run_tokens, max_run_cost, max_turns, max_tool_calls)"
            " values (:p, :cfg, 'm1', 0.7, 2000, 50000, 20, 20, 50)"
        ),
        i,
    )
    await conn.execute(text("update agents set temperature = 0.2, max_turns = 5 where id = :a"), i)
    r = await resolve_agent_config(conn, uid(i["p"]), uid(i["a"]))
    assert (r.temperature, r.max_turns, r.max_tool_calls, r.model_id) == (D("0.20"), 5, 50, "m1")
    assert r.context_tokens == 128000 and len(r.sha256()) == 64


async def test_agent_over_project_limit_rejected(conn):
    i = await seed(conn)
    await conn.execute(
        text(
            "update system_limits set max_output_tokens=4000, max_run_tokens=100000, max_run_cost=50,"
            " max_turns=40, max_tool_calls=100, max_temperature=1.5"
        )
    )
    await conn.execute(
        text(
            "insert into project_settings (project_id, default_llm_configuration_id, default_model_id,"
            " temperature, max_output_tokens, max_run_tokens, max_run_cost, max_turns, max_tool_calls)"
            " values (:p, :cfg, 'm1', 0.7, 2000, 50000, 20, 20, 50)"
        ),
        i,
    )
    await conn.execute(text("update agents set max_tokens = 60000 where id = :a"), i)
    with pytest.raises(ConfigResolutionError) as e:
        await resolve_agent_config(conn, uid(i["p"]), uid(i["a"]))
    assert ("max_run_tokens", "config.exceeds_project") in {(x.field, x.code) for x in e.value.issues}


async def test_agent_of_another_project_is_not_found(conn):
    i = await seed(conn)
    other = str(uuid.uuid4())
    await conn.execute(text("insert into projects (id, name) values (:o, :n)"), {"o": other, "n": "o" + other})
    with pytest.raises(NotFoundError):
        await resolve_agent_config(conn, uid(other), uid(i["a"]))


async def test_system_limits_untouched_by_tests(conn):
    assert (await conn.execute(text("select max_run_tokens from system_limits"))).scalar_one() is None
