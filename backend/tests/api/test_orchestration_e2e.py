"""Workflow types, orchestrations and loops end to end: API -> worker -> MAF -> journal -> API. Real database, real queue, real
checkpoints, real ToolGate (REST upstream mocked); only the model is scripted (no live provider is contacted)."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text

from nexus.domain.hitl import ASK_HUMAN_NAME
from nexus.maf.orchestrations import get_handoff_tool_name
from tests.api.conftest import TOOL_HOST, phase_of
from tests.api.test_ask_human_e2e import answer, answers_seen
from tests.api.test_hitl_e2e import decide, requests_of
from tests.api.test_runs_api import AG, RUNS, WF, cfg, submit  # noqa: F401  (cfg is an autouse fixture)
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import events, rig, run_row  # noqa: F401  (rig is a fixture)
from tests.fakes.chat_client import Turn

TYPES = lambda world: f"/api/v1/projects/{P(world)}/workflow-types"  # noqa: E731


@pytest.fixture(autouse=True)
async def ceilings(engine, cfg):  # noqa: F811
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_orchestration_rounds = 8, max_loop_iterations = 3 where id = 1"))
    yield
    async with engine.begin() as c:
        await c.execute(text("update system_limits set max_orchestration_rounds = null, max_loop_iterations = null where id = 1"))


async def agent(client, issuer, world, cfg_id, name=None, tools=()):
    h = H(issuer, world, "quinn")
    r = await client.post(
        AG(world),
        json={
            "name": name or f"ag-{uuid.uuid4().hex[:6]}",
            "instructions": "x",
            "llmConfigurationId": cfg_id,
            "modelId": "m1",
            "temperature": "0.5",
            "maxOutputTokens": 1000,
            "maxTokens": 50000,
            "maxCost": "5",
            "maxTurns": 10,
            "maxToolCalls": 10,
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    for t in tools:
        assert (await client.put(f"{AG(world)}/{aid}/tools/{t}", headers=h)).status_code == 204
    return aid, r.json()["name"]


async def rest_tool(client, issuer, world, approval=False):
    r = await client.post(
        f"/api/v1/projects/{P(world)}/tools",
        json={
            "name": f"lookup-{uuid.uuid4().hex[:4]}",
            "target": f"https://{TOOL_HOST}/run",
            "parametersSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            "effect": "external" if approval else "read",
            "requiresApproval": approval,
            "timeoutSeconds": 5,
            "maxRetries": 0,
        },
        headers=H(issuer, world, "quinn"),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["name"]


def orchestration(world, kind, participants, **settings):
    return {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "team",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {
                "key": "team",
                "type": kind,
                "participants": [{"agentId": a, "responsibility": f"works on {i}"} for i, a in enumerate(participants)],
                "reads": ["topic"],
                "writes": ["answer"],
                **settings,
            },
            {"key": "end", "type": "terminal", "reads": ["answer"]},
        ],
        "edges": [{"from": "team", "to": "end"}],
    }


async def publish_active(client, issuer, world, body):
    h = H(issuer, world, "quinn")
    r = await client.post(WF(world), json=body, headers=h)
    assert r.status_code == 201, r.text
    wid = r.json()["id"]
    p = await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    assert p.status_code == 201, p.text
    assert (await client.post(f"{WF(world)}/{wid}/activate", headers=h)).status_code == 200
    return wid, p.json()


def pick(name):
    return Turn(text=json.dumps({"terminate": False, "reason": "r", "next_speaker": name, "final_message": None}))


def done(message=None):
    return Turn(text=json.dumps({"terminate": True, "reason": "ok", "next_speaker": None, "final_message": message}))


async def output_of(client, issuer, world, rid):
    return (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "alice"))).json()


# -- types, drafts, validation ----------------------------------------------------------------------------------------------


async def test_the_workflow_types_come_from_the_backend_with_the_current_ceilings(client, issuer, world):
    client._transport.app.state.workflow_builders = frozenset({"WorkflowBuilder", "GroupChatBuilder"})
    r = await client.get(TYPES(world), headers=H(issuer, world, "alice"))
    assert r.status_code == 200, r.text
    by = {t["code"]: t for t in r.json()}
    assert set(by) == {"sequential", "concurrent", "group_chat", "handoff", "magentic"}
    assert by["group_chat"]["available"] is True and by["magentic"]["available"] is False
    assert by["group_chat"]["limits"][0]["max"] == 8 and by["sequential"]["loopIterations"]["max"] == 3


async def test_an_orchestration_draft_round_trips_and_says_its_type(client, issuer, world, cfg, engine):  # noqa: F811
    a1, _ = await agent(client, issuer, world, cfg)
    a2, _ = await agent(client, issuer, world, cfg)
    boss, _ = await agent(client, issuer, world, cfg)
    body = orchestration(world, "group_chat", [a1, a2], orchestratorAgentId=boss, maxRounds=4)
    h = H(issuer, world, "quinn")
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    got = (await client.get(f"{WF(world)}/{wid}", headers=h)).json()
    assert got["workflowType"] == "group_chat"
    step = got["steps"][0]
    assert step["participants"] == [
        {"agentId": a1, "responsibility": "works on 0"},
        {"agentId": a2, "responsibility": "works on 1"},
    ]
    assert step["orchestratorAgentId"] == boss and step["maxRounds"] == 4 and "parallelAgentIds" not in step
    v = (await client.post(f"{WF(world)}/{wid}/validate", headers=h)).json()
    assert v["valid"] is True and v["warnings"] == []
    # unknown field names are still refused (only the registry's settings are accepted)
    bad = orchestration(world, "group_chat", [a1, a2], orchestratorAgentId=boss, maxRounds=4)
    bad["steps"][0]["madeUpSetting"] = 1
    assert (await client.post(WF(world), json=bad, headers=h)).status_code == 422


async def test_a_loop_branch_round_trips(client, issuer, world, cfg):  # noqa: F811
    a1, _ = await agent(client, issuer, world, cfg)
    a2, _ = await agent(client, issuer, world, cfg)
    body = loop_workflow(world, a1, a2, max_iterations=2)
    h = H(issuer, world, "quinn")
    wid = (await client.post(WF(world), json=body, headers=h)).json()["id"]
    got = (await client.get(f"{WF(world)}/{wid}", headers=h)).json()
    assert {"from": "review", "to": "write", "when": "revise", "maxIterations": 2} in got["edges"]
    assert got["workflowType"] == "sequential"
    over = loop_workflow(world, a1, a2, max_iterations=4)  # above the system's max_loop_iterations (3)
    assert (await client.post(WF(world), json=over, headers=h)).status_code == 422


async def test_older_limit_clients_keep_the_new_ceilings(client, issuer, world, engine):
    body = {
        "maxOutputTokens": 2000,
        "maxRunTokens": 100000,
        "maxRunCost": 10,
        "maxTurns": 20,
        "maxToolCalls": 30,
        "maxConcurrentRuns": 3,
        "maxTemperature": 1.5,
    }
    r = await client.put("/api/v1/system-limits", json=body, headers=H(issuer, world, "sysadm"))
    assert r.status_code == 200, r.text
    assert r.json()["maxOrchestrationRounds"] == 8 and r.json()["maxLoopIterations"] == 3  # left out: kept
    r = await client.put("/api/v1/system-limits", json={**body, "maxLoopIterations": 2}, headers=H(issuer, world, "sysadm"))
    assert r.json()["maxLoopIterations"] == 2
    async with engine.begin() as c:
        await c.execute(text("update system_limits set updated_by = null where id = 1"))


# -- runs -------------------------------------------------------------------------------------------------------------------


async def test_a_group_chat_run_journals_every_turn_and_calls_tools_through_the_gate(client, issuer, world, cfg, rig, engine):  # noqa: F811
    tid, tname = await rest_tool(client, issuer, world)
    writer, wname = await agent(client, issuer, world, cfg, tools=[tid])
    critic, cname = await agent(client, issuer, world, cfg)
    boss, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(
        client, issuer, world, orchestration(world, "group_chat", [writer, critic], orchestratorAgentId=boss, maxRounds=6)
    )
    rig.script(boss, pick(wname), pick(cname), done())
    rig.script(writer, Turn(tool_calls=[(tname, {"q": "facts"})]), Turn(text="DRAFT"))
    rig.script(critic, Turn(text="APPROVED NOTE"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    assert await rig.worker().run_once() is True
    assert await run_row(engine, rid) == ("completed", None, True, 1)
    assert (await output_of(client, issuer, world, rid))["output"] == {"answer": "APPROVED NOTE"}
    ev = await events(engine, rid)
    types = [t for t, _, _ in ev]
    assert types[:3] == ["run.created", "run.started", "step.started"]
    assert types.count("agent.turn.started") == 2 and types.count("agent.turn.completed") == 2
    assert "tool.started" in types and "tool.completed" in types  # the participant's tool call, journaled by the gate
    assert types[-1] == "run.completed"
    assert len(rig.tool_hits) == 1  # the REST tool really ran, through ToolGate and the egress policy
    async with engine.connect() as c:
        steps = (
            await c.execute(text("select step_key, status from run_steps where run_id=:i order by started_at"), {"i": rid})
        ).all()
        usage = (await c.execute(text("select count(*) from llm_call_usage where run_id=:i"), {"i": rid})).scalar_one()
    assert [tuple(s) for s in steps] == [("team", "completed"), ("end", "completed")]
    assert usage == 6  # every model call is recorded: the orchestrator's 3, the writer's 2 and the critic's 1


async def test_a_handoff_run_pauses_for_an_approval_inside_a_participant_and_resumes(client, issuer, world, cfg, rig, engine):  # noqa: F811
    tid, tname = await rest_tool(client, issuer, world, approval=True)
    triage, tri_name = await agent(client, issuer, world, cfg)
    billing, bill_name = await agent(client, issuer, world, cfg, tools=[tid])
    body = orchestration(world, "handoff", [triage, billing], startAgentId=triage, maxHandoffs=2)
    wid, _ = await publish_active(client, issuer, world, body)
    rig.script(triage, Turn(text="Passing you on.", tool_calls=[(get_handoff_tool_name(bill_name), {})]))
    rig.script(billing, Turn(tool_calls=[(tname, {"q": "refund 7"})]), Turn(text="Refund issued."))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    [req] = await requests_of(client, issuer, world, rid)
    assert req["agentId"] == billing and req["stepKey"] == "team"  # the approval names the participant that asked
    assert (await decide(client, issuer, world, rid, req["id"])).status_code == 200
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert (await output_of(client, issuer, world, rid))["output"] == {"answer": "Refund issued."}
    handoffs = [d for t, _, d in await events(engine, rid) if t == "orchestration.handoff"]
    assert len(handoffs) == 1 and handoffs[0]["toAgentId"] == billing
    assert len(rig.tool_hits) == 1


async def test_ask_human_inside_a_group_chat_participant_round_trips(client, issuer, world, cfg, rig, engine):  # noqa: F811
    writer, wname = await agent(client, issuer, world, cfg)
    critic, _ = await agent(client, issuer, world, cfg)
    boss, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(
        client, issuer, world, orchestration(world, "group_chat", [writer, critic], orchestratorAgentId=boss, maxRounds=6)
    )
    rig.script(boss, pick(wname), done())
    rig.script(
        writer, Turn(tool_calls=[(ASK_HUMAN_NAME, {"question": "Which region?", "options": ["eu", "us"]})]), Turn(text="EU NOTE")
    )
    rig.script(critic, Turn(text="unused"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[0] in ("awaiting_input", "awaiting_approval")
    [req] = await requests_of(client, issuer, world, rid)
    assert req["agentId"] == writer
    assert (await answer(client, issuer, world, rid, req["id"], selected=["eu"])).status_code == 200
    await rig.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert (await output_of(client, issuer, world, rid))["output"] == {"answer": "EU NOTE"}
    assert answers_seen(rig.clients[writer]) == [{"selectedOptions": ["eu"], "response": None}]  # reached the agent


async def test_a_magentic_run_completes_with_the_managers_answer(client, issuer, world, cfg, rig, engine):  # noqa: F811
    researcher, rname = await agent(client, issuer, world, cfg)
    manager, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(
        client, issuer, world, orchestration(world, "magentic", [researcher], managerAgentId=manager, maxRounds=4, maxStalls=2)
    )
    item = lambda a: {"reason": "r", "answer": a}  # noqa: E731
    ledger = lambda ok: Turn(  # noqa: E731
        text=json.dumps(
            {
                "is_request_satisfied": item(ok),
                "is_in_loop": item(False),
                "is_progress_being_made": item(True),
                "next_speaker": item(rname),
                "instruction_or_question": item("research"),
            }
        )
    )
    rig.script(manager, Turn(text="FACTS"), Turn(text="PLAN"), ledger(False), ledger(True), Turn(text="THE ANSWER"))
    rig.script(researcher, Turn(text="FINDINGS"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("completed", None, True, 1)
    assert (await output_of(client, issuer, world, rid))["output"] == {"answer": "THE ANSWER"}
    ev = await events(engine, rid)
    assert any(t == "orchestration.plan" for t, _, _ in ev)
    # tokens of the manager's 5 calls and the researcher's 1 (scripted 10 in / 5 out each) are reported on the team's own step,
    # which is where the run summary reads them: a Magentic run's total is never "not reported"
    async with engine.connect() as c:
        recorded = (
            await c.execute(text("select sum(total_tokens) from llm_call_usage where run_id=:i"), {"i": rid})
        ).scalar_one()
    [done] = [d for t, k, d in ev if t == "step.completed" and k == "team"]
    assert done["tokenUsage"] == {"inputTokens": 60, "outputTokens": 30, "totalTokens": 90}
    assert done["tokenUsage"]["totalTokens"] == recorded
    # the usage API reports the same totals for the whole run (the manager's and the participant's calls together)
    api = await client.get(f"{RUNS(world)}/{rid}/usage", headers=H(issuer, world, "alice"))
    assert api.status_code == 200, api.text
    usage = api.json()["usage"]
    assert (usage["inputTokens"], usage["outputTokens"], usage["totalTokens"], usage["llmCalls"]) == (60, 30, 90, 6)
    assert usage["usageComplete"] is True


async def test_an_orchestration_round_limit_fails_the_run_with_a_message(client, issuer, world, cfg, rig, engine):  # noqa: F811
    a1, n1 = await agent(client, issuer, world, cfg)
    a2, _ = await agent(client, issuer, world, cfg)
    boss, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(
        client, issuer, world, orchestration(world, "group_chat", [a1, a2], orchestratorAgentId=boss, maxRounds=2)
    )
    rig.script(boss, pick(n1))
    rig.script(a1, Turn(text="again"))
    rig.script(a2, Turn(text="unused"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("failed", "orchestration_limit_exceeded", True, 1)
    last = (await events(engine, rid))[-1]
    assert last[0] == "run.failed" and last[2]["code"] == "orchestration_limit_exceeded" and "limit" in last[2]["message"]


def loop_workflow(world, a1, a2, max_iterations=2):
    return {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "write",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "write", "type": "agent", "agentId": a1, "reads": ["topic", "feedback"], "writes": ["draft"]},
            {"key": "review", "type": "agentic_router", "agentId": a2, "reads": ["draft"], "writes": ["feedback"]},
            {"key": "end", "type": "terminal", "reads": ["draft"]},
        ],
        "edges": [
            {"from": "write", "to": "review"},
            {"from": "review", "to": "write", "when": "revise", "maxIterations": max_iterations},
            {"from": "review", "to": "end", "when": "approve"},
        ],
    }


async def test_a_loop_run_repeats_then_finishes(client, issuer, world, cfg, rig, engine):  # noqa: F811
    a1, _ = await agent(client, issuer, world, cfg)
    a2, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(client, issuer, world, loop_workflow(world, a1, a2))
    rig.script(a1, Turn(text="D1"), Turn(text="D2"))
    rig.script(a2, Turn(text="revise"), Turn(text="approve"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("completed", None, True, 1)
    assert (await output_of(client, issuer, world, rid))["output"] == {"draft": "D2"}
    starts = [d.get("iteration") for t, k, d in await events(engine, rid) if t == "step.started" and k == "write"]
    assert starts == [1, 2]  # journaled per pass


async def test_an_exhausted_loop_fails_the_run_with_loop_limit_exceeded(client, issuer, world, cfg, rig, engine):  # noqa: F811
    a1, _ = await agent(client, issuer, world, cfg)
    a2, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(client, issuer, world, loop_workflow(world, a1, a2, max_iterations=1))
    rig.script(a1, Turn(text="D"))
    rig.script(a2, Turn(text="revise"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("failed", "loop_limit_exceeded", True, 1)
    ev = await events(engine, rid)
    assert ev[-1][0] == "run.failed"
    assert ev[-1][2]["detail"] == {"step": "review", "branch": "revise", "iteration": 1, "maxIterations": 1}
    assert "maximum number of iterations" in ev[-1][2]["message"]
    assert "run.completed" not in [t for t, _, _ in ev]
    got = await output_of(client, issuer, world, rid)
    assert got["status"] == "failed" and got.get("output") in (None, {})


async def test_cancelling_an_orchestration_stops_it(client, issuer, world, cfg, rig, engine):  # noqa: F811
    a1, n1 = await agent(client, issuer, world, cfg)
    a2, n2 = await agent(client, issuer, world, cfg)
    boss, _ = await agent(client, issuer, world, cfg)
    wid, _ = await publish_active(
        client, issuer, world, orchestration(world, "group_chat", [a1, a2], orchestratorAgentId=boss, maxRounds=6)
    )
    rig.script(boss, pick(n1), pick(n2), done())
    rig.script(a1, Turn(text="slow", delay=1.0))
    rig.script(a2, Turn(text="never"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    work = asyncio.create_task(rig.worker().run_once())
    await asyncio.sleep(0.4)
    assert (await client.post(f"{RUNS(world)}/{rid}/cancel", headers=H(issuer, world, "quinn"))).status_code in (200, 202)
    await work
    assert (await run_row(engine, rid))[:2] == ("cancelled", None)
    assert rig.clients[a2].calls == 0  # nobody spoke after the cancel


async def test_a_tool_step_on_a_loop_really_runs_on_every_pass_with_its_own_ledger_entry(client, issuer, world, cfg, rig, engine):  # noqa: F811
    tid, _ = await rest_tool(client, issuer, world)
    judge, _ = await agent(client, issuer, world, cfg)
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "fetch",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "fetch", "type": "tool", "toolId": tid, "reads": ["topic"], "writes": ["data"]},
            {"key": "judge", "type": "agentic_router", "agentId": judge, "reads": ["data"], "writes": ["v"]},
            {"key": "end", "type": "terminal", "reads": ["data"]},
        ],
        "edges": [
            {"from": "fetch", "to": "judge"},
            {"from": "judge", "to": "fetch", "when": "again", "maxIterations": 2},
            {"from": "judge", "to": "end", "when": "enough"},
        ],
    }
    wid, _ = await publish_active(client, issuer, world, body)
    rig.script(judge, Turn(text="again"), Turn(text="again"), Turn(text="enough"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()
    assert await run_row(engine, rid) == ("completed", None, True, 1)
    assert len(rig.tool_hits) == 3  # three real calls, never a replay of the first
    async with engine.connect() as c:
        ids = (
            (
                await c.execute(
                    text("select call_id from tool_invocations where run_id=:i order by started_at, call_id"), {"i": rid}
                )
            )
            .scalars()
            .all()
        )
    assert ids == [f"{rid}:fetch", f"{rid}:fetch#2", f"{rid}:fetch#3"]  # the first pass keeps the id it always had
