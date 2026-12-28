"""Token usage + Langfuse tracing end to end: API submit -> real worker (fake model, fake tool upstream, real Postgres, real
checkpoints) -> llm_call_usage rows -> usage APIs, with the REAL Langfuse SDK exporting to an in-memory exporter (no network)."""

import json
import uuid

from agent_framework import ChatResponse, Content, Message
from langfuse import Langfuse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text

from nexus.application.tracing import NOOP_TRACER
from nexus.infrastructure.observability.langfuse_tracer import LangfuseTracer, build_tracer
from nexus.worker.executor import RunExecutor
from nexus.worker.service import WorkerService
from tests.api.conftest import TOOL_HOST, phase_of
from tests.api.test_hitl_e2e import approval_workflow, decide, requests_of
from tests.api.test_runs_api import AG, RUNS, WF, active_workflow, cfg, run_body, submit  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import Rig, rig, run_row  # noqa: F401
from tests.fakes.chat_client import FakeChatClient, Turn
from tests.unit.test_langfuse_tracer import SECRET, _Exploding, enabled

USAGE = lambda world, rid, k="A": f"/api/v1/projects/{P(world, k)}/runs/{rid}/usage"  # noqa: E731


def worker(rig: Rig, tracer=NOOP_TRACER, owner="w1") -> WorkerService:
    class FakeProvider:
        async def prepare(self, specs, state):
            return lambda spec: rig.clients[str(spec.agent_id)]

    ex = RunExecutor(rig.engine, rig.settings, rig.secrets, rig.egress(), FakeProvider(), owner, tracer=tracer)
    return WorkerService(rig.engine, rig.settings, ex)


def tracer():
    exp = InMemorySpanExporter()
    t = build_tracer(enabled(), span_exporter=exp)
    assert t.enabled
    return t, exp


def spans(t, exp):
    t.flush()
    return list(exp.get_finished_spans())


def attrs(s):
    return dict(s.attributes or {})


def meta(s, key):
    v = attrs(s).get(f"langfuse.observation.metadata.{key}")
    try:
        return json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return v


async def mk_agent(client, h, world, cfg_id, name):
    r = await client.post(
        AG(world),
        json={
            "name": f"{name}-{uuid.uuid4().hex[:6]}",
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
    return r.json()["id"], r.json()["name"]


async def two_agent_workflow(client, issuer, world, cfg_id):
    """research (has a tool) -> report -> end"""
    h = H(issuer, world, "quinn")
    research, research_name = await mk_agent(client, h, world, cfg_id, "research")
    report, report_name = await mk_agent(client, h, world, cfg_id, "report")
    tool_name = f"lookup-{uuid.uuid4().hex[:4]}"
    t = await client.post(
        f"/api/v1/projects/{P(world)}/tools",
        json={
            "name": tool_name,
            "target": f"https://{TOOL_HOST}/run",
            "parametersSchema": {"type": "object"},
            "effect": "read",
            "timeoutSeconds": 5,
            "maxRetries": 0,
        },
        headers=h,
    )
    assert t.status_code == 201, t.text
    assert (await client.put(f"{AG(world)}/{research}/tools/{t.json()['id']}", headers=h)).status_code == 204
    body = {
        "name": f"fin-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "research",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "research", "type": "agent", "agentId": research, "reads": ["topic"], "writes": ["notes"]},
            {"key": "report", "type": "agent", "agentId": report, "reads": ["notes"], "writes": ["out"]},
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "research", "to": "report"}, {"from": "report", "to": "end"}],
    }
    w = await client.post(WF(world), json=body, headers=h)
    assert w.status_code == 201, w.text
    wid = w.json()["id"]
    await client.post(f"{WF(world)}/{wid}/publish", headers=h)
    await client.post(f"{WF(world)}/{wid}/activate", headers=h)
    return wid, body["name"], (research, research_name), (report, report_name), tool_name


async def usage_rows(engine, rid):
    async with engine.connect() as c:
        return (
            await c.execute(
                text(
                    "select agent_id::text, status, input_tokens, output_tokens, total_tokens, total_cost, run_attempt "
                    "from llm_call_usage where run_id = :r order by started_at, id"
                ),
                {"r": rid},
            )
        ).all()


# -- the main scenario -----------------------------------------------------------------------------------------------------------
async def test_workflow_trace_agents_llm_calls_tools_and_usage_api_agree(client, issuer, world, cfg, rig, engine):
    wid, wf_name, (ra, ra_name), (rp, rp_name), tool = await two_agent_workflow(client, issuer, world, cfg)
    rig.script(
        ra,
        Turn(tool_calls=[(tool, {})], input_tokens=1000, output_tokens=300),
        Turn(text="NOTES", input_tokens=2000, output_tokens=500),
    )
    rig.script(rp, Turn(text="REPORT", input_tokens=4000, output_tokens=1000))
    t, exp = tracer()
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    assert await worker(rig, t).run_once() is True
    assert (await run_row(engine, rid))[:2] == ("completed", None)

    # one row per provider request, attributed to the right agent
    rows = await usage_rows(engine, rid)
    assert [(r[0], r[2], r[3]) for r in rows] == [(ra, 1000, 300), (ra, 2000, 500), (rp, 4000, 1000)]

    # usage API: workflow total == sum of agents == sum of calls
    body = (await client.get(USAGE(world, rid) + "?includeCalls=true", headers=H(issuer, world, "alice"))).json()
    assert body["status"] == "completed" and body["workflowId"] == wid and body["workflowName"] == wf_name
    assert body["usage"] == {
        "inputTokens": 7000,
        "outputTokens": 1800,
        "totalTokens": 8800,
        "cachedInputTokens": 0,
        "reasoningTokens": 0,
        "llmCalls": 3,
        "failedCalls": 0,
        "callsWithoutUsage": 0,
        "usageComplete": True,
    }
    assert body["cost"]["status"] == "unavailable"  # model prices aren't kept: cost is never guessed
    agents = {a["agentId"]: a for a in body["agents"]}
    assert agents[ra]["agentName"] == ra_name and agents[rp]["agentName"] == rp_name and body["agentsExecuted"] == 2
    assert (agents[ra]["usage"]["inputTokens"], agents[ra]["usage"]["outputTokens"], agents[ra]["usage"]["llmCalls"]) == (
        3000,
        800,
        2,
    )
    assert (agents[rp]["usage"]["totalTokens"], agents[rp]["usage"]["llmCalls"]) == (5000, 1)
    assert sum(a["usage"]["totalTokens"] for a in body["agents"]) == body["usage"]["totalTokens"]
    assert sum(c["totalTokens"] for c in body["calls"]) == body["usage"]["totalTokens"]
    assert body["models"] == [{"provider": "openai_compatible", "model": "m1", **{k: body[k] for k in ("usage", "cost")}}]

    # the budget ledger (independent code path) agrees with the usage table
    async with engine.connect() as c:
        ledger = (
            await c.execute(text("select tokens from budget_usage where run_id = :r and scope_key = 'run'"), {"r": rid})
        ).scalar_one()
    assert ledger == 8800

    # Langfuse: ONE trace for the run; agents under the workflow root; generations and the tool under their agent
    ss = spans(t, exp)
    assert {format(s.context.trace_id, "032x") for s in ss} == {Langfuse.create_trace_id(seed=rid)}
    by_name = {s.name: s for s in ss}
    root = by_name[f"workflow:{wf_name}"]
    a_obs, p_obs = by_name[f"agent:{ra_name}"], by_name[f"agent:{rp_name}"]
    assert a_obs.parent.span_id == root.context.span_id and p_obs.parent.span_id == root.context.span_id
    gens = [s for s in ss if attrs(s).get("langfuse.observation.type") == "generation"]
    assert len(gens) == 3  # exactly one generation per provider request: nothing from MAF's own instrumentation
    assert sorted(s.parent.span_id == a_obs.context.span_id for s in gens) == [False, True, True]
    assert sorted(json.loads(attrs(g)["langfuse.observation.usage_details"])["total"] for g in gens) == [1300, 2500, 5000]
    tools = [s for s in ss if attrs(s).get("langfuse.observation.type") == "tool"]
    assert len(tools) == 1 and tools[0].parent.span_id == a_obs.context.span_id and meta(tools[0], "status") == "succeeded"
    assert (meta(a_obs, "input_tokens"), meta(a_obs, "output_tokens"), meta(a_obs, "llm_calls")) == (3000, 800, 2)
    assert meta(a_obs, "agent_id") == ra and meta(a_obs, "workflow_run_id") == rid and meta(a_obs, "model_name") == "m1"
    out = json.loads(attrs(root)["langfuse.observation.output"])
    assert out["status"] == "completed" and out["run_usage_all_attempts"]["totalTokens"] == 8800
    assert attrs(root)["langfuse.trace.metadata.project_id"] == P(world) and attrs(root)["session.id"] == rid
    assert "user.id" not in attrs(root)  # not captured unless LANGFUSE_CAPTURE_USER_ID=true
    dump = str([attrs(s) for s in ss])
    assert SECRET not in dump and "NOTES" not in dump and "REPORT" not in dump  # no credentials, no content by default

    # agent endpoint: only this agent's calls, with its run history
    ab = (await client.get(f"{AG(world)}/{ra}/usage", headers=H(issuer, world, "alice"))).json()
    assert ab["usage"]["totalTokens"] == 3800 and [r["runId"] for r in ab["runs"]] == [rid]
    # project endpoint: by workflow / agent / model
    pb = (await client.get(f"/api/v1/projects/{P(world)}/usage", headers=H(issuer, world, "alice"))).json()
    wfs = {w["workflowId"]: w for w in pb["workflows"]}
    assert wfs[wid]["usage"]["totalTokens"] == 8800 and wfs[wid]["runs"] == 1 and wfs[wid]["workflowName"] == wf_name


# -- failures keep what was already consumed ---------------------------------------------------------------------------------------
class FailsSecond(FakeChatClient):
    def _inner_get_response(self, **kw):
        if self.calls == 1:
            self.calls += 1

            async def boom():
                raise ConnectionError("provider went away")

            return boom()
        return super()._inner_get_response(**kw)


async def test_agent_failure_after_successful_calls_keeps_the_partial_usage(client, issuer, world, cfg, rig, engine):
    wid, _, (ra, _), (rp, _), tool = await two_agent_workflow(client, issuer, world, cfg)
    rig.clients[ra] = FailsSecond([Turn(tool_calls=[(tool, {})], input_tokens=100, output_tokens=10), Turn(text="never")])
    rig.script(rp, Turn(text="never reached"))
    t, exp = tracer()
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await worker(rig, t).run_once()
    assert (await run_row(engine, rid))[0] == "failed"
    assert [(r[1], r[4]) for r in await usage_rows(engine, rid)] == [("succeeded", 110), ("failed", None)]
    body = (await client.get(USAGE(world, rid), headers=H(issuer, world, "quinn"))).json()
    assert body["status"] == "failed" and body["usage"]["totalTokens"] == 110
    assert (body["usage"]["llmCalls"], body["usage"]["failedCalls"], body["usage"]["callsWithoutUsage"]) == (2, 1, 1)
    assert body["cost"]["status"] == "unavailable"  # never reported as zero
    root = next(s for s in spans(t, exp) if s.name.startswith("workflow:"))
    assert meta(root, "workflow_status") == "failed" and attrs(root)["langfuse.observation.level"] == "ERROR"


async def test_a_budget_refusal_makes_no_provider_request_and_records_no_usage(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="never"))
    rid = (await submit(client, issuer, world, wid, budget={"maxTokens": 5})).json()["id"]
    await worker(rig).run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "budget.exceeded") and rig.clients[aid].calls == 0
    assert await usage_rows(engine, rid) == []
    body = (await client.get(USAGE(world, rid), headers=H(issuer, world, "quinn"))).json()
    assert body["usage"]["llmCalls"] == 0 and body["cost"] == {
        "status": "unavailable",
        "basis": "estimate from configured model pricing",
        "input": None,
        "output": None,
        "total": None,
    }


async def test_missing_provider_usage_is_reported_as_unavailable(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="x", input_tokens=None, output_tokens=None))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await worker(rig).run_once()
    body = (await client.get(USAGE(world, rid), headers=H(issuer, world, "quinn"))).json()
    assert body["usage"]["callsWithoutUsage"] == 1 and body["usage"]["totalTokens"] == 0 and not body["usage"]["usageComplete"]
    assert body["cost"]["status"] == "unavailable"


# -- Langfuse optional ------------------------------------------------------------------------------------------------------------
async def test_usage_is_recorded_with_langfuse_disabled(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await rig.worker().run_once()  # the pre-existing worker wiring: no tracer at all
    assert [(r[1], r[4]) for r in await usage_rows(engine, rid)] == [("succeeded", 15)]


async def test_a_broken_langfuse_never_affects_the_run(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await worker(rig, LangfuseTracer(_Exploding(), capture_content=False, content_max_chars=100)).run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert [(r[1], r[4]) for r in await usage_rows(engine, rid)] == [("succeeded", 15)]


# -- HITL: pause and resume keep one trace -----------------------------------------------------------------------------------------
async def test_hitl_pause_and_resume_share_one_trace_and_usage_spans_both_attempts(client, issuer, world, cfg, rig, engine):
    wid, aid, tool, _ = await approval_workflow(client, issuer, world, cfg)
    rig.script(
        aid,
        Turn(tool_calls=[(tool, {"to": "x"})], input_tokens=50, output_tokens=5),
        Turn(text="DONE", input_tokens=60, output_tokens=6),
    )
    t, exp = tracer()
    rid = (await client.post(RUNS(world), json=run_body(wid), headers=H(issuer, world, "quinn"))).json()["id"]
    await worker(rig, t, "w1").run_once()
    assert (await run_row(engine, rid))[0] == "awaiting_approval"
    req = (await requests_of(client, issuer, world, rid))[0]["id"]
    assert (await decide(client, issuer, world, rid, req)).status_code == 200
    await worker(rig, t, "w2").run_once()  # resumed by another worker
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert [(r[4], r[6]) for r in await usage_rows(engine, rid)] == [(55, 1), (66, 2)]  # each attempt's call, once
    body = (await client.get(USAGE(world, rid), headers=H(issuer, world, "quinn"))).json()
    assert body["usage"]["totalTokens"] == 121 and body["usage"]["llmCalls"] == 2
    ss = spans(t, exp)
    assert {format(s.context.trace_id, "032x") for s in ss} == {Langfuse.create_trace_id(seed=rid)}
    roots = [s for s in ss if s.name.startswith("workflow:")]
    assert sorted(meta(r, "workflow_status") for r in roots) == ["awaiting_human", "completed"]
    names = [s.name for s in ss]
    for ev in ("hitl.requests", "hitl.paused", "hitl.approval_received", "hitl.resumed"):
        assert ev in names, ev
    received = next(s for s in ss if s.name == "hitl.approval_received")
    assert meta(received, "waiting_seconds") >= 0 and meta(received, "tool_name") == tool


# -- authorisation and project isolation ---------------------------------------------------------------------------------------------
async def test_usage_endpoints_enforce_membership_permission_and_project_isolation(client, issuer, world, cfg, rig, engine):
    wid, aid = await active_workflow(client, issuer, world, cfg)
    rig.script(aid, Turn(text="ok"))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await worker(rig).run_once()
    a_paths = [USAGE(world, rid), f"{AG(world)}/{aid}/usage", f"/api/v1/projects/{P(world)}/usage"]
    for path in a_paths:
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=H(issuer, world, "alice"))).status_code == 200  # viewer: run:read
        assert (await client.get(path, headers=H(issuer, world, "frank"))).status_code == 403  # member without run:read
        assert (await client.get(path, headers=H(issuer, world, "bob"))).status_code == 404  # not a member of A
    # B's member cannot reach A's run or agent through B's own project path
    assert (await client.get(USAGE(world, rid, "B"), headers=H(issuer, world, "bob"))).status_code == 404
    assert (await client.get(f"{AG(world, 'B')}/{aid}/usage", headers=H(issuer, world, "bob"))).status_code == 404
    pb = (await client.get(f"/api/v1/projects/{P(world, 'B')}/usage", headers=H(issuer, world, "bob"))).json()
    assert pb["runs"] == 0 and pb["usage"]["llmCalls"] == 0 and pb["workflows"] == [] and pb["agents"] == []
    bad = await client.get(
        f"/api/v1/projects/{P(world)}/usage?from=2026-02-01T00:00:00Z&to=2026-01-01T00:00:00Z", headers=H(issuer, world, "alice")
    )
    assert bad.status_code in (400, 422)
    unknown = await client.get(USAGE(world, str(uuid.uuid4())), headers=H(issuer, world, "alice"))
    assert unknown.status_code == 404


class CachedThenSilent(FakeChatClient):
    """Call 1 reports cached + reasoning subsets; call 2 (after a tool) reports nothing."""

    def _inner_get_response(self, **kw):
        n = self.calls

        async def go():
            self.calls += 1
            if n == 0:
                usage = {
                    "input_token_count": 1000,
                    "output_token_count": 300,
                    "cache_read_input_token_count": 800,
                    "reasoning_output_token_count": 120,
                }
                fc = Content.from_function_call(call_id="c1", name=self.script[0].tool_calls[0][0], arguments={})
                return ChatResponse(messages=[Message("assistant", [fc])], usage_details=usage)
            return ChatResponse(messages=[Message("assistant", [Content.from_text("done")])], usage_details=None)

        return go()


async def test_cached_and_reasoning_subsets_are_aggregated_only_from_reported_calls(client, issuer, world, cfg, rig, engine):
    wid, _, (ra, _), (rp, _), tool = await two_agent_workflow(client, issuer, world, cfg)
    rig.clients[ra] = CachedThenSilent([Turn(tool_calls=[(tool, {})])])
    rig.script(rp, Turn(text="R", input_tokens=10, output_tokens=5))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await worker(rig).run_once()
    # unknown usage makes the budget fail closed: no further model call (the report agent never runs)
    assert (await run_row(engine, rid))[:2] == ("failed", "budget.usage_unknown") and rig.clients[rp].calls == 0
    body = (await client.get(USAGE(world, rid), headers=H(issuer, world, "quinn"))).json()
    u = body["usage"]
    assert (u["inputTokens"], u["outputTokens"], u["totalTokens"]) == (1000, 300, 1300)  # subsets NOT added on top
    assert (u["cachedInputTokens"], u["reasoningTokens"], u["callsWithoutUsage"], u["llmCalls"]) == (800, 120, 1, 2)
    assert [a["agentId"] for a in body["agents"]] == [ra] and body["agents"][0]["usage"]["cachedInputTokens"] == 800
