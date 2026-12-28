"""Langfuse (SDK 4.x, OpenTelemetry based) implementation of the tracing port. The ONLY module that imports `langfuse`.

Design decisions (verified against the installed SDK 4.18 and pinned by tests/unit/test_langfuse_tracer.py):
* A PRIVATE `TracerProvider` is passed to Langfuse. Without it the SDK installs itself as the GLOBAL OpenTelemetry provider, and
  Microsoft Agent Framework (instrumented by default) would then export its own `gen_ai` chat spans to Langfuse: every LLM call
  would appear twice. `should_export_span=is_langfuse_span` additionally exports ONLY spans created through this SDK (the
  SDK's default filter would include `agent_framework` spans; `blocked_instrumentation_scopes` is deprecated in 4.x).
* Trace id = `create_trace_id(seed=run_id)`: every attempt of a run (first pass, HITL resume in another process, re-delivery)
  joins the same trace.
* Export happens on the SDK's background thread; nothing here waits on the network except `flush()`/`shutdown()`, which the worker
  calls off the event loop at shutdown.
* Every SDK call is wrapped: a failure is logged by TYPE only (never values, never keys) and the caller continues.
"""

import re
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import structlog
from langfuse import Langfuse, propagate_attributes
from langfuse.span_filter import is_langfuse_span
from opentelemetry.sdk.trace import TracerProvider

from nexus.application.tracing import NOOP_OBSERVATION, NOOP_TRACER, Level, Observation, ObservationKind, Tracer
from nexus.core.config import Settings

log = structlog.get_logger()

_LF_ENV = re.compile(r"^(?!langfuse)[a-z0-9_-]{1,40}$")
_MAX_ATTR = 200  # Langfuse limit for propagated trace attribute values

# Content masking (only used when LANGFUSE_CAPTURE_CONTENT=true). Over-redaction is acceptable; leaking is not.
_MASKS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]+"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)\b(api[_-]?key|password|passwd|secret|token|authorization)\b(\s*[:=]\s*)\S+"), r"\1\2[REDACTED]"),
    (re.compile(r"(://[^:/\s@]+:)[^@/\s]+@"), r"\1[REDACTED]@"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), "[REDACTED_NUMBER]"),
)


def mask_text(value: str, max_chars: int) -> str:
    for pattern, repl in _MASKS:
        value = pattern.sub(repl, value)
    return value if len(value) <= max_chars else value[:max_chars] + f"... [truncated {len(value) - max_chars} chars]"


def _content_to_text(value: Any) -> str:
    """MAF messages / responses -> plain text (role-tagged); anything else -> str."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list | tuple):
        return "\n".join(_content_to_text(v) for v in value)
    role, text = getattr(value, "role", None), getattr(value, "text", None)
    if text is not None:
        return f"{role}: {text}" if role else str(text)
    return str(value)


def _safe(op: str):
    def deco(fn):
        def wrapper(*a, **k):
            try:
                return fn(*a, **k)
            except Exception as e:  # noqa: BLE001 - tracing must never break a run
                log.warning("langfuse_call_failed", op=op, error_type=type(e).__name__)
                return None

        return wrapper

    return deco


class _LangfuseObservation:
    def __init__(self, obs: Any) -> None:
        self._obs = obs

    def child(
        self,
        name: str,
        kind: ObservationKind = "span",
        *,
        metadata: Mapping[str, Any] | None = None,
        model: str | None = None,
        input: Any = None,  # noqa: A002
    ) -> Observation:
        try:
            kwargs: dict[str, Any] = {"name": name, "as_type": kind, "metadata": dict(metadata or {})}
            if input is not None:
                kwargs["input"] = input
            if model is not None and kind == "generation":
                kwargs["model"] = model
            return _LangfuseObservation(self._obs.start_observation(**kwargs))
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse_call_failed", op="child", error_type=type(e).__name__)
            return NOOP_OBSERVATION

    @_safe("update")
    def update(
        self,
        *,
        metadata: Mapping[str, Any] | None = None,
        output: Any = None,
        usage: Mapping[str, int] | None = None,
        cost: Mapping[str, float] | None = None,
        level: Level | None = None,
        status_message: str | None = None,
    ) -> None:
        kwargs: dict[str, Any] = {}
        if metadata:
            kwargs["metadata"] = dict(metadata)
        if output is not None:
            kwargs["output"] = output
        if usage:
            kwargs["usage_details"] = dict(usage)
        if cost:
            kwargs["cost_details"] = dict(cost)
        if level:
            kwargs["level"] = level
        if status_message:
            kwargs["status_message"] = status_message
        if kwargs:
            self._obs.update(**kwargs)

    @_safe("event")
    def event(self, name: str, *, metadata: Mapping[str, Any] | None = None, level: Level | None = None) -> None:
        kwargs: dict[str, Any] = {"name": name, "metadata": dict(metadata or {})}
        if level:
            kwargs["level"] = level
        self._obs.create_event(**kwargs)

    @_safe("end")
    def end(self) -> None:
        self._obs.end()


class LangfuseTracer:
    enabled = True

    def __init__(self, client: Any, *, capture_content: bool, content_max_chars: int) -> None:
        self._client = client
        self.capture_content = capture_content
        self._max = content_max_chars

    @contextmanager
    def _trace(
        self, *, run_id: str, name: str, metadata: Mapping[str, Any], user_id: str | None, tags: list[str]
    ) -> Iterator[Observation]:
        prop: Any = None
        root: Observation = NOOP_OBSERVATION
        try:
            trace_id = Langfuse.create_trace_id(seed=run_id)
            prop = propagate_attributes(
                trace_name=name[:_MAX_ATTR],
                session_id=run_id,
                user_id=user_id,
                tags=[t[:_MAX_ATTR] for t in tags],
                metadata={k: str(v)[:_MAX_ATTR] for k, v in metadata.items() if v is not None},
            )
            prop.__enter__()
            span = self._client.start_observation(
                trace_context={"trace_id": trace_id}, name=name, as_type="chain", metadata=dict(metadata)
            )
            root = _LangfuseObservation(span)
        except Exception as e:  # noqa: BLE001
            log.warning("langfuse_call_failed", op="run_trace", error_type=type(e).__name__)
        try:
            yield root
        finally:
            root.end()
            if prop is not None:
                try:
                    prop.__exit__(None, None, None)
                except Exception as e:  # noqa: BLE001
                    log.warning("langfuse_call_failed", op="run_trace_exit", error_type=type(e).__name__)

    def run_trace(
        self, *, run_id: str, name: str, metadata: Mapping[str, Any], user_id: str | None, tags: list[str]
    ) -> AbstractContextManager[Observation]:
        return self._trace(run_id=run_id, name=name, metadata=metadata, user_id=user_id, tags=tags)

    def mask(self, value: Any) -> Any:
        if not self.capture_content:
            return None
        try:
            return mask_text(_content_to_text(value), self._max)
        except Exception:  # noqa: BLE001
            return None

    @_safe("flush")
    def flush(self) -> None:
        self._client.flush()

    @_safe("shutdown")
    def shutdown(self) -> None:
        self._client.shutdown()


def _environment(s: Settings) -> str:
    env = (s.langfuse_environment or s.environment).strip().lower()
    return env if _LF_ENV.match(env) else "default"


def build_tracer(s: Settings, *, span_exporter: Any = None) -> Tracer:
    """NOOP unless explicitly enabled with both keys. Never raises: a construction failure means no tracing, not no worker.
    `span_exporter` is for tests (in-memory, no network)."""
    if not s.langfuse_enabled:
        return NOOP_TRACER
    if not s.langfuse_configured:
        log.warning("langfuse_disabled", reason="LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are required")
        return NOOP_TRACER
    try:
        client = Langfuse(
            public_key=s.langfuse_public_key.strip(),
            secret_key=s.langfuse_secret_key.get_secret_value().strip(),
            base_url=s.langfuse_base_url.strip().rstrip("/"),
            timeout=s.langfuse_timeout_seconds,
            flush_interval=s.langfuse_flush_interval_seconds,
            environment=_environment(s),
            release=s.langfuse_release or None,
            tracing_enabled=True,
            tracer_provider=TracerProvider(),  # private: never the global provider (see module docstring)
            should_export_span=is_langfuse_span,  # only our own observations; never MAF's `agent_framework` gen_ai spans
            span_exporter=span_exporter,
        )
    except Exception as e:  # noqa: BLE001 - never echo the exception text: it could contain configuration values
        log.warning("langfuse_disabled", reason="client initialisation failed", error_type=type(e).__name__)
        return NOOP_TRACER
    log.info("langfuse_enabled", environment=_environment(s))
    return LangfuseTracer(client, capture_content=s.langfuse_capture_content, content_max_chars=s.langfuse_content_max_chars)
