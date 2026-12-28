import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import stub_capacity
from tests.api.test_tools_api import H, P, mk_tool


def agents(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/agents"


def body(**kw):
    return {"name": f"agent-{uuid.uuid4().hex[:8]}", "instructions": "be brief", **kw}


async def mk(client, issuer, world, who="quinn", **kw):
    r = await client.post(agents(world), json=body(**kw), headers=H(issuer, world, who))
    assert r.status_code == 201, r.text
    return r


@pytest.fixture
async def llm(engine, world, monkeypatch):
    i = {k: str(uuid.uuid4()) for k in ("sr", "cfg")}
    async with engine.begin() as c:
        await c.execute(
            text("insert into secret_refs (id, name, vault_secret_name) values (:sr, :n, 'v')"), {**i, "n": "s" + i["sr"]}
        )
        await c.execute(
            text(
                "insert into llm_configurations (id, name, provider, secret_ref_id) values (:cfg, :n, 'openai_compatible', :sr)"
            ),
            {**i, "n": "tst-llm-" + i["cfg"]},
        )
    stub_capacity(monkeypatch, i["cfg"], offered={"m1"})
    yield i["cfg"]
    async with engine.begin() as c:
        await c.execute(
            text("update agents set llm_configuration_id = null, model_id = null where llm_configuration_id = :cfg"), i
        )
        await c.execute(text("delete from agents where project_id in (select id from projects where name like 'proj-%')"))
        await c.execute(text("delete from llm_configurations where id = :cfg"), i)
        await c.execute(text("delete from secret_refs where id = :sr"), i)


@pytest.fixture
async def ceilings(engine):
    async with engine.begin() as c:
        await c.execute(
            text(
                "update system_limits set max_temperature=1.5, max_output_tokens=3000, max_run_tokens=100000, "
                "max_run_cost=10, max_turns=20, max_tool_calls=30 where id = 1"
            )
        )
    yield
    async with engine.begin() as c:
        await c.execute(
            text(
                "update system_limits set max_temperature=null, max_output_tokens=null, max_run_tokens=null, "
                "max_run_cost=null, max_turns=null, max_tool_calls=null where id = 1"
            )
        )


async def test_crud_etag_and_camel_case(client, issuer, world):
    r = await mk(client, issuer, world, description="d", generationOptions={"top_p": 0.9})
    j, aid = r.json(), r.json()["id"]
    assert r.headers["ETag"] == '"1"' and j["generationOptions"] == {"top_p": 0.9} and "projectId" not in j
    h = H(issuer, world, "quinn")
    one = await client.get(f"{agents(world)}/{aid}", headers=h)
    assert one.status_code == 200 and one.json()["instructions"] == "be brief"
    assert (
        await client.patch(f"{agents(world)}/{aid}", json={"description": "x"}, headers=h)
    ).status_code == 412  # If-Match required
    p = await client.patch(f"{agents(world)}/{aid}", json={"description": "x"}, headers={**h, "If-Match": '"1"'})
    assert p.status_code == 200 and p.json()["description"] == "x" and p.headers["ETag"] == '"2"'
    stale = await client.patch(f"{agents(world)}/{aid}", json={"description": "y"}, headers={**h, "If-Match": '"1"'})
    assert stale.status_code == 412
    lst = await client.get(agents(world), headers=h)
    assert [a["id"] for a in lst.json()["items"]] == [aid]
    assert (await client.delete(f"{agents(world)}/{aid}", headers=h)).status_code == 204
    assert (await client.get(f"{agents(world)}/{aid}", headers=h)).status_code == 404


async def test_permissions_and_project_isolation(client, issuer, world):
    aid = (await mk(client, issuer, world)).json()["id"]
    assert (await client.get(f"{agents(world)}/{aid}", headers=H(issuer, world, "alice"))).status_code == 200  # viewer reads
    assert (
        await client.post(agents(world), json=body(), headers=H(issuer, world, "alice"))
    ).status_code == 403  # but cannot create
    h = {**H(issuer, world, "alice"), "If-Match": '"1"'}
    assert (await client.patch(f"{agents(world)}/{aid}", json={"description": "x"}, headers=h)).status_code == 403
    assert (await client.delete(f"{agents(world)}/{aid}", headers=H(issuer, world, "alice"))).status_code == 403
    # a member of project B only: project A looks like it does not exist; B's URL space never reveals A's agent
    assert (await client.get(f"{agents(world)}/{aid}", headers=H(issuer, world, "bob"))).status_code == 404
    assert (await client.get(f"{agents(world, 'B')}/{aid}", headers=H(issuer, world, "bob"))).status_code == 404
    assert (await client.get(agents(world), headers=H(issuer, world, "dave"))).status_code in (401, 403)


async def test_duplicate_names_conflict_case_insensitively_and_unknown_fields_are_rejected(client, issuer, world):
    await mk(client, issuer, world, name="Helper")
    h = H(issuer, world, "quinn")
    assert (await client.post(agents(world), json=body(name="helper"), headers=h)).status_code == 409
    assert (await client.post(agents(world), json=body(projectId=P(world, "B")), headers=h)).status_code == 422
    assert (await client.post(agents(world), json=body(rowVersion=9), headers=h)).status_code == 422


@pytest.mark.parametrize(
    "extra",
    [
        {"generationOptions": {"api_key": "sk-x"}},  # not allow-listed
        {"generationOptions": {"top_p": "high"}},  # wrong type
        {"generationOptions": {"seed": True}},  # bool is not an int
        {"generationOptions": {"stop": ["a"] * 5}},
        {"instructions": "x" * 50_001},
        {"status": "weird"},
        {"maxTurns": 0},
        {"maxCost": "-1"},
        {"temperature": "-0.1"},
        {"llmConfigurationId": str(uuid.uuid4())},  # config without model
        {"modelId": "m1"},  # model without config
    ],
)
async def test_invalid_definitions_are_rejected(client, issuer, world, extra):
    r = await client.post(agents(world), json=body(**extra), headers=H(issuer, world, "quinn"))
    assert r.status_code == 422, r.text
    assert "api_key" not in r.text.replace("generationOptions.api_key", "") or "sk-x" not in r.text


async def test_model_must_be_offered_by_the_provider(client, issuer, world, llm):
    h = H(issuer, world, "quinn")
    ok = await client.post(agents(world), json=body(llmConfigurationId=llm, modelId="m1"), headers=h)
    assert ok.status_code == 201
    r = await client.post(agents(world), json=body(llmConfigurationId=llm, modelId="nope"), headers=h)
    assert r.status_code == 422 and "not offered" in r.text


async def test_overrides_may_narrow_but_never_exceed_ceilings_project_or_capacity(client, issuer, world, llm, ceilings, engine):
    h = H(issuer, world, "quinn")
    post = lambda **kw: client.post(agents(world), json=body(**kw), headers=h)  # noqa: E731
    assert (await post(temperature="1.4", maxTurns=20, maxToolCalls=30, maxOutputTokens=3000)).status_code == 201
    for bad in (
        {"temperature": "1.6"},
        {"maxTurns": 21},
        {"maxToolCalls": 31},
        {"maxOutputTokens": 3001},
        {"maxTokens": 100001},
        {"maxCost": "10.01"},
    ):
        assert (await post(**bad)).status_code == 422, bad
    with_model = {"llmConfigurationId": llm, "modelId": "m1"}
    assert (await post(**with_model, contextTokens=128_001)).status_code == 422  # above the model's capacity
    assert (await post(**with_model, contextTokens=64_000, maxOutputTokens=2000)).status_code == 201
    async with engine.begin() as c:  # project layer is a ceiling for the agent too
        await c.execute(text("insert into project_settings (project_id, max_turns) values (:p, 5)"), {"p": P(world)})
    try:
        assert (await post(maxTurns=6)).status_code == 422 and (await post(maxTurns=5)).status_code == 201
    finally:
        async with engine.begin() as c:
            await c.execute(text("delete from project_settings where project_id = :p"), {"p": P(world)})


async def test_update_revalidates_the_merged_definition(client, issuer, world, ceilings):
    aid = (await mk(client, issuer, world, maxTurns=5)).json()["id"]
    h = {**H(issuer, world, "quinn"), "If-Match": '"1"'}
    assert (await client.patch(f"{agents(world)}/{aid}", json={"maxTurns": 99}, headers=h)).status_code == 422
    assert (await client.patch(f"{agents(world)}/{aid}", json={"name": ""}, headers=h)).status_code == 422
    assert (await client.patch(f"{agents(world)}/{aid}", json={"id": str(uuid.uuid4())}, headers=h)).status_code == 422


async def test_tool_mapping_lifecycle_and_isolation(client, issuer, world, engine):
    h = H(issuer, world, "quinn")
    aid = (await mk(client, issuer, world)).json()["id"]
    tid = (await mk_tool(client, issuer, world)).json()["id"]
    url = f"{agents(world)}/{aid}/tools/{tid}"
    assert (await client.put(url, headers=h)).status_code == 204
    assert (await client.put(url, headers=h)).status_code == 204  # idempotent
    assert (await client.get(f"{agents(world)}/{aid}/tools", headers=h)).json() == {"toolIds": [tid]}
    assert (await client.put(url, headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.delete(f"/api/v1/projects/{P(world)}/tools/{tid}", headers=h)).status_code == 409  # in use
    assert (await client.delete(url, headers=h)).status_code == 204
    assert (await client.delete(url, headers=h)).status_code == 404
    # a tool of ANOTHER project can never be attached
    other = str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(
            text(
                "insert into tools (id, project_id, name, kind, target, parameters_schema, effect, timeout_seconds, max_retries) "
                "values (:i, :p, 'other', 'rest', 'https://tools.vendor.example/x', '{\"type\":\"object\"}', 'read', 5, 0)"
            ),
            {"i": other, "p": P(world, "B")},
        )
    assert (await client.put(f"{agents(world)}/{aid}/tools/{other}", headers=h)).status_code == 404
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from agent_tools where tool_id=:t"), {"t": other})).scalar_one() == 0
    assert (await client.put(f"{agents(world)}/{aid}/tools/{uuid.uuid4()}", headers=h)).status_code == 404


async def test_deleting_an_agent_removes_its_mappings_and_writes_audit(client, issuer, world, engine):
    h = H(issuer, world, "quinn")
    aid = (await mk(client, issuer, world)).json()["id"]
    tid = (await mk_tool(client, issuer, world)).json()["id"]
    await client.put(f"{agents(world)}/{aid}/tools/{tid}", headers=h)
    await client.delete(f"{agents(world)}/{aid}", headers=h)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from agent_tools where agent_id=:a"), {"a": aid})).scalar_one() == 0
        acts = {r[0] for r in (await c.execute(text("select action from audit_logs where target_id=:a"), {"a": aid})).all()}
    assert {"agent.create", "agent.tool_add", "agent.delete"} <= acts
    assert (await client.delete(f"/api/v1/projects/{P(world)}/tools/{tid}", headers=h)).status_code == 204  # free again


async def test_concurrent_patches_with_the_same_etag_allow_exactly_one(client, issuer, world, engine):
    import asyncio

    aid = (await mk(client, issuer, world)).json()["id"]
    h = {**H(issuer, world, "quinn"), "If-Match": '"1"'}
    res = await asyncio.gather(
        *[client.patch(f"{agents(world)}/{aid}", json={"description": f"w{i}"}, headers=h) for i in range(8)]
    )
    assert sorted(r.status_code for r in res) == [200] + [412] * 7
    async with engine.connect() as c:
        assert (await c.execute(text("select row_version from agents where id=:a"), {"a": aid})).scalar_one() == 2


async def test_stale_update_that_passes_the_precheck_is_still_rejected_by_the_conditional_write(
    client, issuer, world, engine, monkeypatch
):
    """Forces the race: both writers read version 1 before either writes. Only the conditional UPDATE can stop the second."""
    import asyncio

    from nexus.application import agent_service

    aid = (await mk(client, issuer, world)).json()["id"]
    barrier = asyncio.Barrier(2)
    real, seen = agent_service.get_agent, set()

    async def synced(conn, project_id, agent_id):
        row = await real(conn, project_id, agent_id)
        task = asyncio.current_task()
        if task not in seen:  # only the precheck read of each writer waits; later reads pass
            seen.add(task)
            await asyncio.wait_for(barrier.wait(), 5)
        return row

    monkeypatch.setattr(agent_service, "get_agent", synced)
    h = {**H(issuer, world, "quinn"), "If-Match": '"1"'}
    res = await asyncio.gather(
        *[client.patch(f"{agents(world)}/{aid}", json={"description": f"w{i}"}, headers=h) for i in range(2)]
    )
    assert sorted(r.status_code for r in res) == [200, 412]
