"""Ollama through the whole run path: submit -> worker -> ProviderClients -> official OllamaChatClient -> egress (listed private
origin) -> fake Ollama. Agent-specific limits must reach the wire; budget, usage and failure handling must keep working."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.crypto import cipher_from_settings
from nexus.infrastructure.secrets.stores import InMemorySecretStore
from nexus.maf.clients import ProviderClients
from nexus.worker.executor import RunExecutor
from nexus.worker.service import WorkerService
from tests.api.conftest import TOOL_HOST, phase_of, settings
from tests.api.test_runs_api import AG, RUNS, WF, cfg, submit  # noqa: F401  (cfg: autouse limits + configuration)
from tests.api.test_tools_api import H
from tests.api.test_worker_e2e import reserved, run_row

ORIGIN = "http://ollama.internal:11434"


class OllamaNet:
    def __init__(self):
        self.chats: list[httpx.Request] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        if req.url.path != "/api/chat":
            return httpx.Response(404)
        self.chats.append(req)
        body = json.loads(req.content)
        reply = {
            "model": body["model"],
            "created_at": "2026-11-30T00:00:00Z",
            "message": {"role": "assistant", "content": "OLLAMA-SAYS-HI"},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 11,
            "eval_count": 4,
        }
        if body.get("stream"):
            return httpx.Response(
                200, content=json.dumps(reply).encode() + b"\n", headers={"content-type": "application/x-ndjson"}
            )
        return httpx.Response(200, json=reply)

    def egress(self) -> EgressPolicy:
        async def resolver(host, port):
            return {"ollama.internal": ["10.0.4.12"]}.get(host, ["93.184.216.34"])

        return EgressPolicy(
            allowed_hosts=[TOOL_HOST],
            resolver=resolver,
            max_response_bytes=100_000,
            connect_timeout=1,
            total_timeout=3,
            transport=httpx.MockTransport(self.handle),
            private_origins=ORIGIN,
        )


class Stack:
    def __init__(self, engine):
        self.engine, self.net = engine, OllamaNet()
        self.secrets = InMemorySecretStore()
        self.secrets.values["checkpoint-hmac"] = "k" * 40
        self.settings = settings().model_copy(update={"worker_heartbeat_seconds": 0.1, "worker_lease_seconds": 5.0})

    def worker(self):
        egress = self.net.egress()
        clients = ProviderClients(self.engine, cipher_from_settings(self.settings), egress, request_timeout=3)
        return WorkerService(
            self.engine, self.settings, RunExecutor(self.engine, self.settings, self.secrets, egress, clients, "w1")
        )


@pytest.fixture
async def stack(engine, cfg):  # noqa: F811
    """The run fixtures' configuration, as a KEYLESS Ollama configuration (its vault-style secret row is unlinked)."""
    async with engine.begin() as c:
        await c.execute(
            text("update llm_configurations set provider = 'ollama', base_url = :u, secret_ref_id = null where id = :c"),
            {"u": ORIGIN, "c": cfg},
        )
    return Stack(engine)


async def workflow(client, issuer, world, cfg, *, context_tokens, instructions="be brief", max_output=1000):  # noqa: F811
    h = H(issuer, world, "quinn")
    a = await client.post(
        AG(world),
        json={
            "name": f"ag-{uuid.uuid4().hex[:6]}",
            "instructions": instructions,
            "llmConfigurationId": cfg,
            "modelId": "m1",
            "temperature": "0.5",
            "maxOutputTokens": max_output,
            "contextTokens": context_tokens,
            "maxTokens": 50000,
            "maxCost": "5",
            "maxTurns": 10,
            "maxToolCalls": 10,
            "generationOptions": {"top_p": 0.9},
        },
        headers=h,
    )
    assert a.status_code == 201, a.text
    body = {
        "name": f"wf-{uuid.uuid4().hex[:6]}",
        "phaseId": phase_of(world),
        "entryStepKey": "go",
        "inputDefinitions": {"topic": {"type": "string", "required": True}},
        "steps": [
            {"key": "go", "type": "agent", "agentId": a.json()["id"], "reads": ["topic"], "writes": ["out"]},
            {"key": "end", "type": "terminal", "reads": ["out"]},
        ],
        "edges": [{"from": "go", "to": "end"}],
    }
    w = await client.post(WF(world), json=body, headers=h)
    assert w.status_code == 201, w.text
    wid = w.json()["id"]
    assert (await client.post(f"{WF(world)}/{wid}/publish", headers=h)).status_code == 201
    assert (await client.post(f"{WF(world)}/{wid}/activate", headers=h)).status_code == 200
    return wid


async def test_a_run_reaches_ollama_with_the_agents_own_limits(client, issuer, world, cfg, stack, engine, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OLLAMA_HOST", "http://evil.example:11434")
    monkeypatch.setenv("OLLAMA_API_KEY", "ENV-KEY-MUST-NOT-LEAK")
    wid = await workflow(client, issuer, world, cfg, context_tokens=8192)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    got = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()
    assert got["output"] == {"out": "OLLAMA-SAYS-HI"} and got["usage"]["tokens"] == 15  # usage middleware intact
    req = stack.net.chats[0]
    opts = json.loads(req.content)["options"]
    assert opts["num_ctx"] == 8192 and opts["num_predict"] == 1000 and opts["temperature"] == 0.5 and opts["top_p"] == 0.9
    assert "authorization" not in req.headers and req.headers["host"] == "ollama.internal:11434"
    assert await reserved(engine, rid) == 0  # budget reservations settled
    async with engine.connect() as c:
        snap = (await c.execute(text("select config_snapshot from runs where id=:i"), {"i": rid})).scalar_one()
    agent_cfg = next(iter(snap["agents"].values()))["config"]
    assert (
        agent_cfg["provider"] == "ollama" and agent_cfg["context_tokens"] == 8192 and agent_cfg["model_context_tokens"] == 128000
    )


async def test_two_agents_on_one_model_send_their_own_context_windows(client, issuer, world, cfg, stack, engine):  # noqa: F811
    for budget in (16000, 4096):
        wid = await workflow(client, issuer, world, cfg, context_tokens=budget)
        rid = (await submit(client, issuer, world, wid)).json()["id"]
        await stack.worker().run_once()
        assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert [json.loads(r.content)["options"]["num_ctx"] for r in stack.net.chats] == [16000, 4096]


async def test_a_prompt_that_cannot_fit_the_context_budget_stops_before_the_provider(
    client,
    issuer,
    world,
    cfg,
    stack,
    engine,  # noqa: F811
):
    # 1100-token budget, 1000 reserved for output: ~1000 tokens of instructions cannot fit
    wid = await workflow(client, issuer, world, cfg, context_tokens=1100, instructions="x" * 4000)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.context_budget_exceeded")
    assert stack.net.chats == [] and await reserved(engine, rid) == 0
