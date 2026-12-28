"""The real-API validation tool (`nexus validate-anthropic`), run here ONLY against a fake Anthropic server. These tests prove the tool
passes against a correct server, FAILS against each way a server can be wrong, never prints a secret, and never touches the network
without confirmation. (tests/conftest.py additionally blocks all non-loopback network access for the whole suite.)"""

import asyncio
import json
import re

import httpx
import pytest
from pydantic import SecretStr

from nexus import cli
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf import anthropic_probe as ap

HOST = "api.anthropic.example"
GOOD_KEY, GOOD_MODEL = "sk-ant-GOOD-TEST-KEY-123", "claude-test-model"
UPSTREAM_SECRET = "UPSTREAM-SECRET-DETAIL"


def sse(*events):
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


def text_events(words, usage=(11, 4)):
    ev = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "m",
                    "type": "message",
                    "role": "assistant",
                    "model": GOOD_MODEL,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": usage[0], "output_tokens": 1},
                },
            },
        ),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ]
    ev += [
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": w}})
        for w in words
    ]
    ev += [
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": usage[1]},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return sse(*ev)


def message(content, stop="end_turn", usage=(11, 4)):
    return {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": GOOD_MODEL,
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": usage[0], "output_tokens": usage[1]} if usage else {},
    }


class FakeAnthropic:
    """A faithful-enough Messages API. `defects` switches individual behaviours to the WRONG ones."""

    def __init__(self, **defects):
        self.defects, self.requests = defects, []

    async def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        d = self.defects
        if req.url.path == "/v1/models":
            if d.get("models_400"):
                return httpx.Response(
                    400, json={"type": "error", "error": {"type": "invalid_request_error", "message": UPSTREAM_SECRET}}
                )
            ids = [] if d.get("model_not_listed") else [GOOD_MODEL, "other-model"]
            return httpx.Response(
                200,
                json={"data": [{"id": i, "display_name": i, "type": "model"} for i in ids], "has_more": bool(d.get("has_more"))},
            )
        body = json.loads(req.content)
        await asyncio.sleep(0 if d.get("instant") else 0.15)  # real APIs are never instant (the timeout check relies on it)
        if req.headers.get("x-api-key") != GOOD_KEY and not d.get("accept_any_key"):
            return httpx.Response(
                401,
                json={
                    "type": "error",
                    "error": {"type": "authentication_error", "message": f"invalid x-api-key {UPSTREAM_SECRET}"},
                },
            )
        if body["model"] != GOOD_MODEL:
            return httpx.Response(
                404, json={"type": "error", "error": {"type": "not_found_error", "message": f"model {UPSTREAM_SECRET}"}}
            )
        if body["max_tokens"] > 1_000_000 and not d.get("accept_huge_max_tokens"):
            return httpx.Response(
                400, json={"type": "error", "error": {"type": "invalid_request_error", "message": UPSTREAM_SECRET}}
            )
        if d.get("always_500"):
            return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": UPSTREAM_SECRET}})
        prompt = json.dumps(body["messages"])
        if body.get("stream"):
            if "LONG" in prompt and not d.get("stream_ends_at_once"):
                await asyncio.sleep(30)  # a long generation: only cancellation ends it
            return httpx.Response(
                200, content=text_events(["one ", "two ", "three"]), headers={"content-type": "text/event-stream"}
            )
        has_result = '"tool_result"' in prompt
        if body.get("tools") and not has_result and not d.get("never_calls_tools"):
            return httpx.Response(
                200,
                json=message(
                    [{"type": "tool_use", "id": "toolu_1", "name": "add_numbers", "input": {"a": 17, "b": 25}}], "tool_use"
                ),
            )
        usage = None if d.get("no_usage") else (11, 4)
        return httpx.Response(200, json=message([{"type": "text", "text": "42" if has_result else "pong"}], usage=usage))


def make_probe(fake: FakeAnthropic, *, key=GOOD_KEY, model=GOOD_MODEL):
    def egress_factory(total):
        async def public(h, p):
            return ["93.184.216.34"]

        return EgressPolicy(
            allowed_hosts=[HOST],
            resolver=public,
            max_response_bytes=200_000,
            connect_timeout=1,
            total_timeout=total or 10,
            transport=httpx.MockTransport(fake.handle),
        )

    cfg = ap.ProbeSettings(anthropic_api_key=SecretStr(key), anthropic_model_id=model, anthropic_base_url=f"https://{HOST}")
    return ap.Probe(cfg, egress_factory, timeout=10), cfg, egress_factory


def by_name(results):
    return {r.name: r for r in results}


# -------------------------------------------------------------------------------------------- a correct server: everything passes
async def test_every_check_passes_against_a_correct_server_and_the_untestable_ones_are_reported_as_such():
    fake = FakeAnthropic()
    probe, _, _ = make_probe(fake)
    results = await ap.run_all(probe)
    assert [r.status for r in results if r.status == "FAIL"] == [], [r.line() for r in results if r.status == "FAIL"]
    passed = [r.name for r in results if r.status == "PASS"]
    assert len(passed) == 10 and {r.name for r in results if r.status == "SKIP"} == {
        "HTTP 403 permission",
        "HTTP 429 rate limit",
        "HTTP 500 server error",
        "HTTP 529 overloaded",
    }
    assert ap.summarise(results) == ("10 passed, 0 failed, 4 not testable", 0)
    # what actually went over the wire
    models = [r for r in fake.requests if r.url.path == "/v1/models"]
    assert (
        models and models[0].url.query == b"limit=1000" and models[0].headers["x-api-key"] == GOOD_KEY
    )  # the page size is requested
    posts = [r for r in fake.requests if r.method == "POST"]
    assert all(r.headers["anthropic-version"] == "2023-06-01" and r.url.path == "/v1/messages" for r in posts)
    assert all(GOOD_KEY not in r.content.decode() for r in fake.requests)  # the key is only ever a header
    assert all("authorization" not in r.headers and "managed-by-transport" not in str(dict(r.headers)) for r in fake.requests)


async def test_no_output_line_ever_contains_a_secret_or_provider_text():
    probe, _, _ = make_probe(FakeAnthropic())
    out = "\n".join(r.line() for r in await ap.run_all(probe))
    for forbidden in (GOOD_KEY, ap.INVALID_KEY, UPSTREAM_SECRET, "managed-by-transport", "pong", "toolu_1"):
        assert forbidden not in out, forbidden


# ------------------------------------------------------------------------------- each way a server can be wrong FAILS its check
@pytest.mark.parametrize(
    "defect,failing",
    [
        ({"no_usage": True}, "text generation + usage"),
        ({"never_calls_tools": True}, "tool round trip"),
        ({"accept_any_key": True}, "401 invalid key"),
        ({"accept_huge_max_tokens": True}, "400 invalid request"),
        ({"model_not_listed": True}, "model listing"),
        ({"has_more": True}, "model listing"),
        ({"models_400": True}, "model listing"),
        ({"stream_ends_at_once": True}, "cancellation"),
    ],
)
async def test_a_wrong_server_makes_exactly_the_matching_check_fail(defect, failing):
    results = by_name(await ap.run_all(make_probe(FakeAnthropic(**defect))[0]))
    assert results[failing].status == "FAIL", results[failing].line()
    others = [n for n, r in results.items() if r.status == "FAIL" and n != failing]
    assert not others or defect == {"accept_any_key": True}, (
        others
    )  # (accepting any key also makes the unknown-model path differ)
    assert ap.summarise(list(results.values()))[1] == 1  # and the exit code says so


async def test_a_server_that_errors_everywhere_fails_cleanly_with_codes_and_no_crash_or_leak():
    results = await ap.run_all(make_probe(FakeAnthropic(always_500=True))[0])
    by = by_name(results)
    assert by["text generation + usage"].status == "FAIL" and "llm.upstream_error" in by["text generation + usage"].detail
    assert all("crashed" not in r.detail for r in results)
    assert UPSTREAM_SECRET not in "\n".join(r.line() for r in results)


async def test_a_wrong_key_for_everything_is_reported_as_failures_not_exceptions():
    results = await ap.run_all(make_probe(FakeAnthropic(), key="sk-ant-WRONG")[0])
    by = by_name(results)
    assert by["text generation + usage"].status == "FAIL" and "llm.auth_failed" in by["text generation + usage"].detail
    assert by["401 invalid key"].status == "PASS" and "sk-ant-WRONG" not in "\n".join(r.line() for r in results)


async def test_a_crashing_check_is_reported_and_does_not_hide_the_others():
    probe, _, _ = make_probe(FakeAnthropic())

    async def boom():
        raise RuntimeError(f"{UPSTREAM_SECRET} {GOOD_KEY}")

    probe.text_and_usage = boom  # type: ignore[method-assign]
    results = await ap.run_all(probe)
    crashed = [r for r in results if "crashed" in r.detail]
    assert (
        len(crashed) == 1 and crashed[0].detail == "the check itself crashed (RuntimeError)"
    )  # the type only, never the message
    assert GOOD_KEY not in crashed[0].line() and UPSTREAM_SECRET not in crashed[0].line()
    assert sum(r.status == "PASS" for r in results) == 9


async def test_only_selects_checks_and_skips_the_not_testable_list():
    results = await ap.run_all(make_probe(FakeAnthropic())[0], only=["text_and_usage"])
    assert [r.name for r in results] == ["text generation + usage"]


# ------------------------------------------------------------------------------------------------------------ configuration
def cfg_with(**kw):
    base = {"anthropic_api_key": SecretStr("sk-ant-x"), "anthropic_model_id": "m", "anthropic_base_url": f"https://{HOST}"}
    return ap.ProbeSettings(**{**base, **kw})


@pytest.mark.parametrize(
    "kw,fragment",
    [
        ({"anthropic_api_key": None}, "has no API key"),
        ({"anthropic_api_key": SecretStr("")}, "has no API key"),
        ({"anthropic_api_key": SecretStr("  ")}, "has no API key"),
        ({"anthropic_api_key": SecretStr("changeme")}, "has no API key"),
        ({"anthropic_model_id": ""}, "--model is empty"),
        ({"anthropic_model_id": "   "}, "--model is empty"),
        ({"anthropic_base_url": "http://api.anthropic.com"}, "https://"),
        ({"anthropic_base_url": f"https://{HOST}/v1"}, "without /v1"),
        ({"anthropic_base_url": f"https://{HOST}/v1/"}, "without /v1"),
        ({"anthropic_base_url": "https://not-allowed.example"}, "EGRESS_ALLOWED_HOSTS"),
    ],
)
def test_configuration_problems_are_clear_and_never_echo_a_secret(kw, fragment):
    make = make_probe(FakeAnthropic())[2]
    problems = ap.config_problems(cfg_with(**kw), make)
    assert any(fragment in p for p in problems), problems
    assert all("sk-ant" not in p for p in problems)


def test_a_complete_configuration_has_no_problems():
    assert ap.config_problems(cfg_with(), make_probe(FakeAnthropic())[2]) == []


def test_the_module_never_prints_directly():
    import pathlib

    src = pathlib.Path(ap.__file__).read_text()
    assert not re.search(r"(?<![\w.])print\(", src)  # all output goes through the CLI's `out`


# ------------------------------------------------------------------------------------------------------- the CLI entry point
@pytest.fixture
def dotenv(tmp_path, monkeypatch):
    def write(**extra):
        lines = [
            "DATABASE_HOST=localhost",
            "DATABASE_PORT=5432",
            "DATABASE_NAME=n",
            "DATABASE_USER=u",
            "DATABASE_PASSWORD=p",
            "ENVIRONMENT=local",
        ]
        lines += [f"{k}={v}" for k, v in extra.items()]
        (tmp_path / ".env").write_text("\n".join(lines) + "\n")
        monkeypatch.chdir(tmp_path)
        from nexus.core.config import get_settings

        get_settings.cache_clear()

    yield write
    from nexus.core.config import get_settings

    get_settings.cache_clear()


def run_cli(**kw):
    lines: list[str] = []
    code = cli.validate_anthropic(
        llm_config=kw.get("llm_config", "my-anthropic"),
        model=kw.get("model", ""),
        check_config=kw.get("check_config", False),
        confirm=kw.get("confirm", False),
        only=kw.get("only"),
        out=lines.append,
    )
    return code, "\n".join(lines)


@pytest.fixture
def stored(monkeypatch):
    """Stands in for the DATABASE lookup only: what an administrator stored through the LLM Configuration API."""

    def configure(key=None, base_url="https://api.anthropic.com", problems=()):
        async def load(settings, ref, model):
            if problems:
                return None, list(problems)
            return ap.ProbeSettings(
                anthropic_api_key=SecretStr(key) if key is not None else None,
                anthropic_model_id=model,
                anthropic_base_url=base_url,
            ), []

        monkeypatch.setattr(ap, "load_probe_settings", load)

    return configure


def test_cli_with_no_stored_key_stops_before_any_network_and_points_at_the_api(dotenv, stored):
    dotenv(EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    stored(key="")
    code, out = run_cli(confirm=True, model="m")
    assert code == 2 and "has no API key" in out and "LLM Configuration API" in out


def test_cli_reports_every_configuration_problem_at_once(dotenv, stored):
    dotenv()
    stored(key=None)
    code, out = run_cli(confirm=True)
    assert code == 2 and "has no API key" in out and "--model is empty" in out and "EGRESS_ALLOWED_HOSTS" in out


def test_cli_reports_a_missing_or_wrong_configuration_without_touching_the_network(dotenv, stored):
    dotenv(EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    stored(problems=["no LLM configuration with that name or id: create it through the LLM Configuration API first"])
    code, out = run_cli(confirm=True, model="m")
    assert code == 2 and "no LLM configuration" in out


def test_cli_never_reads_an_anthropic_key_from_the_environment_or_dotenv(dotenv, stored, monkeypatch):
    dotenv(ANTHROPIC_API_KEY="sk-ant-FROM-DOTENV", EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-FROM-ENVIRONMENT")
    stored(key=None)  # nothing stored through the API
    code, out = run_cli(check_config=True, model="m")
    assert code == 2 and "has no API key" in out  # the environment did not fill the gap
    assert "FROM-DOTENV" not in out and "FROM-ENVIRONMENT" not in out


def test_cli_check_config_succeeds_without_any_network_call_and_without_printing_the_key(dotenv, stored):
    dotenv(EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    stored(key="sk-ant-SECRET-KEY-VALUE")
    code, out = run_cli(check_config=True, model="my-model")
    assert code == 0 and "my-model" in out and "no network calls were made" in out and "sk-ant-SECRET-KEY-VALUE" not in out


def test_cli_without_confirmation_sends_nothing_and_says_so(dotenv, stored, monkeypatch):
    dotenv(EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    stored(key="sk-ant-SECRET-KEY-VALUE")

    def must_not_run(*a, **k):
        raise AssertionError("a real call was attempted without --confirm-real-calls")

    monkeypatch.setattr(ap, "run_all", must_not_run)
    code, out = run_cli(model="my-model")
    assert code == 2 and "Nothing was sent" in out and "--confirm-real-calls" in out and "sk-ant-SECRET-KEY-VALUE" not in out


def test_cli_rejects_an_unknown_check_name(dotenv, stored):
    dotenv(EGRESS_ALLOWED_HOSTS="api.anthropic.com")
    stored(key="sk-ant-k")
    code, out = run_cli(confirm=True, only=["nope"], model="m")
    assert code == 2 and "unknown check" in out and "text_and_usage" in out


def test_cli_with_confirmation_runs_every_check_prints_a_summary_and_never_the_key(dotenv, stored, monkeypatch):
    dotenv(EGRESS_ALLOWED_HOSTS=HOST)
    stored(key=GOOD_KEY, base_url=f"https://{HOST}")
    fake = FakeAnthropic()
    monkeypatch.setattr(
        ap, "real_egress_factory", lambda settings: make_probe(fake)[2]
    )  # the fake stands in for the network edge ONLY
    code, out = run_cli(confirm=True, model=GOOD_MODEL)
    assert code == 0 and "10 passed, 0 failed, 4 not testable" in out
    assert GOOD_KEY not in out and UPSTREAM_SECRET not in out and ap.INVALID_KEY not in out


def test_cli_exit_code_is_1_when_a_check_fails(dotenv, stored, monkeypatch):
    dotenv(EGRESS_ALLOWED_HOSTS=HOST)
    stored(key=GOOD_KEY, base_url=f"https://{HOST}")
    monkeypatch.setattr(ap, "real_egress_factory", lambda settings: make_probe(FakeAnthropic(no_usage=True))[2])
    code, out = run_cli(confirm=True, model=GOOD_MODEL)
    assert code == 1 and "FAIL text generation + usage" in out and "1 failed" in out


# ============================== gaps found by mutation checks: every verdict must be able to FAIL ===============================
async def test_the_egress_check_fails_if_the_policy_lets_an_unlisted_host_through():
    fake = FakeAnthropic()

    def permissive(total):  # a MIS-configured policy that allow-lists the host the check expects to be refused
        async def public(h, p):
            return ["93.184.216.34"]

        return EgressPolicy(
            allowed_hosts=[HOST, "blocked.invalid"],
            resolver=public,
            max_response_bytes=200_000,
            connect_timeout=1,
            total_timeout=total or 10,
            transport=httpx.MockTransport(fake.handle),
        )

    cfg = ap.ProbeSettings(
        anthropic_api_key=SecretStr(GOOD_KEY), anthropic_model_id=GOOD_MODEL, anthropic_base_url=f"https://{HOST}"
    )
    results = await ap.run_all(ap.Probe(cfg, permissive, timeout=10), only=["egress_blocks_unlisted_hosts"])
    assert results[0].status == "FAIL" and "expected llm.egress_denied" in results[0].detail


async def test_the_timeout_check_fails_if_the_server_answers_within_the_timeout():
    results = await ap.run_all(make_probe(FakeAnthropic(instant=True))[0], only=["timeout_is_mapped_without_retry"])
    assert results[0].status == "FAIL" and "llm.timeout" not in results[0].detail.split(";")[0]


async def test_the_timeout_check_passes_when_the_server_is_slow_and_makes_exactly_one_request():
    fake = FakeAnthropic()
    results = await ap.run_all(make_probe(fake)[0], only=["timeout_is_mapped_without_retry"])
    assert results[0].status == "PASS" and len([r for r in fake.requests if r.method == "POST"]) == 1
