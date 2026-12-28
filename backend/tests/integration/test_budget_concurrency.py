"""Budgets cannot be exceeded under concurrency (acceptance criterion 9). Real PostgreSQL, real parallel connections."""

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import text

from nexus.application import budget_service as bs
from nexus.domain.budgets import RUN_SCOPE, BudgetExceededError, Limits, Request, UsageUnknownError, agent_scope
from tests.integration.db_helpers import make_engine, temp_run

LIM = Limits(max_tokens=100, max_cost=Decimal("1.00"), max_turns=1000, max_tool_calls=1000)


@pytest.fixture
async def env():
    eng = make_engine()
    async with temp_run(eng) as run_id:
        yield eng, run_id
    await eng.dispose()


async def attempt(eng, fn):
    async with eng.begin() as c:  # own connection + transaction per task => real concurrency
        try:
            return await fn(c)
        except (BudgetExceededError, UsageUnknownError) as e:
            return e


async def usage(eng, run_id, scope=RUN_SCOPE):
    async with eng.connect() as c:
        return (
            (await c.execute(text("select * from budget_usage where run_id=:r and scope_key=:s"), {"r": run_id, "s": scope}))
            .mappings()
            .one()
        )


async def test_50_concurrent_reservations_never_exceed_limit(env):
    eng, run = env
    results = await asyncio.gather(
        *[attempt(eng, lambda c: bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=10))) for _ in range(50)]
    )
    ok = [r for r in results if not isinstance(r, Exception)]
    assert len(ok) == 10  # exactly 100 / 10
    assert all(isinstance(r, BudgetExceededError) and r.dimension == "tokens" for r in results if isinstance(r, Exception))
    u = await usage(eng, run)
    assert u["reserved_tokens"] == 100 and u["tokens"] == 0


async def test_settle_with_smaller_actual_frees_headroom(env):
    eng, run = env
    async with eng.begin() as c:
        r = await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=100, turns=1))
    with pytest.raises(BudgetExceededError):
        async with eng.begin() as c:
            await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=1))
    async with eng.begin() as c:
        await bs.settle(c, r, actual_tokens=40, actual_cost=Decimal("0.10"))
    async with eng.begin() as c:
        await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=60))  # exactly the freed headroom
    u = await usage(eng, run)
    assert (u["tokens"], u["reserved_tokens"], u["cost"]) == (40, 60, Decimal("0.10"))


async def test_parallel_agents_run_and_agent_scopes_both_enforced_all_or_nothing(env):
    eng, run = env
    a1, a2 = agent_scope("a1"), agent_scope("a2")
    agent_lim = Limits(max_tokens=60, max_cost=Decimal("1.00"), max_turns=1000, max_tool_calls=1000)

    async def go(agent):
        return await attempt(eng, lambda c: bs.reserve_all(c, run, [(RUN_SCOPE, LIM), (agent, agent_lim)], Request(tokens=10)))

    results = await asyncio.gather(*[go(a1 if i % 2 == 0 else a2) for i in range(40)])
    assert len([r for r in results if not isinstance(r, Exception)]) == 10  # run cap 100 / 10
    run_u, u1, u2 = await usage(eng, run), await usage(eng, run, a1), await usage(eng, run, a2)
    assert run_u["reserved_tokens"] == 100
    assert run_u["reserved_tokens"] == u1["reserved_tokens"] + u2["reserved_tokens"]  # no half-applied reservations
    assert u1["reserved_tokens"] <= 60 and u2["reserved_tokens"] <= 60


async def test_cost_and_tool_call_dimensions(env):
    eng, run = env
    lim = Limits(max_tokens=10**9, max_cost=Decimal("0.30"), max_turns=10**6, max_tool_calls=3)
    res = await asyncio.gather(
        *[attempt(eng, lambda c: bs.reserve(c, run, RUN_SCOPE, lim, Request(cost=Decimal("0.10")))) for _ in range(10)]
    )
    assert len([r for r in res if not isinstance(r, Exception)]) == 3
    assert {r.dimension for r in res if isinstance(r, Exception)} == {"cost"}
    async with eng.begin() as c:
        await bs.reserve(c, run, agent_scope("t"), lim, Request(tool_calls=3))
    with pytest.raises(BudgetExceededError) as e:
        async with eng.begin() as c:
            await bs.reserve(c, run, agent_scope("t"), lim, Request(tool_calls=1))
    assert e.value.dimension == "tool_calls"


async def test_release_returns_the_reservation(env):
    eng, run = env
    async with eng.begin() as c:
        r = await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=100))
    async with eng.begin() as c:
        await bs.release(c, r)
    async with eng.begin() as c:
        await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=100))


async def test_missing_provider_usage_is_flagged_not_fabricated_and_fails_closed(env):
    eng, run = env
    async with eng.begin() as c:
        r = await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=50, turns=1))
    async with eng.begin() as c:
        await bs.settle(c, r, actual_tokens=None, actual_cost=None)
    u = await usage(eng, run)
    assert u["tokens"] == 0 and u["reserved_tokens"] == 0 and u["usage_incomplete"] is True  # nothing invented
    with pytest.raises(UsageUnknownError):
        async with eng.begin() as c:
            await bs.reserve(c, run, RUN_SCOPE, LIM, Request(tokens=1))


async def test_negative_control_naive_read_modify_write_overspends(env):
    """Proves the harness can detect overspend: a check-then-update reservation, with all readers forced to read before
    any writer, exceeds the limit. The atomic UPDATE above does not."""
    eng, run = env
    async with eng.begin() as c:
        await c.execute(text("insert into budget_usage (run_id, scope_key) values (:r, 'run')"), {"r": run})
    barrier = asyncio.Barrier(20)

    async def naive():
        async with eng.begin() as c:
            used = (await c.execute(text("select reserved_tokens from budget_usage where run_id=:r"), {"r": run})).scalar_one()
            await barrier.wait()  # everyone has read the same stale value
            if used + 10 <= 100:
                await c.execute(text("update budget_usage set reserved_tokens = :v where run_id=:r"), {"v": used + 10, "r": run})
                return True
            return False

    wins = await asyncio.gather(*[naive() for _ in range(20)])
    assert sum(wins) == 20  # all 20 passed the check: 200 intended > 100 limit
