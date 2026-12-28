"""Spike S-9 as an executable test: Anthropic through the SAME governed path as every other provider (worker + ProviderClients +
egress-pinned transport + real MAF AnthropicClient), against a fake Anthropic Messages API at the network edge."""

import json

import httpx
import pytest
from sqlalchemy import text

from tests.api.test_provider_e2e import KEY, LLM, _name, drop_stored_key, stack  # noqa: F401
from tests.api.test_runs_api import RUNS, active_workflow, cfg, submit  # noqa: F401
from tests.api.test_tools_api import H, P
from tests.api.test_worker_e2e import events, reserved, run_row, tool_workflow


def message(text_="CLAUDE-SAYS-HI", tool_use=None, usage=(11, 4), stop=None):
    content = (
        [{"type": "tool_use", "id": "toolu_1", "name": tool_use, "input": {}}] if tool_use else [{"type": "text", "text": text_}]
    )
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "m1",
        "content": content,
        "stop_reason": stop or ("tool_use" if tool_use else "end_turn"),
        "stop_sequence": None,
        "usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
    }


@pytest.fixture
async def anth(engine, cfg, stack):  # noqa: F811
    async with engine.begin() as c:
        await c.execute(
            text("update llm_configurations set provider='anthropic', base_url=:u where id=:c"), {"u": f"https://{LLM}", "c": cfg}
        )
    stack.net.llm_responder = lambda req: httpx.Response(200, json=message())
    return stack


async def test_full_run_over_the_messages_api(client, issuer, world, cfg, anth, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    got = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()
    assert got["output"] == {"out": "CLAUDE-SAYS-HI"}
    assert (
        got["usage"]["tokens"] == 15 and got["usage"]["turns"] == 1 and got["usage"]["usageIncomplete"] is False
    )  # provider usage
    req = anth.net.llm[0]
    assert req.url.path == "/v1/messages" and req.method == "POST"
    h = req.headers
    assert h["x-api-key"] == KEY and h["anthropic-version"] == "2023-06-01"  # the CONFIGURED credential and version
    assert "authorization" not in h and "api-key" not in h  # the SDK's own credential never leaves
    assert "managed-by-transport" not in str(dict(h))
    body = json.loads(req.content)
    assert body["model"] == "m1" and body["max_tokens"] == 1000  # resolved config reaches the provider
    # S-9 FINDING (N-44): MAF's Anthropic client drops sampling options for EVERY model, so the agent's configured temperature is
    # NOT sent. Pinned here so a change in the library is noticed instead of silently altering behaviour.
    assert not {"temperature", "top_p", "top_k"} & set(body)
    assert body["messages"][0]["role"] == "user" and "stream" not in body or body.get("stream") is False
    assert KEY not in req.content.decode()  # the key is a header, never in the body
    assert KEY not in json.dumps(await events(engine, rid), default=str)
    assert await reserved(engine, rid) == 0


async def test_tool_use_round_trip(client, issuer, world, cfg, anth, engine):
    wid, aid = await tool_workflow(client, issuer, world, cfg)
    async with engine.connect() as c:
        tool = (await c.execute(text("select id from tools where project_id=:p"), {"p": P(world)})).scalar_one()
    assert (
        await client.put(f"/api/v1/projects/{P(world)}/agents/{aid}/tools/{tool}", headers=H(issuer, world, "quinn"))
    ).status_code == 204
    name = await _name(engine, tool)
    seq = iter([message(tool_use=name), message("FINAL")])
    anth.net.llm_responder = lambda req: httpx.Response(200, json=next(seq))
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    first, second = (json.loads(r.content) for r in anth.net.llm[:2])
    assert any(t["name"] == name for t in first["tools"])  # the tool was offered in Anthropic's shape
    results = [
        b for m in second["messages"] if isinstance(m["content"], list) for b in m["content"] if b.get("type") == "tool_result"
    ]
    assert (
        results and results[0]["tool_use_id"] == "toolu_1" and "tool-says-hi" in str(results[0]["content"])
    )  # and its result fed back
    assert len(anth.net.tools) == 2


async def test_missing_usage_is_flagged_incomplete_never_silently_free(client, issuer, world, cfg, anth, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    bad = message()
    bad["usage"] = {}  # a provider that omits usage
    anth.net.llm_responder = lambda req: httpx.Response(200, json=bad)
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    status, code = (await run_row(engine, rid))[:2]
    got = (await client.get(f"{RUNS(world)}/{rid}", headers=H(issuer, world, "quinn"))).json()
    assert (status, code) == ("completed", None)
    assert got["usage"]["usageIncomplete"] is True and got["usage"]["tokens"] == 0  # flagged as a lower bound, never as exact
    assert await reserved(engine, rid) == 0


@pytest.mark.parametrize(
    "status,code",
    [
        (400, "llm.bad_request"),
        (401, "llm.auth_failed"),
        (403, "llm.auth_failed"),
        (404, "llm.not_found"),
        (429, "llm.rate_limited"),
        (500, "llm.upstream_error"),
        (529, "llm.upstream_error"),
    ],
)
async def test_provider_failures_map_to_stable_codes_without_leaking_detail(
    client, issuer, world, cfg, anth, engine, status, code
):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    anth.net.llm_responder = lambda req: httpx.Response(
        status, json={"type": "error", "error": {"type": "x", "message": "UPSTREAM-SECRET-DETAIL"}}
    )
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", code) and len(anth.net.llm) == 1  # exactly one attempt: no SDK retries
    async with engine.connect() as c:
        dump = (await c.execute(text("select coalesce(failure_detail,'') from runs where id=:i"), {"i": rid})).scalar_one() + str(
            await events(engine, rid)
        )
    assert "UPSTREAM-SECRET-DETAIL" not in dump and KEY not in dump
    assert await reserved(engine, rid) == 0


async def test_the_egress_allow_list_applies_to_anthropic_too(client, issuer, world, cfg, anth, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(text("update llm_configurations set base_url = 'https://evil.example' where id = :c"), {"c": cfg})
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.egress_denied") and anth.net.llm == []


async def test_a_custom_key_header_and_extra_headers_are_honoured(client, issuer, world, cfg, anth, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(
            text(
                "update llm_configurations set api_key_header='x-api-key', api_key_prefix='', additional_headers=cast(:h as jsonb) where id=:c"
            ),
            {"c": cfg, "h": '{"x-tenant": "acme"}'},
        )
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("completed", None)
    assert anth.net.llm[0].headers["x-tenant"] == "acme" and anth.net.llm[0].headers["anthropic-version"] == "2023-06-01"


async def test_a_missing_provider_key_fails_the_run_safely_with_a_clear_code_and_calls_nothing(
    client, issuer, world, cfg, anth, engine
):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    await drop_stored_key(engine, cfg)  # the configuration no longer has a stored (encrypted) key
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.secret_unavailable")
    assert anth.net.llm == [] and await reserved(engine, rid) == 0


async def test_a_deleted_or_unsupported_provider_configuration_fails_safely(client, issuer, world, cfg, anth, engine):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    async with engine.begin() as c:
        await c.execute(
            text("update llm_configurations set provider = 'foundry' where id = :c"), {"c": cfg}
        )  # allowed by the DB, no MAF builder
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.provider_unsupported") and anth.net.llm == []


async def test_provider_error_text_never_reaches_the_run_events_failure_detail_or_logs(
    client, issuer, world, cfg, anth, engine, capsys
):
    wid, _ = await active_workflow(client, issuer, world, cfg)
    anth.net.llm_responder = lambda req: httpx.Response(
        529, json={"type": "error", "error": {"type": "overloaded_error", "message": "UPSTREAM-SECRET-DETAIL sk-ant-LEAK"}}
    )
    rid = (await submit(client, issuer, world, wid)).json()["id"]
    await anth.worker().run_once()
    assert (await run_row(engine, rid))[:2] == ("failed", "llm.upstream_error")
    async with engine.connect() as c:
        everything = str((await c.execute(text("select row_to_json(r)::text from runs r where id=:i"), {"i": rid})).scalar_one())
        everything += str((await c.execute(text("select data::text from run_events where run_id=:i"), {"i": rid})).all())
        everything += str(
            (
                await c.execute(
                    text("select details::text from audit_logs where target_id=:i or details->>'run_id'=:i"), {"i": rid}
                )
            ).all()
        )
    logs = capsys.readouterr()
    for blob in (everything, logs.out, logs.err):
        assert "UPSTREAM-SECRET-DETAIL" not in blob and "sk-ant-LEAK" not in blob and KEY not in blob
