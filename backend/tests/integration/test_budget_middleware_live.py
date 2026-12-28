"""BudgetChatMiddleware on a real MAF agent (fake provider) with the real database."""

from decimal import Decimal

import pytest
from agent_framework import Agent, tool
from sqlalchemy import text

from nexus.domain.budgets import RUN_SCOPE, Limits, agent_scope
from nexus.maf.middleware import BudgetChatMiddleware, RunFailureState
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.integration.db_helpers import make_engine, temp_run

AGENT = "00000000-0000-0000-0000-0000000000aa"


@pytest.fixture
async def env():
    eng = make_engine(5)
    async with temp_run(eng) as run_id:
        yield eng, run_id
    await eng.dispose()


def build(eng, run_id, client, *, tokens, state):
    lim = Limits(max_tokens=tokens, max_cost=Decimal("10"), max_turns=100, max_tool_calls=100)

    @tool(name="t", description="t")
    def t() -> str:
        return "ok"

    mw = BudgetChatMiddleware(
        eng,
        run_id,
        AGENT,
        run_limits=lim,
        agent_limits=lim,
        max_output_tokens=50,
        state=state,
        estimate_input=lambda m: 20,
    )
    return Agent(client=client, instructions="x", tools=[t], middleware=[mw])


async def rows(eng, run_id):
    async with eng.connect() as c:
        return {
            r["scope_key"]: r
            for r in (await c.execute(text("select * from budget_usage where run_id=:r"), {"r": run_id})).mappings()
        }


async def test_actual_usage_is_settled_for_run_and_agent_scopes(env):
    eng, run = env
    st = RunFailureState()
    c = FakeChatClient([Turn(text="hi", input_tokens=12, output_tokens=7)])
    await build(eng, run, c, tokens=1000, state=st).run("go")
    u = await rows(eng, run)
    for scope in (RUN_SCOPE, agent_scope(AGENT)):
        assert (u[scope]["tokens"], u[scope]["reserved_tokens"], u[scope]["turns"]) == (19, 0, 1)
        assert u[scope]["cost"] == 0  # model prices aren't kept
    assert st.code is None


async def test_exhausted_budget_stops_before_the_provider_is_called(env):
    eng, run = env
    st = RunFailureState()
    # each call reserves 20 (est) + 50 (max output) = 70. Call 1 fits (70 <= 80) and settles to 19 actual tokens;
    # call 2 needs 19 + 70 = 89 > 80, so it must never reach the provider.
    c = FakeChatClient([Turn(tool_calls=[("t", {})], input_tokens=12, output_tokens=7), Turn(text="never")])
    r = await build(eng, run, c, tokens=80, state=st).run("go")
    assert c.calls == 1 and st.code == "budget.exceeded" and "budget.exceeded" in r.text


async def test_provider_without_usage_flags_scope_and_blocks_next_call(env):
    eng, run = env
    st = RunFailureState()
    c = FakeChatClient([Turn(tool_calls=[("t", {})], output_tokens=None), Turn(text="never")])
    await build(eng, run, c, tokens=10_000, state=st).run("go")
    u = await rows(eng, run)
    assert u[RUN_SCOPE]["usage_incomplete"] and u[RUN_SCOPE]["tokens"] == 0  # nothing fabricated
    assert c.calls == 1 and st.code == "budget.usage_unknown"


async def test_provider_error_releases_the_reservation(env):
    eng, run = env
    st = RunFailureState()

    class Boom(FakeChatClient):
        def _inner_get_response(self, **kw):
            raise ConnectionError("provider down")

    with pytest.raises(ConnectionError):
        await build(eng, run, Boom([Turn(text="x")]), tokens=1000, state=st).run("go")
    u = await rows(eng, run)
    assert u[RUN_SCOPE]["reserved_tokens"] == 0 and u[RUN_SCOPE]["tokens"] == 0


async def test_a_run_already_stopped_makes_no_further_provider_calls(env):
    """Cancellation/denial elsewhere sets the failure state; the very next model call must not start (and reserves nothing)."""
    eng, run = env
    st = RunFailureState()
    st.fail("run.cancelled")
    c = FakeChatClient([Turn(text="never")])
    r = await build(eng, run, c, tokens=10_000, state=st).run("go")
    assert c.calls == 0 and "run.cancelled" in r.text and st.code == "run.cancelled"
    assert await rows(eng, run) == {}  # no reservation was ever made
