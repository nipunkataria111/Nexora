"""API submit -> worker -> Postgres: the structured handoff is stored and used, the missing value is fetched by the backend,
the settings are fixed in the run snapshot, and the whole run's consumption is summarised."""

import re
import uuid

from sqlalchemy import text

from nexus.application import usage_service
from tests.api.conftest import phase_of
from tests.api.test_runs_api import AG, WF, cfg, submit  # noqa: F401  (cfg is an autouse fixture)
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import Rig, run_row
from tests.context.support import FINANCE, ReasoningClient
from tests.context.test_lifecycle import growth
from tests.fakes.chat_client import FakeChatClient, Turn

SMALL = {
    "context_compaction_min_tokens": 20,
    "context_compaction_select_min_tokens": 50,
    "context_compaction_min_saving_tokens": 10,
    "context_compaction_min_saving_ratio": 0.05,
    "context_relevance_guard": "lexical",  # the test model's tool support is not in the catalogue
}


async def two_agent_workflow(client, issuer, world, llm):
    headers = H(issuer, world, "quinn")
    agents = []
    for name in ("researcher", "analyst"):
        body = {"name": f"{name}-{uuid.uuid4().hex[:6]}", "instructions": "You work with figures.", "llmConfigurationId": llm,
                "modelId": "m1", "temperature": "0.5", "maxOutputTokens": 1000, "maxTokens": 50000, "maxCost": "5",
                "maxTurns": 10, "maxToolCalls": 10}  # fmt: skip
        response = await client.post(AG(world, "A"), json=body, headers=headers)
        assert response.status_code == 201, response.text
        agents.append(response.json()["id"])
    definition = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "research",
        "inputDefinitions": {"topic": {"type": "string"}},
        "steps": [
            {"key": "research", "type": "agent", "agentId": agents[0], "writes": ["findings"]},
            {"key": "analyse", "type": "agent", "agentId": agents[1], "reads": ["findings"], "writes": ["answer"]},
            {"key": "done", "type": "terminal", "reads": ["answer"]},
        ],
        "edges": [{"from": "research", "to": "analyse"}, {"from": "analyse", "to": "done"}],
    }
    created = await client.post(WF(world, "A"), json=definition, headers=headers)
    assert created.status_code == 201, created.text
    wid = created.json()["id"]
    assert (await client.post(f"{WF(world, 'A')}/{wid}/publish", headers=headers)).status_code == 201
    assert (await client.post(f"{WF(world, 'A')}/{wid}/activate", headers=headers)).status_code == 200
    return wid, agents


async def _rows(engine, sql, **params):
    async with engine.connect() as c:
        return list((await c.execute(text(sql), params)).mappings())


async def test_handoff_retrieval_validation_and_measurement_over_the_real_worker(client, engine, issuer, world, cfg, monkeypatch):
    from nexus.core.config import get_settings

    for key, value in SMALL.items():
        monkeypatch.setattr(get_settings(), key, value)
    wf, (researcher, analyst) = await two_agent_workflow(client, issuer, world, cfg)
    rig = Rig(engine)
    rig.clients[researcher] = FakeChatClient([Turn(text=FINANCE)])
    rig.clients[analyst] = reasoning = ReasoningClient(growth)
    response = await submit(client, issuer, world, wf, instruction="Calculate year-over-year revenue growth.")
    rid = response.json()["id"]
    assert await rig.worker().run_once() is True
    assert tuple(await run_row(engine, rid))[:2] == ("completed", None)

    (run,) = await _rows(engine, "select config_snapshot from runs where id = :r", r=rid)
    assert run["config_snapshot"]["context"]["default"]["compaction_select_min_tokens"] == 50

    versions = await _rows(engine, "select * from agent_output_versions where run_id = :r order by created_at", r=rid)
    assert versions[0]["content"] == FINANCE and versions[0]["step_key"] == "research"
    contracts = await _rows(
        engine,
        "select selection from agent_context_handoffs where run_id = :r and output_version_id = :v "
        "and selection ->> 'handoff_version' is not null",  # the other rows are consumers' delivery plans
        r=rid,
        v=versions[0]["id"],
    )
    stored = contracts[0]["selection"]
    assert stored["handoff_version"] == 2 and stored["facts"] and stored["content_hash"] == versions[0]["content_hash"]

    assert "Previous-year revenue: ₹40 lakh" in reasoning.prompts[0]
    assert "narrative continues" not in reasoning.prompts[0] and len(reasoning.prompts[0]) < len(FINANCE)
    assert re.search(r"growth is 25%", versions[-1]["content"])

    events = await _rows(engine, "select type, step_key, data from run_events where run_id = :r order by seq", r=rid)
    started = next(e["data"] for e in events if e["type"] == "step.started" and e["step_key"] == "analyse")
    dependency = started["context"]["dependencies"][0]
    assert dependency["strategy"].startswith("handoff") and dependency["handoff_validation"] == "passed"
    assert "requirement" not in dependency["requirements"][0]  # no task wording in events
    completed = next(e["data"] for e in events if e["type"] == "step.completed" and e["step_key"] == "analyse")
    assert completed["contextCheck"]["status"] in ("verified", "unverified")

    async with engine.connect() as c:
        totals = await usage_service.context_totals(c, rid)
    assert totals["model_calls"] == 2 and totals["calls_without_usage"] == 0
    assert totals["provider_reported"]["input_tokens"] > 0
    assert totals["estimated"]["delivered_tokens"] < totals["estimated"]["original_tokens"]
