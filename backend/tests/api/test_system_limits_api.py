"""The system safety ceilings through the real API + Postgres: every value comes from the administrator who saves it."""

import pytest
from sqlalchemy import text

from nexus.domain.system_limits import LIMIT_FIELDS
from tests.api.test_runs_api import active_workflow, cfg, codes, submit  # noqa: F401
from tests.api.test_tools_api import H

URL = "/api/v1/system-limits"
CAMEL = {
    "max_output_tokens": "maxOutputTokens",
    "max_run_tokens": "maxRunTokens",
    "max_run_cost": "maxRunCost",
    "max_turns": "maxTurns",
    "max_tool_calls": "maxToolCalls",
    "max_concurrent_runs": "maxConcurrentRuns",
    "max_temperature": "maxTemperature",
    "max_orchestration_rounds": "maxOrchestrationRounds",
    "max_loop_iterations": "maxLoopIterations",
}
# values written by the tests themselves: the product ships none
BODY = {
    "maxOutputTokens": 3000,
    "maxRunTokens": 90000,
    "maxRunCost": 7.5,
    "maxTurns": 12,
    "maxToolCalls": 14,
    "maxConcurrentRuns": 2,
    "maxTemperature": 1.25,
}


@pytest.fixture(autouse=True)
async def _forget_who_saved(engine, world, cfg):
    """The row remembers WHICH user saved it; the test users are deleted at the end, so that reference goes first."""
    yield
    async with engine.begin() as c:
        await c.execute(text("update system_limits set updated_by = null where id = 1"))


async def save(client, issuer, world, body=None, who="sysadm"):
    return await client.put(URL, json=BODY if body is None else body, headers=H(issuer, world, who))


async def stored(engine):
    async with engine.connect() as c:
        row = (await c.execute(text(f"select {', '.join(LIMIT_FIELDS)} from system_limits where id = 1"))).mappings().one()  # noqa: S608
    return dict(row)


# -- who may read and who may change -------------------------------------------------------------------------------------
async def test_any_approved_user_can_read_the_limits(client, issuer, world, cfg, engine):
    for who in ("alice", "builder", "sysadm"):
        r = await client.get(URL, headers=H(issuer, world, who))
        assert r.status_code == 200, (who, r.text)
        assert set(r.json()) == {*CAMEL.values(), "updatedAt"}
    seen = (await client.get(URL, headers=H(issuer, world, "alice"))).json()
    assert (seen["maxOutputTokens"], seen["maxRunCost"], seen["maxTemperature"]) == (2000, 10, 1.5)  # what the fixture stored


async def test_reading_needs_a_sign_in_and_an_approved_account(client, issuer, world, cfg):
    assert (await client.get(URL)).status_code == 401
    assert (await client.get(URL, headers=H(issuer, world, "dave"))).status_code == 403  # waiting for approval


async def test_only_a_system_administrator_can_change_them(client, issuer, world, cfg, engine):
    before = await stored(engine)
    assert (await client.put(URL, json=BODY)).status_code == 401
    for who in ("alice", "builder", "useradm", "roleman", "quinn"):  # viewer, project roles, user admin, custom system role
        assert (await save(client, issuer, world, who=who)).status_code == 403, who
    assert await stored(engine) == before
    assert (await save(client, issuer, world, who="sysadm")).status_code == 200


# -- saving ----------------------------------------------------------------------------------------------------------------
async def test_saved_values_are_stored_exactly_and_read_back(client, issuer, world, cfg, engine):
    r = await save(client, issuer, world)
    assert r.status_code == 200, r.text
    assert {k: r.json()[k] for k in BODY} == BODY and r.json()["warnings"] == []
    row = await stored(engine)
    assert {CAMEL[k]: (float(v) if k in ("max_run_cost", "max_temperature") else v) for k, v in row.items()} == {
        **BODY,
        "maxOrchestrationRounds": None,
        "maxLoopIterations": None,
    }
    assert (await client.get(URL, headers=H(issuer, world, "alice"))).json()["maxRunCost"] == 7.5
    async with engine.connect() as c:
        by, at = (await c.execute(text("select updated_by, updated_at from system_limits where id = 1"))).one()
    assert str(by) == world.ids["users"]["sysadm"] and at is not None


async def test_a_change_is_audited_with_before_and_after(client, issuer, world, cfg, engine):
    assert (await save(client, issuer, world)).status_code == 200
    async with engine.connect() as c:
        actor, details = (
            await c.execute(
                text(
                    "select actor_user_id, details from audit_logs where action = 'system_limits.update' order by occurred_at desc limit 1"
                )
            )
        ).one()
    assert str(actor) == world.ids["users"]["sysadm"]
    assert details["before"]["max_output_tokens"] == 2000 and details["after"]["max_output_tokens"] == 3000
    assert details["after"]["max_run_cost"] == "7.5"


@pytest.mark.parametrize(
    "change",
    [
        {"maxOutputTokens": 0},
        {"maxOutputTokens": -5},
        {"maxOutputTokens": 1.5},
        {"maxOutputTokens": "many"},
        {"maxTurns": 2**31},
        {"maxRunCost": 0},
        {"maxRunCost": -1},
        {"maxRunCost": 0.123456789},  # more decimals than the column keeps: refused, never rounded
        {"maxTemperature": -0.1},
        {"maxTemperature": 100},
        {"maxRunTokens": 1000, "maxOutputTokens": 3000},  # a run must fit one full response
    ],
)
async def test_a_bad_value_is_refused_and_nothing_is_saved(client, issuer, world, cfg, engine, change):
    before = await stored(engine)
    r = await save(client, issuer, world, {**BODY, **change})
    assert r.status_code == 422, (change, r.text)
    assert await stored(engine) == before


async def test_every_limit_must_be_sent_and_nothing_else(client, issuer, world, cfg, engine):
    before = await stored(engine)
    without_one = {k: v for k, v in BODY.items() if k != "maxTurns"}  # leaving one out must not silently unset it
    assert (await save(client, issuer, world, without_one)).status_code == 422
    assert (await save(client, issuer, world, {**BODY, "maxEverything": 1})).status_code == 422
    assert await stored(engine) == before


async def test_zero_is_a_valid_temperature_ceiling(client, issuer, world, cfg, engine):
    assert (await save(client, issuer, world, {**BODY, "maxTemperature": 0})).status_code == 200


# -- what the limits do to runs ----------------------------------------------------------------------------------------------
async def test_a_limit_set_to_null_is_not_configured_and_runs_fail_closed(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    assert (await save(client, issuer, world, {**BODY, "maxTurns": None})).status_code == 200
    refused = await submit(client, issuer, world, wid)
    assert refused.status_code == 422 and "config.ceiling_missing" in codes(refused)
    assert (await save(client, issuer, world)).status_code == 200
    assert (await submit(client, issuer, world, wid)).status_code == 202


async def test_lowering_a_limit_warns_about_agents_above_it_and_their_next_run_is_refused(client, issuer, world, cfg, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)  # its agent asks for 1000 output tokens
    saved = await save(client, issuer, world, {**BODY, "maxOutputTokens": 500, "maxRunTokens": 90000})
    assert saved.status_code == 200
    warned = {w["limit"]: w for w in saved.json()["warnings"]}
    assert warned["maxOutputTokens"]["kind"] == "agents" and warned["maxOutputTokens"]["count"] >= 1
    refused = await submit(client, issuer, world, wid)
    assert refused.status_code == 422 and "config.exceeds_system_ceiling" in codes(refused)


async def test_raising_a_limit_lets_an_agent_use_it_without_any_code_change(client, issuer, world, cfg, engine):
    import uuid

    from tests.api.test_runs_api import AG

    h = H(issuer, world, "quinn")
    agent = {
        "name": f"big-{uuid.uuid4().hex[:6]}",
        "instructions": "x",
        "llmConfigurationId": cfg,
        "modelId": "m1",
        "temperature": "0.5",
        "maxOutputTokens": 2500,  # above the fixture's ceiling of 2000
        "maxTokens": 50000,
        "maxCost": "5",
        "maxTurns": 10,
        "maxToolCalls": 10,
    }
    too_big = await client.post(AG(world), json=agent, headers=h)
    assert too_big.status_code == 422 and "max_output_tokens" in too_big.text
    assert (await save(client, issuer, world, {**BODY, "maxOutputTokens": 4000})).status_code == 200
    assert (await client.post(AG(world), json=agent, headers=h)).status_code == 201
