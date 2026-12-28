"""Langfuse adapter: configuration, nesting, deterministic trace ids, export filtering, failure isolation, privacy.

No real network: spans go to an in-memory exporter; the 'unavailable' case points at a closed loopback port."""

import json
import time
import uuid

import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from nexus.application.tracing import NOOP_OBSERVATION, NOOP_TRACER
from nexus.core.config import Settings
from nexus.infrastructure.observability import langfuse_tracer as lt
from nexus.infrastructure.observability.langfuse_tracer import build_tracer, mask_text

BASE = dict(
    database_host="localhost",
    database_port=5432,
    database_name="nexora",
    database_user="nexora_app",
    database_password="pw-not-real",
)
SECRET = "sk-lf-THIS-IS-THE-SECRET-KEY-0001"


def make(**kw) -> Settings:
    return Settings(_env_file=None, **{**BASE, **kw})


def enabled(**kw) -> Settings:
    # a unique public key per test: the SDK keeps one resource manager (exporter) per public key
    return make(
        langfuse_enabled=True,
        langfuse_public_key=f"pk-lf-test-{uuid.uuid4().hex}",
        langfuse_secret_key=SECRET,
        langfuse_base_url="http://127.0.0.1:9",
        environment="test",
        **kw,
    )


def traced(**kw):
    exp = InMemorySpanExporter()
    tracer = build_tracer(enabled(**kw), span_exporter=exp)
    assert tracer.enabled
    return tracer, exp


def spans(tracer, exp):
    tracer.flush()
    return {s.name: s for s in exp.get_finished_spans()}


# -- configuration ------------------------------------------------------------------------------------------------------------
def test_disabled_by_default_and_noop():
    assert build_tracer(make()) is NOOP_TRACER


@pytest.mark.parametrize("missing", [{"langfuse_public_key": ""}, {"langfuse_secret_key": ""}])
def test_enabled_without_both_keys_is_noop_and_does_not_fail(missing):
    s = make(**{"langfuse_enabled": True, "langfuse_public_key": "pk-lf-x", "langfuse_secret_key": "sk-lf-y", **missing})
    assert not s.langfuse_configured and build_tracer(s) is NOOP_TRACER


def test_production_requires_https_base_url():
    with pytest.raises(ValueError, match="LANGFUSE_BASE_URL"):
        make(
            environment="production",
            langfuse_base_url="http://langfuse.internal",
            auth_mode="entra",
            entra_tenant_allowlist="00000000-0000-0000-0000-000000000001",
            entra_audience="api://x",
            azure_key_vault_url="https://kv",
            credential_encryption_keys="k1:" + "A" * 43 + "=",
        )


def test_validation_error_never_echoes_the_secret():
    with pytest.raises(ValueError) as e:
        make(langfuse_secret_key=SECRET, langfuse_base_url="ftp://nope")
    assert SECRET not in str(e.value)


def test_secret_key_is_not_in_repr():
    assert SECRET not in repr(enabled()) and SECRET not in str(enabled().model_dump())


def test_client_construction_failure_degrades_to_noop(monkeypatch):
    def boom(**_):
        raise RuntimeError(f"cannot init with {SECRET}")

    monkeypatch.setattr(lt, "Langfuse", boom)
    assert build_tracer(enabled()) is NOOP_TRACER


# -- structure ----------------------------------------------------------------------------------------------------------------
def test_run_trace_nests_agent_generation_tool_and_carries_trace_attributes():
    tracer, exp = traced(langfuse_release="nexora")
    with tracer.run_trace(run_id="run-1", name="workflow:fin", metadata={"project_id": "p1"}, user_id=None, tags=["t"]) as root:
        agent = root.child("agent:Research", "agent", metadata={"agent_id": "a1"})
        gen = agent.child("llm:m1", "generation", model="m1")
        gen.update(usage={"input": 7, "output": 3, "total": 10}, cost={"total": 0.5})
        gen.end()
        agent.child("tool:lookup", "tool").end()
        agent.end()
        root.event("hitl.paused")
    s = spans(tracer, exp)
    root_s, agent_s, gen_s, tool_s = s["workflow:fin"], s["agent:Research"], s["llm:m1"], s["tool:lookup"]
    assert agent_s.parent.span_id == root_s.context.span_id
    assert gen_s.parent.span_id == agent_s.context.span_id and tool_s.parent.span_id == agent_s.context.span_id
    tid = Langfuse.create_trace_id(seed="run-1")
    assert {format(x.context.trace_id, "032x") for x in s.values()} == {tid}
    a = dict(gen_s.attributes)
    assert a["langfuse.observation.type"] == "generation" and a["langfuse.observation.model.name"] == "m1"
    assert json.loads(a["langfuse.observation.usage_details"]) == {"input": 7, "output": 3, "total": 10}
    assert a["langfuse.trace.name"] == "workflow:fin" and a["session.id"] == "run-1"
    assert a["langfuse.environment"] == "test" and a["langfuse.release"] == "nexora"
    assert "hitl.paused" in s


def test_every_attempt_of_a_run_joins_the_same_trace():
    tracer, exp = traced()
    for attempt in (1, 2):
        with tracer.run_trace(run_id="run-xyz", name=f"attempt-{attempt}", metadata={}, user_id=None, tags=[]):
            pass
    s = spans(tracer, exp)
    assert s["attempt-1"].context.trace_id == s["attempt-2"].context.trace_id


def test_user_id_is_sent_only_when_given():
    tracer, exp = traced()
    with tracer.run_trace(run_id="r", name="with-user", metadata={}, user_id="u-123", tags=[]):
        pass
    with tracer.run_trace(run_id="r2", name="without-user", metadata={}, user_id=None, tags=[]):
        pass
    s = spans(tracer, exp)
    assert s["with-user"].attributes.get("user.id") == "u-123" and "user.id" not in s["without-user"].attributes


def test_agent_framework_spans_are_never_exported_no_double_counting():
    """MAF emits its own gen_ai chat spans (with usage). They must not reach Langfuse, or every call would count twice."""
    tracer, exp = traced()
    provider = tracer._client._resources.tracer_provider  # noqa: SLF001 - the private provider handed to Langfuse
    with provider.get_tracer("agent_framework").start_as_current_span("chat m1") as sp:
        sp.set_attribute("gen_ai.usage.input_tokens", 10)
    with tracer.run_trace(run_id="r", name="ours", metadata={}, user_id=None, tags=[]):
        pass
    assert set(spans(tracer, exp)) == {"ours"}


def test_langfuse_does_not_become_the_global_otel_provider():
    from opentelemetry import trace

    tracer, _ = traced()
    ours = tracer._client._resources.tracer_provider  # noqa: SLF001
    # whatever the global provider is (proxy, or one an earlier test installed), it is never Langfuse's: MAF's spans go there
    assert ours is not trace.get_tracer_provider()


def test_credentials_never_appear_in_exported_spans():
    tracer, exp = traced()
    with tracer.run_trace(run_id="r", name="n", metadata={"k": "v"}, user_id=None, tags=[]) as root:
        root.child("g", "generation").end()
    dump = " ".join(str(dict(s.attributes)) + str(s.resource.attributes) for s in exp.get_finished_spans())
    tracer.flush()
    dump += " ".join(str(dict(s.attributes)) + str(s.resource.attributes) for s in exp.get_finished_spans())
    assert SECRET not in dump


# -- failure isolation ----------------------------------------------------------------------------------------------------------
class _Exploding:
    def __getattr__(self, name):
        def boom(*a, **k):
            raise RuntimeError(f"sdk failure {SECRET}")

        return boom


def test_sdk_errors_never_reach_the_caller(caplog):
    tracer = lt.LangfuseTracer(_Exploding(), capture_content=False, content_max_chars=100)
    with tracer.run_trace(run_id="r", name="n", metadata={}, user_id=None, tags=[]) as root:
        child = root.child("x", "agent")
        child.update(metadata={"a": 1})
        child.event("e")
        child.end()
    tracer.flush()
    tracer.shutdown()
    assert root is NOOP_OBSERVATION and child is NOOP_OBSERVATION  # degraded to no-ops, nothing raised


def test_failing_observation_methods_are_swallowed():
    obs = lt._LangfuseObservation(_Exploding())  # noqa: SLF001
    assert obs.child("c") is NOOP_OBSERVATION
    obs.update(metadata={"a": 1}, usage={"input": 1})
    obs.event("e")
    obs.end()


def test_langfuse_unreachable_never_blocks_or_raises():
    """Real exporter, closed loopback port: tracing calls return immediately; flush gives up within the timeout."""
    tracer = build_tracer(enabled(langfuse_timeout_seconds=1))
    t0 = time.monotonic()
    with tracer.run_trace(run_id="r", name="n", metadata={}, user_id=None, tags=[]) as root:
        root.child("g", "generation").end()
    assert time.monotonic() - t0 < 0.5
    tracer.flush()
    tracer.shutdown()
    assert time.monotonic() - t0 < 30


# -- privacy ------------------------------------------------------------------------------------------------------------------
def test_content_is_not_captured_by_default():
    tracer, _ = traced()
    assert tracer.capture_content is False and tracer.mask("hello") is None


@pytest.mark.parametrize(
    "raw,leak",
    [
        ("my key is sk-abcdefghijklmnop1234", "sk-abcdefghijklmnop1234"),
        ("Authorization: Bearer abc.def.ghijklmnopqrstu", "abc.def.ghijklmnopqrstu"),
        ("password=hunter2", "hunter2"),
        ("mail me at jane.doe@example.com", "jane.doe@example.com"),
        ("postgres://user:pa55word@db/x", "pa55word"),
        ("card 4111 1111 1111 1111", "4111 1111 1111 1111"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_nature", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0"),
    ],
)
def test_captured_content_is_masked(raw, leak):
    assert leak not in mask_text(raw, 1000)


def test_captured_content_is_truncated():
    tracer, _ = traced(langfuse_capture_content=True, langfuse_content_max_chars=100)
    out = tracer.mask("x" * 500)
    assert out.startswith("x" * 100) and "truncated 400" in out
