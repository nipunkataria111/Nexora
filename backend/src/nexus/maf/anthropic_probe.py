"""Operator validation of the Anthropic integration against the REAL API (run by a person: `nexus validate-anthropic`).

It builds its clients with `build_chat_client`, the same function the worker uses, through the real egress policy, so a pass
here means the production code path works with your account. The base URL and the API key come from an Anthropic LLM configuration
that an administrator created through the LLM Configuration API: the key is decrypted from the database exactly as the worker does
it (`llm_service.load_api_key`). Nothing is read from ANTHROPIC_* environment variables. No Entra and no running API are needed.

Safety rules (all tested): nothing here prints the API key or any provider response text; every check prints only a verdict and
safe facts (counts, our own stable failure codes, HTTP status classes); with no explicit confirmation nothing touches the
network; every request is small (`max_tokens` is tiny) so a full run costs a negligible amount."""

import asyncio
import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from agent_framework import Agent, tool
from pydantic import BaseModel, SecretStr

from nexus.application.llm_service import _parse_models, load_api_key
from nexus.core.config import Settings
from nexus.domain.llm import GENERIC_ERROR_MESSAGE, PROFILES, ProviderError
from nexus.infrastructure.egress import EgressPolicy
from nexus.maf.clients import build_chat_client

PLACEHOLDERS = {"", "changeme", "your-key-here", "sk-ant-..."}
TINY = {"max_tokens": 64}  # every probe request is small on purpose
INVALID_KEY = "deliberately-invalid-key-for-the-401-check"  # not key-shaped, so it cannot trip a secret scanner
FAILED_WITH = "failed with {codes} ({kind})"


class ProbeSettings(BaseModel):
    """What one validation run targets. Built from a stored LLM configuration (`load_probe_settings`), never from the
    environment."""

    anthropic_api_key: SecretStr | None = None
    anthropic_model_id: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"


async def load_probe_settings(settings: Settings, ref: str, model: str) -> tuple[ProbeSettings | None, list[str]]:
    """Load the Anthropic LLM configuration `ref` (name or id) and decrypt its key. Returns (target, problems); problems are
    secret-free. Read-only: nothing is written to the database."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from nexus.infrastructure.db.safety import verify_settings
    from nexus.infrastructure.secrets.crypto import cipher_from_settings

    if not ref.strip():
        return None, ["--llm-config is empty: pass the name or id of an Anthropic LLM configuration"]
    verify_settings(settings)
    engine = create_async_engine(settings.database_url("postgresql+asyncpg"))
    try:
        async with engine.connect() as c:
            try:
                stmt = text("select id, provider, base_url from llm_configurations where id = :i")
                row = (await c.execute(stmt, {"i": UUID(ref)})).first()
            except ValueError:
                stmt = text("select id, provider, base_url from llm_configurations where name = :n")
                row = (await c.execute(stmt, {"n": ref.strip()})).first()
            if row is None:
                return None, ["no LLM configuration with that name or id: create it through the LLM Configuration API first"]
            cfg_id, provider, base_url = row
            if provider != "anthropic":
                return None, [f"that LLM configuration's provider is '{provider}', not 'anthropic'"]
            try:
                raw = await load_api_key(c, cipher_from_settings(settings), cfg_id)  # never None for anthropic (keyed)
                key: SecretStr | None = SecretStr(raw) if raw is not None else None
            except Exception as e:  # noqa: BLE001 - reported by code only, never by text
                return None, [f"the configuration's API key cannot be read ({getattr(e, 'code', type(e).__name__)})"]
    finally:
        await engine.dispose()
    return ProbeSettings(anthropic_api_key=key, anthropic_model_id=model, anthropic_base_url=base_url), []


@dataclass(frozen=True)
class Result:
    name: str
    status: str  # PASS | FAIL | SKIP
    detail: str

    def line(self) -> str:
        return f"{self.status:<4} {self.name}: {self.detail}"


EgressFactory = Callable[
    [float | None], EgressPolicy
]  # optional total-timeout override -> a policy (real, or fake-backed in tests)


def real_egress_factory(settings: Settings) -> EgressFactory:
    def make(total_timeout: float | None) -> EgressPolicy:
        update = {"egress_total_timeout_seconds": total_timeout} if total_timeout else {}
        return EgressPolicy.from_settings(settings.model_copy(update=update))

    return make


def config_problems(cfg: ProbeSettings, make_egress: EgressFactory) -> list[str]:
    """Clear, secret-free reasons the validation cannot start. An empty list means ready."""
    out: list[str] = []
    key = cfg.anthropic_api_key.get_secret_value().strip() if cfg.anthropic_api_key else ""
    if key.lower() in PLACEHOLDERS:
        out.append(
            "the LLM configuration has no API key: set it through the LLM Configuration API "
            "(PATCH /api/v1/admin/llm-configurations/{id} with apiKey), never in .env or on the command line"
        )
    if not cfg.anthropic_model_id.strip():
        out.append("--model is empty: pass the model id to test (it is deliberately not hardcoded)")
    url = cfg.anthropic_base_url
    if not url.startswith("https://"):
        out.append("the configuration's baseUrl must be an https:// origin (e.g. https://api.anthropic.com)")
    elif url.rstrip("/").endswith("/v1"):
        out.append("the configuration's baseUrl must be the origin only, without /v1 (the SDK adds /v1/messages)")
    else:
        try:
            make_egress(None).check_url(url)  # allow-list check WITHOUT a DNS lookup: configuration checks touch no network
        except Exception:  # noqa: BLE001 - only the fact matters, not the egress error text
            out.append("the egress policy does not allow this host: add it to EGRESS_ALLOWED_HOSTS in .env")
    return out


def _chain(exc: BaseException | None) -> str:
    out, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        out.append(f"{type(exc).__name__}: {exc!r}")
        exc = exc.__cause__ or exc.__context__
    return " | ".join(out)


async def _attempt(awaitable: Any) -> tuple[Any, BaseException | None]:
    """Run one provider call; return (result, error). Errors are data here, never raised, never printed raw."""
    try:
        return await awaitable, None
    except Exception as e:  # noqa: BLE001
        return None, e


class Probe:
    def __init__(self, cfg: ProbeSettings, make_egress: EgressFactory, *, timeout: float = 60.0) -> None:
        self.cfg, self.make_egress, self.timeout = cfg, make_egress, timeout
        self._key = cfg.anthropic_api_key.get_secret_value() if cfg.anthropic_api_key else ""

    def _agent(self, *, key=None, model=None, egress=None, tools=(), options=None, base_url=None):
        """A real governed client + agent. Returns (agent, failure codes seen, request counter)."""
        failures: list[str] = []
        eg = egress or self.make_egress(None)
        sent = {"n": 0}
        real_fetch = eg.fetch

        async def counting(*a: Any, **k: Any):
            sent["n"] += 1
            return await real_fetch(*a, **k)

        eg.fetch = counting  # type: ignore[method-assign]  # lets a check prove "exactly one request, no retry"
        client = build_chat_client(
            provider="anthropic",
            base_url=base_url or self.cfg.anthropic_base_url,
            model=model or self.cfg.anthropic_model_id,
            api_key=self._key if key is None else key,
            header=None,
            prefix=None,
            extra_headers=None,
            egress=eg,
            timeout=self.timeout,
            on_failure=failures.append,
        )
        agent = Agent(
            client=client, instructions="Answer briefly.", tools=list(tools), default_options={**TINY, **(options or {})}
        )
        return agent, failures, sent

    # -- checks: each returns a Result; none prints a secret or a provider body --------------------------------------------
    async def egress_blocks_unlisted_hosts(self) -> Result:
        agent, failures, sent = self._agent(base_url="https://blocked.invalid")
        await _attempt(agent.run("hi"))
        ok = failures == ["llm.egress_denied"] and sent["n"] == 1
        detail = (
            "a host that is not allow-listed is refused by the egress policy"
            if ok
            else f"expected llm.egress_denied, got {failures}"
        )
        return Result("egress policy", "PASS" if ok else "FAIL", detail)

    async def model_listing(self) -> Result:
        eg, prof = self.make_egress(None), PROFILES["anthropic"]
        url = f"{self.cfg.anthropic_base_url.rstrip('/')}{prof.models_path}?{prof.models_query}"
        resp, err = await _attempt(eg.fetch("GET", url, headers={prof.auth_header: self._key, **prof.static_headers}))
        if err is not None:
            return Result("model listing", "FAIL", f"request failed ({type(err).__name__})")
        if not 200 <= resp.status < 300:
            return Result(
                "model listing", "FAIL", f"HTTP {resp.status // 100}xx: is `{prof.models_query}` accepted by the real API?"
            )
        try:
            ids = [m for m, _ in _parse_models(resp.body)]
        except ProviderError as e:
            return Result("model listing", "FAIL", f"{e.code}: the listing is incomplete or unreadable")
        listed = self.cfg.anthropic_model_id in ids
        return Result(
            "model listing",
            "PASS" if listed else "FAIL",
            f"{len(ids)} models in one page; your --model is listed: {listed}",
        )

    async def text_and_usage(self) -> Result:
        agent, failures, sent = self._agent()
        r, err = await _attempt(agent.run("Reply with the single word: pong"))
        if err is not None:
            return Result(
                "text generation + usage", "FAIL", FAILED_WITH.format(codes=failures or "no code", kind=type(err).__name__)
            )
        usage = dict(r.usage_details or {})
        i, o = usage.get("input_token_count"), usage.get("output_token_count")
        ok = bool(r.text.strip()) and isinstance(i, int) and isinstance(o, int) and i > 0 and o > 0 and sent["n"] == 1
        detail = f"{len(r.text.strip())} chars of text; usage input={i} output={o}; requests sent={sent['n']}"
        return Result("text generation + usage", "PASS" if ok else "FAIL", detail)

    async def tool_round_trip(self) -> Result:
        calls: list[tuple[int, int]] = []

        @tool(name="add_numbers", description="Add two integers and return the sum.")
        def add_numbers(a: int, b: int) -> str:
            calls.append((a, b))
            return str(a + b)

        agent, failures, sent = self._agent(tools=[add_numbers], options={"max_tokens": 256})
        r, err = await _attempt(
            agent.run("Use the add_numbers tool to add 17 and 25, then reply with only the resulting number.")
        )
        if err is not None:
            return Result("tool round trip", "FAIL", FAILED_WITH.format(codes=failures or "no code", kind=type(err).__name__))
        ok = calls == [(17, 25)] and "42" in r.text and sent["n"] == 2
        detail = f"tool called {len(calls)}x with {calls}; answer contains 42: {'42' in r.text}; provider requests={sent['n']}"
        return Result("tool round trip", "PASS" if ok else "FAIL", detail)

    async def streaming(self) -> Result:
        agent, failures, sent = self._agent()

        async def consume():
            stream = agent.run("Count from one to five in words.", stream=True)
            chunks = [u.text async for u in stream if u.text]
            return chunks, await stream.get_final_response()

        got, err = await _attempt(consume())
        if err is not None:
            return Result("streaming + usage", "FAIL", FAILED_WITH.format(codes=failures or "no code", kind=type(err).__name__))
        chunks, final = got
        usage = dict(final.usage_details or {})
        ok = bool(chunks) and bool(final.text.strip()) and (usage.get("output_token_count") or 0) > 0 and sent["n"] == 1
        detail = f"{len(chunks)} text chunks; usage={usage.get('input_token_count')}/{usage.get('output_token_count')}"
        return Result("streaming + usage", "PASS" if ok else "FAIL", detail)

    async def invalid_key_is_mapped_and_scrubbed(self) -> Result:
        agent, failures, sent = self._agent(key=INVALID_KEY)
        _, err = await _attempt(agent.run("hi"))
        text_ = _chain(err)
        scrubbed = GENERIC_ERROR_MESSAGE in text_ and INVALID_KEY not in text_
        ok = failures == ["llm.auth_failed"] and sent["n"] == 1 and scrubbed
        return Result(
            "401 invalid key",
            "PASS" if ok else "FAIL",
            f"mapped to {failures}; provider text scrubbed: {scrubbed}; requests={sent['n']}",
        )

    async def unknown_model_is_mapped(self) -> Result:
        agent, failures, _ = self._agent(model="this-model-id-does-not-exist")
        await _attempt(agent.run("hi"))
        ok = failures in (["llm.not_found"], ["llm.bad_request"])
        return Result("404/400 unknown model", "PASS" if ok else "FAIL", f"mapped to {failures}")

    async def invalid_request_is_mapped(self) -> Result:
        # a max_tokens far beyond any model's limit is rejected with HTTP 400 (0 would be replaced by the client's default)
        agent, failures, _ = self._agent(options={"max_tokens": 10_000_000})
        await _attempt(agent.run("hi"))
        return Result("400 invalid request", "PASS" if failures == ["llm.bad_request"] else "FAIL", f"mapped to {failures}")

    async def timeout_is_mapped_without_retry(self) -> Result:
        agent, failures, sent = self._agent(egress=self.make_egress(0.05))  # no real API answers within 50 ms
        await _attempt(agent.run("hi"))
        ok = failures == ["llm.timeout"] and sent["n"] == 1
        return Result("timeout", "PASS" if ok else "FAIL", f"mapped to {failures}; requests sent={sent['n']} (no retry)")

    async def cancellation_stops_without_retry(self) -> Result:
        agent, failures, sent = self._agent(options={"max_tokens": 1024})

        async def go():
            return [u async for u in agent.run("Write a very long story about a lighthouse keeper. LONG.", stream=True)]

        started = time.monotonic()
        task = asyncio.create_task(go())
        await asyncio.sleep(0.4)
        task.cancel()
        cancelled = False
        with contextlib.suppress(Exception):
            try:
                await task
            except asyncio.CancelledError:
                cancelled = True
        await asyncio.sleep(0.2)  # a (wrong) retry would show up now
        elapsed = time.monotonic() - started
        ok = cancelled and sent["n"] == 1 and failures == [] and elapsed < 5
        detail = f"cancelled={cancelled}; requests sent={sent['n']}; failure codes={failures}; stopped in {elapsed:.1f}s"
        return Result("cancellation", "PASS" if ok else "FAIL", detail)

    @staticmethod
    def not_testable() -> list[Result]:
        why = "cannot be triggered on demand against the real API; covered by the fake-server tests"
        return [
            Result(f"HTTP {c}", "SKIP", why) for c in ("403 permission", "429 rate limit", "500 server error", "529 overloaded")
        ]


ORDER = (
    "egress_blocks_unlisted_hosts",
    "model_listing",
    "text_and_usage",
    "tool_round_trip",
    "streaming",
    "invalid_key_is_mapped_and_scrubbed",
    "unknown_model_is_mapped",
    "invalid_request_is_mapped",
    "timeout_is_mapped_without_retry",
    "cancellation_stops_without_retry",
)


async def run_all(probe: Probe, only: list[str] | None = None) -> list[Result]:
    results: list[Result] = []
    for name in ORDER:
        if only and name not in only:
            continue
        try:
            results.append(await getattr(probe, name)())
        except Exception as e:  # noqa: BLE001 - one broken check must not hide the others; only the TYPE is reported
            results.append(Result(name, "FAIL", f"the check itself crashed ({type(e).__name__})"))
    return results if only else results + probe.not_testable()


def summarise(results: list[Result]) -> tuple[str, int]:
    count = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "SKIP")}
    return f"{count['PASS']} passed, {count['FAIL']} failed, {count['SKIP']} not testable", (1 if count["FAIL"] else 0)
