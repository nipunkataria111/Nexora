"""Ollama end to end through the API: keyless/keyed configurations, live discovery (/api/tags, /api/show), discovered context capacity, default
and per-agent runtime limits, and what agent authors may read."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from nexus.api.main import create_app
from nexus.infrastructure.egress import EgressPolicy
from tests.api.conftest import LLM_HOST, settings
from tests.api.test_llm_configurations import cleanup  # noqa: F401  (autouse: removes tst-llm-* configurations)
from tests.api.test_tools_api import H as PH
from tests.api.test_tools_api import P, mk_tool

ORIGIN = "http://ollama.internal:11434"
URL = "/api/v1/admin/llm-configurations"
KEY = "proxy-token-ABCDEFGHIJ-123456"


def H(issuer, world, who="sysadm"):
    return {"Authorization": f"Bearer {issuer.token(world.subs[who])}"}


def tag(model, ctx=None, caps=None, family="llama"):
    details = {"family": family, "parameter_size": "8B", "quantization_level": "Q4_K_M"}
    if ctx:
        details["context_length"] = ctx
    m = {"name": model, "model": model, "size": 4_000_000_000, "details": details}
    if caps is not None:
        m["capabilities"] = caps
    return m


class FakeOllama:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.tags = [tag("qwen2.5:3b", 32768, ["completion", "tools"]), tag("llama3.1:8b"), tag("tiny:1b", 2048, ["completion"])]
        self.show = {
            "llama3.1:8b": {
                "model_info": {"general.architecture": "llama", "llama.context_length": 131072},
                "capabilities": ["completion", "tools"],
            }
        }
        self.tags_status, self.tags_body = 200, None

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.path == "/api/tags":
            return httpx.Response(self.tags_status, content=self.tags_body or json.dumps({"models": self.tags}).encode())
        if req.url.path == "/api/show":
            doc = self.show.get(json.loads(req.content)["model"])
            return httpx.Response(200, json=doc) if doc else httpx.Response(404, json={"error": "not found"})
        return httpx.Response(404)

    def paths(self):
        return [r.url.path for r in self.requests]


@pytest.fixture
def srv():
    return FakeOllama()


@pytest.fixture
async def client(engine, issuer, secret_store, srv):
    async def resolver(host, port):
        return {"ollama.internal": ["10.0.4.12"]}.get(host, ["93.184.216.34"])

    egress = EgressPolicy(
        allowed_hosts=[LLM_HOST],
        resolver=resolver,
        max_response_bytes=100_000,
        connect_timeout=1,
        total_timeout=3,
        transport=httpx.MockTransport(srv.handle),
        private_origins=ORIGIN,
    )
    app = create_app(settings(), engine=engine, key_provider=issuer, secret_store=secret_store, egress=egress)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def mk(client, issuer, world, **kw):
    body = {"name": f"tst-llm-{uuid.uuid4().hex[:8]}", "provider": "ollama", "baseUrl": ORIGIN, **kw}
    r = await client.post(URL, json=body, headers=H(issuer, world))
    assert r.status_code == 201, r.text
    return r.json()


def options_url(world):
    return f"/api/v1/projects/{P(world)}/llm-options"


async def models(client, issuer, world, cid):
    r = await client.get(f"{options_url(world)}/{cid}/models", headers=PH(issuer, world, "builder"))
    assert r.status_code == 200, r.text
    return {m["modelId"]: m for m in r.json()}


async def context(client, issuer, world, cid, model):
    return await client.get(
        f"{options_url(world)}/{cid}/model-context", params={"modelId": model}, headers=PH(issuer, world, "builder")
    )


def agents_url(world):
    return f"/api/v1/projects/{P(world)}/agents"


def agent_body(cid, **kw):
    return {"name": f"tst-agent-{uuid.uuid4().hex[:6]}", "llmConfigurationId": cid, "modelId": "qwen2.5:3b", **kw}


async def create(client, issuer, world, cid, **kw):
    r = await client.post(agents_url(world), json=agent_body(cid, **kw), headers=PH(issuer, world, "quinn"))
    assert r.status_code == 201, r.text
    return r.json()


async def patch(client, issuer, world, agent, **changes):
    url = f"{agents_url(world)}/{agent['id']}"
    etag = (await client.get(url, headers=PH(issuer, world, "quinn"))).headers["etag"]
    headers = {**PH(issuer, world, "quinn"), "If-Match": etag}
    return await client.patch(url, json=changes, headers=headers)


# -- configuration and authentication ----------------------------------------------------------------------------------
async def test_keyless_ollama_configuration_stores_no_credential_at_all(client, issuer, world, engine, srv):
    j = await mk(client, issuer, world)
    assert j["secretConfigured"] is False and j["apiKeyHint"] is None and j["authMode"] == "optional"
    assert j["providerDisplayName"] == "Ollama" and j["baseUrl"] == ORIGIN
    async with engine.connect() as c:
        ref = (await c.execute(text("select secret_ref_id from llm_configurations where id=:i"), {"i": j["id"]})).scalar_one()
    assert ref is None  # no fake/placeholder secret row
    t = (await client.post(f"{URL}/{j['id']}/test", headers=H(issuer, world))).json()
    assert t["ok"] is True and t["modelCount"] == 3 and t["reason"] is None
    assert "authorization" not in srv.requests[-1].headers and srv.requests[-1].url.path == "/api/tags"
    assert (await client.delete(f"{URL}/{j['id']}", headers=H(issuer, world))).status_code == 204


async def test_optional_key_is_encrypted_sent_as_bearer_and_can_be_removed_again(client, issuer, world, engine, srv):
    j = await mk(client, issuer, world, apiKey=KEY)
    assert j["secretConfigured"] is True and KEY not in json.dumps(j)
    await client.post(f"{URL}/{j['id']}/test", headers=H(issuer, world))
    assert srv.requests[-1].headers["authorization"] == f"Bearer {KEY}"
    r = await client.patch(f"{URL}/{j['id']}", json={"apiKey": None}, headers={**H(issuer, world), "If-Match": '"1"'})
    assert r.status_code == 200 and r.json()["secretConfigured"] is False
    async with engine.connect() as c:
        assert (await c.execute(text("select count(*) from secret_refs where name = :n"), {"n": f"llm-{j['id']}"})).scalar() == 0
    await client.post(f"{URL}/{j['id']}/test", headers=H(issuer, world))
    assert "authorization" not in srv.requests[-1].headers
    r = await client.patch(f"{URL}/{j['id']}", json={"apiKey": KEY}, headers={**H(issuer, world), "If-Match": '"2"'})
    assert r.status_code == 200 and r.json()["secretConfigured"] is True  # a keyless configuration gets a key


async def test_keyed_providers_still_require_a_key_and_cannot_lose_it(client, issuer, world):
    base = {"name": f"tst-llm-{uuid.uuid4().hex[:8]}", "baseUrl": f"https://{LLM_HOST}"}
    for provider in ("anthropic", "openai_compatible"):
        r = await client.post(URL, json={**base, "provider": provider}, headers=H(issuer, world))
        assert r.status_code == 422 and "apiKey is required" in r.text
    r = await client.post(URL, json={**base, "provider": "anthropic", "apiKey": KEY}, headers=H(issuer, world))
    assert r.status_code == 201
    p = await client.patch(f"{URL}/{r.json()['id']}", json={"apiKey": None}, headers={**H(issuer, world), "If-Match": '"1"'})
    assert p.status_code == 422 and "cannot be removed" in p.text
    assert (
        await client.post(URL, json={**base, "provider": "gemini", "apiKey": KEY}, headers=H(issuer, world))
    ).status_code == 422


@pytest.mark.parametrize(
    "base_url,reason",
    [
        ("http://ollama.internal:11435", "egress.denied"),  # another port: not the listed origin
        ("http://10.9.9.9:11434", "egress.denied"),
        ("http://169.254.169.254:11434", "egress.denied"),
        ("http://ollama.internal:11434/api", "validation.failed"),
    ],
)
async def test_unlisted_or_malformed_ollama_endpoints_are_refused_and_nothing_is_stored(client, issuer, world, base_url, reason):
    r = await client.post(
        URL, json={"name": f"tst-llm-{uuid.uuid4().hex[:8]}", "provider": "ollama", "baseUrl": base_url}, headers=H(issuer, world)
    )
    assert r.status_code == 422 and r.json()["code"] == reason


async def test_request_timeout_is_capped_by_the_operator_ceiling(client, issuer, world):
    assert (await mk(client, issuer, world, requestTimeoutSeconds=3))["requestTimeoutSeconds"] == 3
    body = {"name": f"tst-llm-{uuid.uuid4().hex[:8]}", "provider": "ollama", "baseUrl": ORIGIN, "requestTimeoutSeconds": 4}
    r = await client.post(URL, json=body, headers=H(issuer, world))  # test egress total = 3s, no ceiling configured
    assert r.status_code == 422 and "EGRESS_MODEL_TIMEOUT_CEILING_SECONDS" in r.text


# -- discovery ---------------------------------------------------------------------------------------------------------
async def test_capacity_is_discovered_per_model_and_asks_show_only_when_needed(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    listed = await models(client, issuer, world, cid)
    assert {k: v["contextTokens"] for k, v in listed.items()} == {"llama3.1:8b": None, "qwen2.5:3b": 32768, "tiny:1b": 2048}
    assert srv.paths() == ["/api/tags"]
    srv.requests.clear()
    r = await context(client, issuer, world, cid, "llama3.1:8b")  # the listing lacks it: /api/show has it
    assert r.json() == {"contextTokens": 131072, "maxOutputTokens": 16000} and srv.paths() == ["/api/tags", "/api/show"]
    assert (await context(client, issuer, world, cid, "tiny:1b")).json() == {"contextTokens": 2048, "maxOutputTokens": 512}
    srv.show = {}
    assert (await context(client, issuer, world, cid, "llama3.1:8b")).json()["contextTokens"] is None  # never guessed
    srv.tags_status, srv.tags_body = 500, b"SECRET-STACKTRACE"
    r = await context(client, issuer, world, cid, "qwen2.5:3b")
    assert r.status_code == 502 and "SECRET" not in r.text


async def test_agent_authors_read_the_models_without_admin_rights_or_secrets(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    h = PH(issuer, world, "builder")  # project_builder in A: no system llm_configuration:read
    assert (await client.get(URL, headers=h)).status_code == 403
    mine = next(o for o in (await client.get(options_url(world), headers=h)).json() if o["id"] == cid)
    assert mine["provider"] == "ollama" and mine["endpointHost"] == "ollama.internal:11434" and mine["requiresContextBudget"]
    assert not {"baseUrl", "apiKeyHeader", "secretConfigured", "additionalHeaders"} & set(mine)
    assert set((await models(client, issuer, world, cid))["qwen2.5:3b"]) == {"modelId", "displayName", "contextTokens"}
    assert (await client.get(options_url(world), headers=PH(issuer, world, "bob"))).status_code == 404


# -- new agents: discovered budget and default limits ------------------------------------------------------------------
async def test_an_agent_created_with_only_a_model_gets_the_capacity_and_the_default_limits(client, issuer, world, srv, engine):
    cid = (await mk(client, issuer, world))["id"]
    a = await create(client, issuer, world, cid, modelId="llama3.1:8b")
    expected = {
        "contextTokens": 131072,
        "maxOutputTokens": 16000,
        "maxTokens": 600000,
        "maxTurns": 20,
        "maxToolCalls": 20,
    }
    assert {k: a[k] for k in expected} == expected
    assert float(a["maxCost"]) == 5 and float(a["temperature"]) == 0.2 and "top_p" not in a["generationOptions"]
    assert a["runtime"]["modelContextTokens"] == 131072 and a["warnings"] == []
    async with engine.connect() as c:  # saved, not merely reported
        row = await c.execute(
            text("select context_tokens, model_context_tokens, max_tokens from agents where id = :a"), {"a": a["id"]}
        )
        assert tuple(row.one()) == (131072, 131072, 600000)


async def test_two_agents_keep_their_own_models_and_limits(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    a = await create(client, issuer, world, cid, contextTokens=16000, maxOutputTokens=2000, maxTurns=3)
    b = await create(client, issuer, world, cid, modelId="tiny:1b", generationOptions={"top_p": 0.9})
    assert (a["contextTokens"], a["maxOutputTokens"], a["maxTurns"], a["runtime"]["modelContextTokens"]) == (
        16000,
        2000,
        3,
        32768,
    )
    assert (b["contextTokens"], b["maxOutputTokens"], b["runtime"]["topP"]) == (2048, 512, 0.9)


# -- existing agents, validation and model changes ---------------------------------------------------------------------
async def test_an_edit_keeps_configured_values_and_a_model_change_brings_its_capacity(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    a = await create(client, issuer, world, cid, contextTokens=8000, maxOutputTokens=1000, maxTurns=3, temperature="0.9")
    srv.requests.clear()
    r = await patch(client, issuer, world, a, description="still the same limits")
    assert r.status_code == 200, r.text
    a = r.json()
    assert (a["contextTokens"], a["maxOutputTokens"], a["maxTurns"], float(a["temperature"])) == (8000, 1000, 3, 0.9)
    assert srv.paths() == []  # nothing about the model changed: the provider isn't asked

    r = await patch(client, issuer, world, a, modelId="llama3.1:8b")
    assert r.status_code == 200, r.text
    a = r.json()
    assert (a["contextTokens"], a["runtime"]["modelContextTokens"], a["maxTurns"]) == (131072, 131072, 3)

    r = await patch(client, issuer, world, a, contextTokens=64000)
    assert r.status_code == 200 and r.json()["contextTokens"] == 64000
    r = await patch(client, issuer, world, r.json(), contextTokens=131073)
    assert r.status_code == 422 and "context_tokens exceeds" in r.text  # refused, never silently clamped


@pytest.mark.parametrize(
    "override,words",
    [
        ({"contextTokens": 64000}, "context_tokens exceeds"),  # above the model capacity (32768)
        ({"contextTokens": 1000, "maxOutputTokens": 1000}, "below the agent's context budget"),
        ({"generationOptions": {"num_ctx": 99999}}, "num_ctx"),
        ({"modelId": "not-installed"}, "not offered"),
    ],
)
async def test_agent_settings_are_validated_against_the_model(client, issuer, world, srv, override, words):
    cid = (await mk(client, issuer, world))["id"]
    r = await client.post(agents_url(world), json=agent_body(cid, **override), headers=PH(issuer, world, "quinn"))
    assert r.status_code == 422 and words in r.text, r.text


async def test_an_unknown_capacity_needs_a_budget_from_the_author(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    srv.show = {}
    body = agent_body(cid, modelId="llama3.1:8b")
    r = await client.post(agents_url(world), json=body, headers=PH(issuer, world, "quinn"))
    assert r.status_code == 422 and "could not be discovered" in r.text
    a = await create(client, issuer, world, cid, modelId="llama3.1:8b", contextTokens=4096, maxOutputTokens=1000)
    assert a["contextTokens"] == 4096 and a["runtime"]["modelContextTokens"] is None
    assert any("unverified" in w for w in a["warnings"])


async def test_models_without_tool_calling_information_can_take_mapped_tools(client, issuer, world, srv):
    cid = (await mk(client, issuer, world))["id"]
    a = await create(client, issuer, world, cid, modelId="tiny:1b")
    tid = (await mk_tool(client, issuer, world)).json()["id"]
    r = await client.put(f"{agents_url(world)}/{a['id']}/tools/{tid}", headers=PH(issuer, world, "quinn"))
    assert r.status_code == 204, r.text
