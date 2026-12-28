"""Worker + ProviderClients + egress-pinned transport + a fake OpenAI-compatible server: no fakes between submit and result
except the network edge itself."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.application import llm_service
from nexus.core.errors import DomainError
from nexus.infrastructure.egress import EgressPolicy
from nexus.infrastructure.secrets.crypto import cipher_from_settings
from nexus.maf.agents import load_agent_spec
from nexus.maf.clients import ProviderClients
from nexus.maf.middleware import RunFailureState
from nexus.worker.executor import RunExecutor
from nexus.worker.service import WorkerService
from tests.api.conftest import TOOL_HOST, settings
from tests.api.test_runs_api import RUNS, active_workflow, cfg, submit  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import events, reserved, run_row, tool_workflow

LLM = "llm.vendor.example"
KEY = "sk-PROVIDER-KEY-777"


def completion(text_="PROVIDER-SAYS-HI", tool_calls=None, usage=(11, 4)):
    msg = {"role": "assistant", "content": None if tool_calls else text_}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": "m1",
        "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
        "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)},
    }


class Net:
    """The fake network edge: one handler for the provider and the tool upstream, dispatched on the Host header."""

    def __init__(self):
        self.llm: list[httpx.Request] = []
        self.tools: list[httpx.Request] = []
        self.llm_responder = lambda req: httpx.Response(200, json=completion())
        self.tool_status = 200

    def handle(self, req):
        if req.headers["host"] == LLM:
            self.llm.append(req)
            return self.llm_responder(req)
        self.tools.append(req)
        return httpx.Response(self.tool_status, text="tool-says-hi")

    def egress(self):
        async def public(h, p):
            return ["93.184.216.34"]

        return EgressPolicy(
            allowed_hosts=[LLM, TOOL_HOST],
            resolver=public,
            max_response_bytes=100_000,
            connect_timeout=1,
            total_timeout=3,
            transport=httpx.MockTransport(self.handle),
        )


async def store_key(engine, cfg_id, key=KEY):
    """Stores the provider key exactly as the LLM Configuration API does: encrypted into the configuration's secret_refs row."""
    async with engine.begin() as c:
        ref = (await c.execute(text("select secret_ref_id from llm_configurations where id = :c"), {"c": cfg_id})).scalar_one()
        await llm_service._store_key(c, cipher_from_settings(settings()), ref, key)


async def drop_stored_key(engine, cfg_id):
    """The configuration loses its key (back to a bare reference with no database credential)."""
    async with engine.begin() as c:
        await c.execute(
            text(
                "update secret_refs set ciphertext = null, encryption_key_id = null, key_hint = null, vault_secret_name = 'v' "
                "where id = (select secret_ref_id from llm_configurations where id = :c)"
            ),
            {"c": cfg_id},
        )


class Stack:
    def __init__(self, engine, net, secrets):
        self.engine, self.net, self.secrets = engine, net, secrets
        from nexus.infrastructure.secrets.stores import InMemorySecretStore

        self.secrets = InMemorySecretStore()
        self.secrets.values["checkpoint-hmac"] = "k" * 40  # the provider key is NOT here: it is in the database (store_key)
        self.settings = settings().model_copy(update={"worker_heartbeat_seconds": 0.1, "worker_lease_seconds": 5.0})
        self.cipher = cipher_from_settings(self.settings)

    def worker(self, owner="w1"):
        egress = self.net.egress()
        clients = ProviderClients(self.engine, self.cipher, egress, request_timeout=3)
        return WorkerService(
            self.engine, self.settings, RunExecutor(self.engine, self.settings, self.secrets, egress, clients, owner)
        )


@pytest.fixture
async def stack(engine, cfg):
    async with engine.begin() as c:
        await c.execute(text("update llm_configurations set base_url = :u where id = :c"), {"u": f"https://{LLM}/v1", "c": cfg})
    await store_key(engine, cfg)
    return Stack(engine, Net(), None)


async def test_full_run_through_the_real_client_stack(client, issuer, world, cfg, stack, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    got = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()
    assert got["output"] == {"out": "PROVIDER-SAYS-HI"}
    assert (
        got["usage"]["tokens"] == 15 and got["usage"]["turns"] == 1 and got["usage"]["usageIncomplete"] is False
    )  # from provider usage
    req = stack.net.llm[0]
    assert req.headers["authorization"] == f"Bearer {KEY}" and req.url.path == "/v1/chat/completions"
    body = json.loads(req.content)
    assert (
        body["model"] == "m1" and body["temperature"] == 0.5 and body["max_completion_tokens"] == 1000
    )  # resolved config reaches the provider
    assert KEY not in json.dumps(await events(engine, rid), default=str)
    async with engine.connect() as c:
        dump = (
            await c.execute(text("select config_snapshot::text || coalesce(failure_code,'') from runs where id=:i"), {"i": rid})
        ).scalar_one()
    assert KEY not in dump
    assert await reserved(engine, rid) == 0


async def test_agent_tool_call_round_trip_through_the_provider(client, issuer, world, cfg, stack, engine):
    wid, aid = await tool_workflow(client, issuer, world, cfg)
    h = H(issuer, world, "quinn")
    async with engine.connect() as c:
        tool = (await c.execute(text("select id from tools where project_id=:p"), {"p": P(world)})).scalar_one()
    assert (await client.put(f"/api/v1/projects/{P(world)}/agents/{aid}/tools/{tool}", headers=h)).status_code == 204
    calls = iter(
        [
            completion(
                tool_calls=[
                    {"id": "call_1", "type": "function", "function": {"name": f"{await _name(engine, tool)}", "arguments": "{}"}}
                ]
            ),
            completion("FINAL"),
        ]
    )
    stack.net.llm_responder = lambda req: httpx.Response(200, json=next(calls))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert len(stack.net.llm) == 2 and len(stack.net.tools) == 2  # tool called by the model, then the tool step
    second = json.loads(stack.net.llm[1].content)["messages"]
    assert any(m["role"] == "tool" and "tool-says-hi" in str(m["content"]) for m in second)  # result was fed back to the model


async def _name(engine, tool_id):
    async with engine.connect() as c:
        return (await c.execute(text("select name from tools where id=:i"), {"i": tool_id})).scalar_one()


@pytest.mark.parametrize("status,code", [(429, "llm.rate_limited"), (401, "llm.auth_failed"), (500, "llm.upstream_error")])
async def test_provider_failures_fail_the_run_with_a_stable_code_after_exactly_one_attempt(
    client, issuer, world, cfg, stack, engine, status, code
):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    stack.net.llm_responder = lambda req: httpx.Response(status, json={"error": {"message": "UPSTREAM-SECRET-DETAIL"}})
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", code) and len(stack.net.llm) == 1
    async with engine.connect() as c:
        dump = (await c.execute(text("select coalesce(failure_detail,'') from runs where id=:i"), {"i": rid})).scalar_one() + str(
            await events(engine, rid)
        )
    assert "UPSTREAM-SECRET-DETAIL" not in dump
    assert await reserved(engine, rid) == 0


async def test_failed_provider_run_can_be_resumed_after_recovery(client, issuer, world, cfg, stack, engine):
    wid, _ = await tool_workflow(client, issuer, world, cfg)
    stack.net.llm_responder = lambda req: httpx.Response(503, json={})
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.upstream_error")
    stack.net.llm_responder = lambda req: httpx.Response(200, json=completion("RECOVERED"))  # the provider is back
    r = await client.post(f"{RUNS(world)}/{rid}/resume", headers=H(issuer, world, "quinn"))
    assert r.status_code == 202  # a checkpoint exists from before the failing step
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    out = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()["output"]
    assert out == {"draft": "RECOVERED", "facts": "tool-says-hi"} and len(stack.net.llm) == 2  # one failed attempt, one good one
    assert [t for t, _, _ in await events(engine, rid)][-1] == "run.completed"
    assert await reserved(engine, rid) == 0


async def test_egress_policy_blocks_a_provider_host_that_is_not_allow_listed(client, issuer, world, cfg, stack, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(text("update llm_configurations set base_url = 'https://evil.example/v1' where id = :c"), {"c": cfg})
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await stack.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.egress_denied") and stack.net.llm == []


# -- ProviderClients ------------------------------------------------------------------------------------------------------
async def spec_for(engine, world, cfg_id, client, issuer):
    wid, aid = await active_workflow(client, issuer, world, cfg_id)
    async with engine.connect() as c:
        return await load_agent_spec(c, uuid.UUID(P(world)), uuid.UUID(aid))


async def test_unsupported_missing_or_unreadable_provider_config_fails_closed_with_a_code(
    client, issuer, world, cfg, stack, engine
):
    spec = await spec_for(engine, world, cfg, client, issuer)
    state = RunFailureState()
    pc = ProviderClients(engine, stack.cipher, stack.net.egress(), request_timeout=3)
    async with engine.begin() as c:
        await c.execute(text("update llm_configurations set provider = 'foundry' where id = :c"), {"c": cfg})  # no MAF builder
    with pytest.raises(DomainError) as e:
        await pc.prepare([spec], state)
    assert e.value.failure_code == "llm.provider_unsupported"
    async with engine.begin() as c:
        await c.execute(text("update llm_configurations set provider = 'openai_compatible' where id = :c"), {"c": cfg})
    await drop_stored_key(engine, cfg)
    with pytest.raises(DomainError) as e:
        await pc.prepare([spec], state)
    assert e.value.failure_code == "llm.secret_unavailable"


async def test_configured_header_prefix_and_extra_headers_are_honoured_and_clients_are_shared(
    client, issuer, world, cfg, stack, engine
):
    spec = await spec_for(engine, world, cfg, client, issuer)
    async with engine.begin() as c:
        await c.execute(
            text(
                "update llm_configurations set provider='azure_openai', api_key_header='api-key', api_key_prefix='', "
                "additional_headers = cast(:h as jsonb) where id = :c"
            ),
            {"c": cfg, "h": '{"x-tenant": "acme"}'},
        )
    pc = ProviderClients(engine, stack.cipher, stack.net.egress(), request_timeout=3)
    lookup = await pc.prepare([spec, spec], RunFailureState())
    assert lookup(spec) is lookup(spec)
    from agent_framework import Agent

    await Agent(client=lookup(spec), instructions="x").run("hi")
    h = stack.net.llm[0].headers
    assert h["api-key"] == KEY and h["x-tenant"] == "acme" and "authorization" not in h
