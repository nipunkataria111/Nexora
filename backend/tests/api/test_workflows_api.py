import asyncio
import uuid

import pytest
from sqlalchemy import text

from nexus.domain.workflows import AgentRef, ToolRef, validate_definition
from tests.api.conftest import phase_of
from tests.api.test_agents_api import agents, mk
from tests.api.test_tools_api import H, P, mk_tool


def wf_url(world, k="A"):
    return f"/api/v1/projects/{P(world, k)}/workflows"


def codes(r):
    return {e["code"] for e in r.json()["errors"]}


def linear(world, agent_id, tool_id=None, **kw):
    """start(agent) -> [tool] -> end(terminal); the agent writes `draft`, the tool reads it."""
    steps = [{"key": "write", "type": "agent", "agentId": agent_id, "reads": ["topic"], "writes": ["draft"]}]
    edges = [{"from": "write", "to": "end"}]
    if tool_id:
        steps.append({"key": "lookup", "type": "tool", "toolId": tool_id, "reads": ["draft"], "writes": ["facts"]})
        edges = [{"from": "write", "to": "lookup"}, {"from": "lookup", "to": "end"}]
    steps.append({"key": "end", "type": "terminal"})
    return {
        "name": f"wf-{uuid.uuid4().hex[:8]}",
        "phaseId": phase_of(world),
        "entryStepKey": "write",
        "inputDefinitions": {"topic": {"type": "string", "required": True}},
        "steps": steps,
        "edges": edges,
        **kw,
    }


async def mk_wf(client, issuer, world, who="quinn", **kw):
    a = (await mk(client, issuer, world)).json()["id"]
    t = (await mk_tool(client, issuer, world)).json()["id"]
    body = linear(world, a, t, **kw)
    r = await client.post(wf_url(world), json=body, headers=H(issuer, world, who))
    assert r.status_code == 201, r.text
    return r, a, t, body


# -- pure validator ------------------------------------------------------------------------------------------------------
AG, TL = "a1", "t1"
REFS = (
    {AG: AgentRef(True), "a2": AgentRef(True), "off": AgentRef(False)},
    {TL: ToolRef(True, True), "dis": ToolRef(False, True)},
)


def v(d):
    return {i.code for i in validate_definition(d, agents=REFS[0], tools=REFS[1])}


def base():
    return {
        "entryStepKey": "a",
        "inputDefinitions": {"x": {"type": "string"}},
        "steps": [
            {"key": "a", "type": "agent", "agentId": AG, "reads": ["x"], "writes": ["y"]},
            {"key": "z", "type": "terminal"},
        ],
        "edges": [{"from": "a", "to": "z"}],
    }


def test_valid_definition_has_no_issues():
    assert v(base()) == set()


@pytest.mark.parametrize(
    "mutate,code",
    [
        (lambda d: d["steps"][0].update(type="loop"), "workflow.step_type_unsupported"),
        (lambda d: d["steps"][0].update(type="banana"), "workflow.step_type_invalid"),
        (lambda d: d["steps"][0].update(objective="x"), "workflow.field_unsupported"),
        (lambda d: d["steps"][0].update(toolArguments={}), "workflow.field_unsupported"),
        (lambda d: d["steps"][0].update(retry={}), "workflow.field_unsupported"),
        (lambda d: d.update(handoffPolicy={}), "workflow.field_unsupported"),
        (lambda d: d["steps"][0].update(agentId="nope"), "workflow.agent_not_found"),
        (lambda d: d["steps"][0].update(agentId="off"), "workflow.agent_inactive"),
        (lambda d: d["steps"][0].pop("agentId"), "workflow.step_agent_required"),
        (lambda d: d["steps"][0].update(toolId=TL), "workflow.step_tool_not_allowed"),
        (lambda d: d["steps"][1].update(agentId=AG), "workflow.step_ref_not_allowed"),
        (lambda d: d["steps"].append({"key": "a", "type": "terminal"}), "workflow.step_key_duplicate"),
        (lambda d: d["steps"][0].update(key="Bad Key"), "workflow.step_key_invalid"),
        (lambda d: d.update(entryStepKey="ghost"), "workflow.entry_invalid"),
        (lambda d: d["edges"].append({"from": "a", "to": "ghost"}), "workflow.edge_invalid"),
        (lambda d: d["edges"].append({"from": "a", "to": "a"}), "workflow.edge_self_loop"),
        (lambda d: d["edges"].append({"from": "z", "to": "a"}), "workflow.terminal_has_edges"),
        (lambda d: d["edges"].clear(), "workflow.step_edges"),
        (lambda d: d["steps"].pop(1), "workflow.no_terminal"),
        (lambda d: d["steps"].clear(), "workflow.no_steps"),
        (lambda d: d["steps"][0].update(reads=["nobody_writes_this"]), "workflow.read_unproduced"),
        (lambda d: d["steps"][0].update(reads=["a b"]), "workflow.state_key_invalid"),
        (lambda d: d["steps"][0].update(writes=["k", "k"]), "workflow.state_key_invalid"),
        (lambda d: d["steps"][0].update(parallelAgentIds=[AG]), "workflow.parallel_invalid"),
        (lambda d: d["steps"][0].update(parallelAgentIds=[AG, "ghost"]), "workflow.agent_not_found"),
        (lambda d: d["steps"][1].update(parallelAgentIds=[AG, "a2"]), "workflow.parallel_not_allowed"),
        (lambda d: d.update(budget={"maxTokens": 0}), "workflow.budget_invalid"),
        (lambda d: d.update(budget={"maxBananas": 1}), "workflow.budget_invalid"),
        (lambda d: d.update(inputDefinitions={"x": {"type": "blob"}}), "workflow.inputs_invalid"),
        (lambda d: d["edges"][0].update(when="x"), "workflow.edge_label_not_allowed"),
    ],
)
def test_validator_rejects(mutate, code):
    d = base()
    mutate(d)
    assert code in v(d), (code, v(d))


def test_tool_steps_need_an_enabled_executable_tool():
    d = {
        "entryStepKey": "t",
        "steps": [{"key": "t", "type": "tool", "toolId": "dis"}, {"key": "z", "type": "terminal"}],
        "edges": [{"from": "t", "to": "z"}],
    }
    assert v(d) == {"workflow.tool_unavailable"}
    d["steps"][0]["toolId"] = "ghost"
    assert v(d) == {"workflow.tool_not_found"}


def test_cycles_and_unreachable_steps_are_detected():
    d = {
        "entryStepKey": "a",
        "steps": [
            {"key": "a", "type": "agent", "agentId": AG},
            {"key": "b", "type": "agent", "agentId": AG},
            {"key": "z", "type": "terminal"},
        ],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    }
    assert "workflow.cycle" in v(d)
    d = {
        "entryStepKey": "a",
        "steps": [
            {"key": "a", "type": "agent", "agentId": AG},
            {"key": "z", "type": "terminal"},
            {"key": "orphan", "type": "agent", "agentId": AG},
            {"key": "z2", "type": "terminal"},
        ],
        "edges": [{"from": "a", "to": "z"}, {"from": "orphan", "to": "z2"}],
    }
    assert "workflow.unreachable_step" in v(d)


def test_routers_need_labelled_distinct_edges():
    def router(edges):
        return {
            "entryStepKey": "r",
            "inputDefinitions": {"x": {"type": "string"}},
            "steps": [
                {"key": "r", "type": "router", "reads": ["x"]},
                {"key": "a", "type": "terminal"},
                {"key": "b", "type": "terminal"},
            ],
            "edges": edges,
        }

    assert v(router([{"from": "r", "to": "a", "when": "yes"}, {"from": "r", "to": "b", "default": True}])) == set()
    assert "workflow.router_edges" in v(router([{"from": "r", "to": "a", "when": "yes"}]))
    no_read = router([{"from": "r", "to": "a", "when": "yes"}, {"from": "r", "to": "b", "default": True}])
    no_read["steps"][0]["reads"] = []
    assert "workflow.router_reads" in v(no_read)
    assert "workflow.router_edge_unlabelled" in v(router([{"from": "r", "to": "a", "when": "yes"}, {"from": "r", "to": "b"}]))
    assert "workflow.edge_duplicate" in v(
        router([{"from": "r", "to": "a", "when": "yes"}, {"from": "r", "to": "b", "when": "yes"}])
    )
    assert "workflow.router_default_duplicate" in v(
        router([{"from": "r", "to": "a", "default": True}, {"from": "r", "to": "b", "default": True, "when": "x"}])
    )


def test_budget_may_not_exceed_system_ceilings():
    d = base()
    d["budget"] = {"maxTurns": 50}
    issues = validate_definition(d, agents=REFS[0], tools=REFS[1], ceilings={"maxTurns": 20})
    assert [i.code for i in issues] == ["workflow.budget_exceeds_ceiling"]


# -- API -----------------------------------------------------------------------------------------------------------------
async def test_create_roundtrip_etag_and_graph_persistence(client, issuer, world, engine):
    r, a, t, body = await mk_wf(client, issuer, world)
    j = r.json()
    assert r.headers["ETag"] and j["status"] == "draft" and j["publishedVersion"] is None and j["hasPublishedVersion"] is False
    assert [s["key"] for s in j["steps"]] == ["write", "lookup", "end"] and j["edges"] == body["edges"]
    got = (await client.get(f"{wf_url(world)}/{j['id']}", headers=H(issuer, world, "alice"))).json()  # viewer can read
    assert got["steps"] == j["steps"] and got["inputDefinitions"] == body["inputDefinitions"]
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from workflow_steps where workflow_id=:w"), {"w": j["id"]})
        ).scalar_one() == 3


async def test_invalid_definitions_report_every_issue_and_save_nothing(client, issuer, world, engine):
    a = (await mk(client, issuer, world)).json()["id"]
    body = linear(world, a)
    body["steps"][0]["objective"] = "x"
    body["steps"][0]["reads"] = ["ghost"]
    body["edges"].append({"from": "write", "to": "nowhere"})
    r = await client.post(wf_url(world), json=body, headers=H(issuer, world, "quinn"))
    assert r.status_code == 422 and {"workflow.field_unsupported", "workflow.edge_invalid"} <= codes(r)
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from workflows where name=:n"), {"n": body["name"]})).scalar_one() == 0


async def test_permissions_and_isolation(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid = r.json()["id"]
    assert (await client.post(wf_url(world), json=linear(world, a), headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.delete(f"{wf_url(world)}/{wid}", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.post(f"{wf_url(world)}/{wid}/publish", headers=H(issuer, world, "alice"))).status_code == 403
    assert (await client.get(f"{wf_url(world)}/{wid}", headers=H(issuer, world, "bob"))).status_code == 404


async def test_cross_project_references_are_rejected(client, issuer, world, engine):
    other_agent, other_tool = str(uuid.uuid4()), str(uuid.uuid4())
    async with engine.begin() as c:
        await c.execute(
            text("insert into agents (id, project_id, name) values (:a, :p, 'foreign')"), {"a": other_agent, "p": P(world, "B")}
        )
        await c.execute(
            text(
                "insert into tools (id, project_id, name, kind, target, parameters_schema, effect, timeout_seconds, max_retries) "
                "values (:t, :p, 'foreign', 'rest', 'https://tools.vendor.example/x', '{\"type\":\"object\"}', 'read', 5, 0)"
            ),
            {"t": other_tool, "p": P(world, "B")},
        )
    body = linear(world, other_agent, other_tool)
    r = await client.post(wf_url(world), json=body, headers=H(issuer, world, "quinn"))
    assert r.status_code == 422 and {"workflow.agent_not_found", "workflow.tool_not_found"} <= codes(r)


async def test_put_requires_if_match_and_is_optimistic(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    body["description"] = "v2"
    assert (await client.put(f"{wf_url(world)}/{wid}", json=body, headers=h)).status_code == 412
    ok = await client.put(f"{wf_url(world)}/{wid}", json=body, headers={**h, "If-Match": r.headers["ETag"]})
    assert ok.status_code == 200 and ok.json()["description"] == "v2" and ok.json()["draftRevision"] == 2
    assert (
        await client.put(f"{wf_url(world)}/{wid}", json=body, headers={**h, "If-Match": r.headers["ETag"]})
    ).status_code == 412


async def test_concurrent_puts_allow_exactly_one_winner(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], {**H(issuer, world, "quinn"), "If-Match": r.headers["ETag"]}
    res = await asyncio.gather(
        *[client.put(f"{wf_url(world)}/{wid}", json={**body, "description": f"w{i}"}, headers=h) for i in range(6)]
    )
    assert sorted(x.status_code for x in res) == [200] + [412] * 5


async def test_names_are_unique_per_project_case_insensitively(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    dup = {**body, "name": body["name"].upper()}
    assert (await client.post(wf_url(world), json=dup, headers=H(issuer, world, "quinn"))).status_code == 409


async def test_unknown_request_fields_and_unsupported_step_fields(client, issuer, world):
    a = (await mk(client, issuer, world)).json()["id"]
    h = H(issuer, world, "quinn")
    assert (await client.post(wf_url(world), json={**linear(world, a), "projectId": P(world, "B")}, headers=h)).status_code == 422
    assert (
        await client.post(wf_url(world), json={**linear(world, a), "workflowTypeId": str(uuid.uuid4())}, headers=h)
    ).status_code == 422  # no such type


# -- publish / lifecycle -------------------------------------------------------------------------------------------------
async def test_publish_creates_immutable_versions_and_blocks_no_op_republish(client, issuer, world, engine):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    p1 = await client.post(f"{wf_url(world)}/{wid}/publish", json={"notes": "first"}, headers=h)
    assert p1.status_code == 201 and p1.json()["version"] == 1 and len(p1.json()["definitionSha256"]) == 64
    assert (await client.post(f"{wf_url(world)}/{wid}/publish", headers=h)).status_code == 409  # nothing changed
    body["description"] = "x"
    body["steps"][0]["writes"] = ["draft", "extra"]
    await client.put(
        f"{wf_url(world)}/{wid}",
        json=body,
        headers={**h, "If-Match": (await client.get(f"{wf_url(world)}/{wid}", headers=h)).headers["ETag"]},
    )
    p2 = await client.post(f"{wf_url(world)}/{wid}/publish", headers=h)
    assert p2.json()["version"] == 2 and p2.json()["definitionSha256"] != p1.json()["definitionSha256"]
    v1 = (await client.get(f"{wf_url(world)}/{wid}/versions/1", headers=h)).json()
    assert v1["notes"] == "first" and v1["definition"]["steps"][0]["writes"] == ["draft"]  # later draft edits don't touch v1
    lst = (await client.get(f"{wf_url(world)}/{wid}/versions", headers=h)).json()
    assert [x["version"] for x in lst["items"]] == [2, 1]
    assert (await client.get(f"{wf_url(world)}/{wid}/versions/9", headers=h)).status_code == 404
    async with engine.begin() as c:
        with pytest.raises(Exception, match="immutable"):
            await c.execute(text("update workflow_versions set definition = '{}' where workflow_id = :w"), {"w": wid})


async def test_concurrent_publish_never_duplicates_a_version_number(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    res = await asyncio.gather(*[client.post(f"{wf_url(world)}/{wid}/publish", headers=h) for _ in range(5)])
    assert sorted(x.status_code for x in res) == [201] + [409] * 4


async def test_activate_pause_lifecycle(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    assert (await client.post(f"{wf_url(world)}/{wid}/activate", headers=h)).status_code == 409  # not published
    assert (await client.post(f"{wf_url(world)}/{wid}/pause", headers=h)).status_code == 409  # not active
    await client.post(f"{wf_url(world)}/{wid}/publish", headers=h)
    assert (await client.post(f"{wf_url(world)}/{wid}/activate", headers=h)).json() == {"status": "active"}
    assert (await client.post(f"{wf_url(world)}/{wid}/activate", headers=h)).status_code == 409
    assert (await client.post(f"{wf_url(world)}/{wid}/pause", headers=h)).json() == {"status": "paused"}
    assert (await client.post(f"{wf_url(world)}/{wid}/activate", headers=H(issuer, world, "alice"))).status_code == 403


async def test_activation_rechecks_live_references(client, issuer, world, engine):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    await client.post(f"{wf_url(world)}/{wid}/publish", headers=h)
    async with engine.begin() as c:
        await c.execute(text("update tools set enabled = false where id = :t"), {"t": t})
    act = await client.post(f"{wf_url(world)}/{wid}/activate", headers=h)
    assert act.status_code == 422 and "workflow.tool_unavailable" in codes(act)
    val = (await client.post(f"{wf_url(world)}/{wid}/validate", headers=h)).json()
    assert val["valid"] is False and val["issues"][0]["code"] == "workflow.tool_unavailable"


async def test_validate_reports_valid_for_a_good_draft(client, issuer, world):
    r, *_ = await mk_wf(client, issuer, world)
    v_ = await client.post(f"{wf_url(world)}/{r.json()['id']}/validate", headers=H(issuer, world, "alice"))
    assert v_.json() == {"valid": True, "issues": [], "warnings": []}


async def test_agents_and_tools_used_by_a_workflow_cannot_be_deleted(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    h = H(issuer, world, "quinn")
    assert (await client.delete(f"{agents(world)}/{a}", headers=h)).status_code == 409
    assert (await client.delete(f"/api/v1/projects/{P(world)}/tools/{t}", headers=h)).status_code == 409
    assert (await client.delete(f"{wf_url(world)}/{r.json()['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{agents(world)}/{a}", headers=h)).status_code == 204


async def test_delete_is_blocked_while_runs_are_active(client, issuer, world, engine):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    await client.post(f"{wf_url(world)}/{wid}/publish", headers=h)
    async with engine.begin() as c:
        row = (await c.execute(text("select id from workflow_versions where workflow_id=:w"), {"w": wid})).scalar_one()
        await c.execute(
            text(
                "insert into runs (project_id, workflow_id, workflow_version_id, initiated_by, principal_kind, instruction, "
                "budget, config_snapshot, config_snapshot_sha256, status) values (:p, :w, :v, :u, 'user', 'i', '{}', '{}', "
                "repeat('a',64), 'running')"
            ),
            {"p": P(world), "w": wid, "v": row, "u": world.ids["users"]["quinn"]},
        )
    assert (await client.delete(f"{wf_url(world)}/{wid}", headers=h)).status_code == 409
    async with engine.begin() as c:
        await c.execute(text("update runs set status='completed' where workflow_id=:w"), {"w": wid})
    assert (await client.delete(f"{wf_url(world)}/{wid}", headers=h)).status_code == 204
    async with engine.begin() as c:
        await c.execute(text("delete from runs where workflow_id=:w"), {"w": wid})


async def test_duplicate_copies_the_graph_under_a_new_name(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    h = H(issuer, world, "quinn")
    d = await client.post(
        f"{wf_url(world)}/{r.json()['id']}/duplicate", json={"name": "copy-of", "phaseId": phase_of(world)}, headers=h
    )
    assert d.status_code == 201 and d.json()["steps"] == r.json()["steps"] and d.json()["status"] == "draft"
    assert (
        await client.post(
            f"{wf_url(world)}/{r.json()['id']}/duplicate", json={"name": "COPY-OF", "phaseId": phase_of(world)}, headers=h
        )
    ).status_code == 409


async def test_list_filters_and_paging(client, issuer, world):
    h = H(issuer, world, "quinn")
    names = []
    for _ in range(3):
        r, *_ = await mk_wf(client, issuer, world)
        names.append(r.json()["name"])
    p1 = (await client.get(f"{wf_url(world)}?limit=2", headers=h)).json()
    assert len(p1["items"]) == 2 and p1["page"]["nextCursor"]
    p2 = (await client.get(f"{wf_url(world)}?limit=2&cursor={p1['page']['nextCursor']}", headers=h)).json()
    assert {i["name"] for i in p1["items"] + p2["items"]} == set(names)
    assert len((await client.get(f"{wf_url(world)}?search={names[0][:6]}%25", headers=h)).json()["items"]) == 0  # % is literal
    assert len((await client.get(f"{wf_url(world)}?status=active", headers=h)).json()["items"]) == 0


# -- gaps found by mutation checks ---------------------------------------------------------------------------------------
async def test_publish_revalidates_the_draft_against_live_references(client, issuer, world, engine):
    r, a, t, body = await mk_wf(client, issuer, world)
    async with engine.begin() as c:
        await c.execute(text("update agents set status = 'inactive' where id = :a"), {"a": a})
    p = await client.post(f"{wf_url(world)}/{r.json()['id']}/publish", headers=H(issuer, world, "quinn"))
    assert p.status_code == 422 and "workflow.agent_inactive" in codes(p)
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from workflow_versions where workflow_id=:w"), {"w": r.json()["id"]})
        ).scalar_one() == 0


async def test_a_workflow_id_from_another_project_is_not_found_even_under_your_own_project(client, issuer, world):
    r, *_ = await mk_wf(client, issuer, world)  # lives in project A
    wid = r.json()["id"]
    bob = H(issuer, world, "bob")  # member of project B only
    for path in ("", "/versions", "/versions/1"):
        assert (await client.get(f"{wf_url(world, 'B')}/{wid}{path}", headers=bob)).status_code == 404, path
    assert (await client.post(f"{wf_url(world, 'B')}/{wid}/validate", headers=bob)).status_code == 404
    assert (await client.delete(f"{wf_url(world, 'B')}/{wid}", headers=bob)).status_code in (403, 404)


async def test_viewers_cannot_replace_a_workflow(client, issuer, world):
    r, a, t, body = await mk_wf(client, issuer, world)
    h = {**H(issuer, world, "alice"), "If-Match": r.headers["ETag"]}
    assert (await client.put(f"{wf_url(world)}/{r.json()['id']}", json=body, headers=h)).status_code == 403


async def _interleaved(monkeypatch, fn_name):
    """Make two requests both read the workflow before either writes. A held row lock makes the second one wait, so the barrier
    is tolerant: whoever cannot reach it in time simply proceeds."""
    from nexus.application import workflow_service as ws

    barrier = asyncio.Barrier(2)
    real = getattr(ws, fn_name)

    async def synced(*a, **k):
        out = await real(*a, **k)
        try:
            await asyncio.wait_for(barrier.wait(), 0.7)
        except (TimeoutError, asyncio.BrokenBarrierError):
            pass
        return out

    monkeypatch.setattr(ws, fn_name, synced)


async def test_forced_race_on_replace_still_allows_exactly_one_writer(client, issuer, world, monkeypatch):
    r, a, t, body = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], {**H(issuer, world, "quinn"), "If-Match": r.headers["ETag"]}
    await _interleaved(monkeypatch, "check")
    res = await asyncio.gather(
        *[client.put(f"{wf_url(world)}/{wid}", json={**body, "description": f"w{i}"}, headers=h) for i in range(2)]
    )
    assert sorted(x.status_code for x in res) == [200, 412]
    assert (await client.get(f"{wf_url(world)}/{wid}", headers=h)).json()["draftRevision"] == 2


async def test_forced_race_on_publish_creates_exactly_one_version(client, issuer, world, monkeypatch, engine):
    r, *_ = await mk_wf(client, issuer, world)
    wid, h = r.json()["id"], H(issuer, world, "quinn")
    await _interleaved(monkeypatch, "check")
    res = await asyncio.gather(*[client.post(f"{wf_url(world)}/{wid}/publish", headers=h) for _ in range(2)])
    assert sorted(x.status_code for x in res) == [201, 409]
    async with engine.connect() as c:
        assert (
            await c.execute(text("select count(*) from workflow_versions where workflow_id=:w"), {"w": wid})
        ).scalar_one() == 1
