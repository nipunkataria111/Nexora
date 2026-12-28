"""Tracing port: what the worker and the MAF integration need from an observability backend (Langfuse today).

Implementations MUST never raise into the caller and never block on the network: a tracing failure is logged and ignored,
because observability is never a dependency of a successful run. `NOOP_TRACER` is used when tracing is disabled.
"""

from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext
from typing import Any, Literal, Protocol

ObservationKind = Literal["span", "agent", "generation", "tool", "chain", "event"]
Level = Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"]


class Observation(Protocol):
    def child(
        self,
        name: str,
        kind: ObservationKind = "span",
        *,
        metadata: Mapping[str, Any] | None = None,
        model: str | None = None,
        input: Any = None,  # noqa: A002 - mirrors the backend's field name
    ) -> "Observation": ...

    def update(
        self,
        *,
        metadata: Mapping[str, Any] | None = None,
        output: Any = None,
        usage: Mapping[str, int] | None = None,
        cost: Mapping[str, float] | None = None,
        level: Level | None = None,
        status_message: str | None = None,
    ) -> None: ...

    def event(self, name: str, *, metadata: Mapping[str, Any] | None = None, level: Level | None = None) -> None: ...

    def end(self) -> None: ...


class Tracer(Protocol):
    enabled: bool
    capture_content: bool

    def run_trace(
        self,
        *,
        run_id: str,
        name: str,
        metadata: Mapping[str, Any],
        user_id: str | None,
        tags: list[str],
    ) -> AbstractContextManager[Observation]:
        """Context manager yielding the root observation of ONE execution attempt of a run. Every attempt of the same run (first
        pass, HITL resume, re-delivery) lands in the SAME trace (trace id derived from the run id)."""
        ...

    def mask(self, value: Any) -> Any:
        """Content prepared for export (only called when capture_content is on): redacted and truncated."""
        ...

    def flush(self) -> None: ...
    def shutdown(self) -> None: ...


class NoopObservation:
    def child(self, name: str, kind: ObservationKind = "span", **_: Any) -> "NoopObservation":
        return self

    def update(self, **_: Any) -> None:
        return None

    def event(self, name: str, **_: Any) -> None:
        return None

    def end(self) -> None:
        return None


NOOP_OBSERVATION = NoopObservation()


class NoopTracer:
    enabled = False
    capture_content = False

    def run_trace(self, **_: Any) -> AbstractContextManager[Observation]:
        return nullcontext(NOOP_OBSERVATION)

    def mask(self, value: Any) -> Any:
        return None

    def flush(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


NOOP_TRACER = NoopTracer()
