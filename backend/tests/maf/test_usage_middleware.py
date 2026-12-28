"""UsageChatMiddleware / AgentTracingMiddleware / traced tool gate against REAL MAF agents (fake provider, no DB, no network).

The usage-row writer is replaced by an in-memory list so the exact records can be asserted; the tracer is a recorder."""

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import pytest
from agent_framework import Agent, ChatResponse, ChatResponseUpdate, Content, FunctionTool, ResponseStream

from nexus.domain.usage import Pricing
from nexus.maf import observability as obsmod
from nexus.maf.middleware import RunFailureState
from nexus.maf.observability import AgentSlot, AgentTracingMiddleware, RunObserver, UsageChatMiddleware
from nexus.maf.tools import ToolOutcome, ToolRefusedError
from tests.fakes.chat_client import FakeChatClient, Turn


# -- recorders ------------------------------------------------------------------------------------------------------------------
class Rec:
    def __init__(self, name="root", kind="span", parent=None):
        self.name, self.kind, self.parent = name, kind, parent
        self.children: list[Rec] = []
        self.updates: list[dict[str, Any]] = []
        self.events: list[str] = []
        self.ended = 0
        self.model = None

    def child(self, name, kind="span", *, metadata=None, model=None, input=None):  # noqa: A002
        c = Rec(name, kind, self)
        c.model, c.updates = model, [dict(metadata or {})]
        self.children.append(c)
        return c

    def update(self, **kw):
        self.updates.append(kw)

    def event(self, name, **kw):
        self.events.append(name)

    def end(self):
        self.ended += 1

    def meta(self):
        out: dict[str, Any] = {}
        for u in self.updates:
            out.update(u.get("metadata", u) if "metadata" in u else u)
        return out

    def last(self, key):
        return next((u[key] for u in reversed(self.updates) if key in u), None)


class _Begin:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *a):
        return False


class FakeEngine:
    def begin(self):
        return _Begin()


@pytest.fixture
def records(monkeypatch):
    out: list[Any] = []

    async def record_call(conn, rec):
        out.append(rec)
        return uuid.uuid4()

    monkeypatch.setattr(obsmod.usage_service, "record_call", record_call)
    return out


PRICING = Pricing(Decimal("1"), Decimal("2"))


def observer(root=None, state=None) -> RunObserver:
    return RunObserver(
        FakeEngine(),  # type: ignore[arg-type]
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        1,
        state or RunFailureState(),
        root=root or Rec(),
        providers={"cfg": "openai_compatible"},
    )


def agent(o: RunObserver, client, *, tools=(), name="Research Agent"):
    slot, aid = AgentSlot(), uuid.uuid4()
    ids = {"agent_id": aid, "agent_name": name, "model": "m1", "step_key": "go"}
    mw = [
        AgentTracingMiddleware(o, slot, provider=o.provider_of("cfg"), **ids),
        UsageChatMiddleware(o, slot, llm_configuration_id="cfg", pricing=PRICING, **ids),
    ]
    return Agent(client=client, name=name, instructions="x", tools=list(tools), middleware=mw), aid


def echo_tool():
    def echo(**_: Any) -> str:
        return "echoed"

    return FunctionTool(name="echo", description="e", func=echo, input_model={"type": "object", "properties": {}})


# -- non-streaming --------------------------------------------------------------------------------------------------------------
async def test_each_llm_call_is_recorded_separately_and_agent_total_is_their_sum(records):
    root = Rec()
    o = observer(root)
    client = FakeChatClient(
        [
            Turn(tool_calls=[("echo", {})], input_tokens=1000, output_tokens=300),
            Turn(tool_calls=[("echo", {})], input_tokens=2000, output_tokens=500),
            Turn(text="done", input_tokens=500, output_tokens=200),
        ]
    )
    a, aid = agent(o, client, tools=[echo_tool()])
    await a.run("go")
    assert client.calls == 3 and len(records) == 3
    assert [(r.usage.input_tokens, r.usage.output_tokens) for r in records] == [(1000, 300), (2000, 500), (500, 200)]
    assert all(r.agent_id == aid and r.status == "succeeded" and r.provider == "openai_compatible" for r in records)
    assert sum(r.cost.total for r in records) == Decimal(3500 + 2000) / 1_000_000
    (agent_obs,) = root.children
    assert agent_obs.kind == "agent" and agent_obs.ended == 1
    gens = [c for c in agent_obs.children if c.kind == "generation"]
    assert len(gens) == 3 and all(g.parent is agent_obs and g.ended == 1 for g in gens)
    assert [g.last("usage") for g in gens][0] == {"input": 1000, "output": 300, "total": 1300}
    m = agent_obs.meta()
    assert (m["input_tokens"], m["output_tokens"], m["total_tokens"], m["llm_calls"]) == (3500, 1000, 4500, 3)
    assert m["status"] == "completed" and m["agent_name"] == "Research Agent" and m["model_name"] == "m1"
    assert o.totals.total_tokens == 4500  # run-attempt totals: same calls, counted once


async def test_cached_and_reasoning_tokens_are_tracked_without_inflating_totals(records):
    class Cached(FakeChatClient):
        def _inner_get_response(self, **kw):
            async def go():
                self.calls += 1
                usage = {
                    "input_token_count": 1000,
                    "output_token_count": 300,
                    "cache_read_input_token_count": 800,
                    "reasoning_output_token_count": 120,
                }
                return ChatResponse(messages=[], usage_details=usage)

            return go()

    o = observer()
    a, _ = agent(o, Cached([Turn()]))
    await a.run("go")
    (r,) = records
    assert (r.usage.cached_input_tokens, r.usage.reasoning_tokens, r.usage.total_tokens) == (800, 120, 1300)
    gen = o.root.children[0].children[0]
    assert gen.last("usage") == {"input": 200, "input_cached_tokens": 800, "output": 300, "total": 1300}


async def test_missing_usage_is_recorded_as_unavailable_never_estimated(records):
    o = observer()
    a, _ = agent(o, FakeChatClient([Turn(text="x", input_tokens=None, output_tokens=None)]))
    await a.run("go")
    (r,) = records
    assert not r.usage.reported and r.cost is None and r.status == "succeeded"
    gen = o.root.children[0].children[0]
    assert gen.last("usage") is None and gen.last("level") == "WARNING" and gen.meta()["usage_source"] == "unavailable"


async def test_provider_failure_is_recorded_then_a_retry_is_recorded_separately(records):
    """Agent fails after a successful call; the earlier usage is kept; a retried call gets its own record (no double count)."""

    class Flaky(FakeChatClient):
        def _inner_get_response(self, **kw):
            if self.calls == 1:
                self.calls += 1

                async def boom():
                    raise ConnectionError("upstream reset")

                return boom()
            return super()._inner_get_response(**kw)

    o = observer()
    client = Flaky([Turn(tool_calls=[("echo", {})], input_tokens=100, output_tokens=10), Turn(text="ok")])
    a, _ = agent(o, client, tools=[echo_tool()])
    with pytest.raises(Exception):  # noqa: B017 - whatever MAF wraps it in
        await a.run("go")
    assert [r.status for r in records] == ["succeeded", "failed"]
    assert records[0].usage.total_tokens == 110 and not records[1].usage.reported
    assert records[1].error_code == "llm.request_failed"
    first_agent = o.root.children[0]
    assert first_agent.meta()["status"] == "failed" and first_agent.last("level") == "ERROR"
    await a.run("again")  # retry: a NEW call, recorded on its own
    assert [r.status for r in records] == ["succeeded", "failed", "succeeded"]
    assert o.totals.total_tokens == 110 + 15 and o.totals.llm_calls == 3 and o.totals.failed_calls == 1


async def test_governance_stop_marks_the_agent_stopped(records):
    state = RunFailureState()
    o = observer(state=state)
    a, _ = agent(o, FakeChatClient([Turn(text="x")]))
    state.fail("budget.exceeded")
    await a.run("go")
    assert o.root.children[0].meta()["status"] == "stopped"


async def test_a_usage_write_failure_never_fails_the_agent(monkeypatch):
    async def broken(conn, rec):
        raise RuntimeError("db down")

    monkeypatch.setattr(obsmod.usage_service, "record_call", broken)
    o = observer()
    a, _ = agent(o, FakeChatClient([Turn(text="fine")]))
    assert (await a.run("go")).text == "fine"
    assert o.totals.total_tokens == 15  # in-memory accounting continues


async def test_a_tracing_backend_failure_never_fails_the_agent_and_usage_is_still_recorded(records):
    """Every SDK call of the real adapter raises here; the adapter swallows them, the run and the usage rows are unaffected."""
    from nexus.infrastructure.observability.langfuse_tracer import LangfuseTracer
    from tests.unit.test_langfuse_tracer import _Exploding

    with LangfuseTracer(_Exploding(), capture_content=False, content_max_chars=10).run_trace(
        run_id="r", name="n", metadata={}, user_id=None, tags=[]
    ) as root:
        o2 = observer(root=root)
        a2, _ = agent(o2, FakeChatClient([Turn(text="fine")]))
        assert (await a2.run("go")).text == "fine"
    assert len(records) == 1 and records[0].usage.total_tokens == 15


async def test_cancellation_mid_call_is_recorded_as_interrupted(records):
    o = observer()
    a, _ = agent(o, FakeChatClient([Turn(text="late", delay=10)]))
    task = asyncio.create_task(a.run("go"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (r,) = records
    assert r.status == "interrupted" and not r.usage.reported
    assert o.root.children[0].meta()["status"] == "cancelled"


# -- streaming ------------------------------------------------------------------------------------------------------------------
class Streaming(FakeChatClient):
    def __init__(self, *a, fail_mid=False, usage=True, **k):
        super().__init__(*a, **k)
        self.fail_mid, self.with_usage = fail_mid, usage

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        if not stream:
            return super()._inner_get_response(messages=messages, stream=stream, options=options, **kwargs)
        self.calls += 1

        async def gen():
            yield ChatResponseUpdate(contents=[Content.from_text("hel")], role="assistant")
            if self.fail_mid:
                raise ConnectionError("stream reset")
            yield ChatResponseUpdate(contents=[Content.from_text("lo")], role="assistant")
            final = (
                [Content.from_usage(usage_details={"input_token_count": 40, "output_token_count": 7})] if self.with_usage else []
            )
            yield ChatResponseUpdate(contents=final, finish_reason="stop", role="assistant")

        return ResponseStream(gen(), finalizer=ChatResponse.from_updates)


async def _consume(stream):
    async for _ in stream:
        pass
    return await stream.get_final_response()


async def test_streaming_usage_is_recorded_once_from_the_final_usage_update(records):
    o = observer()
    a, _ = agent(o, Streaming([Turn()]))
    final = await _consume(a.run("go", stream=True))
    assert final.text == "hello"
    (r,) = records
    assert r.streamed and r.status == "succeeded" and (r.usage.input_tokens, r.usage.output_tokens) == (40, 7)
    agent_obs = o.root.children[0]
    assert agent_obs.ended == 1 and agent_obs.meta()["total_tokens"] == 47  # closed after the stream, with the totals


async def test_streaming_without_usage_is_recorded_as_unavailable(records):
    o = observer()
    a, _ = agent(o, Streaming([Turn()], usage=False))
    await _consume(a.run("go", stream=True))
    (r,) = records
    assert r.status == "succeeded" and not r.usage.reported


async def test_streaming_interruption_is_recorded_exactly_once(records):
    o = observer()
    a, _ = agent(o, Streaming([Turn()], fail_mid=True))
    with pytest.raises(Exception):  # noqa: B017
        await _consume(a.run("go", stream=True))
    assert len(records) == 1 and records[0].status in ("interrupted", "failed") and not records[0].usage.reported


# -- tools ----------------------------------------------------------------------------------------------------------------------
class FakeGate:
    def __init__(self, outcome=None, exc=None):
        self.outcome, self.exc, self.calls = outcome, exc, 0

    async def run(self, raw_id, name, call_id, arguments, **kw):
        self.calls += 1
        if self.exc:
            raise self.exc
        return self.outcome


@pytest.mark.parametrize(
    "gate,status,code",
    [
        (FakeGate(ToolOutcome("ok", True)), "succeeded", None),
        (FakeGate(ToolOutcome("bad", False, "tool.upstream_error")), "failed", "tool.upstream_error"),
        (FakeGate(exc=ToolRefusedError("tool.not_mapped")), "refused", "tool.not_mapped"),
    ],
)
async def test_tool_calls_are_traced_under_the_agent_and_add_no_tokens(records, gate, status, code):
    o, slot = observer(), AgentSlot()
    slot.obs = o.root.child("agent:A", "agent")
    traced = o.traced_gate(gate, slot, agent_name="A")  # type: ignore[arg-type]
    try:
        await traced.run("tid", "lookup", "call-1", {"q": "secret-arg"})
    except ToolRefusedError:
        pass
    (tool_obs,) = slot.obs.children
    assert tool_obs.kind == "tool" and tool_obs.parent is slot.obs and tool_obs.ended == 1
    m = tool_obs.meta()
    assert (m["status"], m["error_code"], m["tool_name"], m["agent_name"]) == (status, code, "lookup", "A")
    assert "secret-arg" not in str(tool_obs.updates)  # arguments are not captured by default
    assert records == [] and o.totals.llm_calls == 0


async def test_workflow_tool_steps_are_traced_under_the_run_root(records):
    o = observer()
    traced = o.traced_gate(FakeGate(ToolOutcome("ok", True)), None, agent_name=None)  # type: ignore[arg-type]
    await traced.run("tid", "step:lookup", "run:lookup", {})
    assert o.root.children[0].kind == "tool"
