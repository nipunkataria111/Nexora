"""Context engine: what an agent step's request starts with, and which stored outputs that data came from.

A step's `reads` ("Reads from") is the only thing that selects upstream data; there is no second dependency graph. What of a
large agent output is sent is decided by `compaction`; references and metadata travel alongside, and the originals never change.

Recording and looking up handoffs is bookkeeping: a failure is logged (by type, never content) and the step goes on with the
value held in workflow state.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import structlog
from agent_framework import Message

from nexus.domain.untrusted import wrap
from nexus.maf.context.handoff import link, linked_outputs, state_key

log = structlog.get_logger()
RETRIEVAL_PROPERTY = "nexus_retrieval"  # message property carrying what the step may retrieve; never sent to a model
STEP_INPUT_PROPERTY = "nexus_step_input"  # marks the first message of a new execution of a step
UNAVAILABLE = "(NOT AVAILABLE: no value could be obtained for this input. Its content is unknown: do not assume or invent it.)"


class OutputStore(Protocol):
    """Durable output versions and handoffs of ONE run."""

    async def record(self, step_key: str, agent_id: str, content: str) -> dict[str, Any]:
        """Keep the original and its handoff; the same content for the same source is not stored twice. Returns a reference."""

    async def handoffs(self, output_version_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Handoff envelopes of this run's versions, creating any that are missing from the stored original."""

    async def sources(self, output_version_ids: Sequence[str]) -> list["SourceOutput"]:
        """The originals and their structured handoffs, in the order asked."""


@dataclass(frozen=True)
class Producer:
    step_key: str
    agent_id: str


@dataclass(frozen=True)
class SourceOutput:
    """One stored original with its structured handoff (None: not stored; it is rebuilt from the original)."""

    version_id: str
    content: str
    step_key: str = ""
    handoff: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Dependency:
    key: str
    text: str
    outputs: tuple[Mapping[str, Any], ...] = ()  # references to the original output versions
    handoffs: tuple[Mapping[str, Any], ...] = ()
    duplicate_of: str | None = None  # an earlier read key that already carries this same output
    sent: str | None = None  # set by compaction when the model is given less than `text`
    retrieval: Mapping[str, Any] | None = None  # set when this step may fetch parts of the original(s)
    sources: tuple[SourceOutput, ...] = ()
    report: Mapping[str, Any] | None = None  # what was delivered, why, and how complete it is
    unavailable: bool = False  # the read key holds no value

    @property
    def content(self) -> str:
        if self.unavailable:
            return UNAVAILABLE
        if self.duplicate_of is not None:
            return f'(same output as "{self.duplicate_of}" above; not repeated)'
        return self.text if self.sent is None else self.sent


class ContextEngine:
    def __init__(self, store: OutputStore | None = None, producers: Mapping[str, Producer] | None = None) -> None:
        """`producers`: read keys with exactly one possible writer, a single-agent step. Only for those can an output that was
        never recorded (a run checkpointed before handoffs existed, or a failed write) be recovered from workflow state."""
        self._store, self._producers = store, dict(producers or {})

    async def record(self, step_key: str, outputs: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
        """`outputs`: (agent id, complete reply) of a successful step. All references, or none: a partial list would claim
        that a joined value came from fewer outputs than it did."""
        if self._store is None:
            return []
        refs: list[dict[str, Any]] = []
        for agent_id, content in outputs:
            try:
                refs.append(await self._store.record(step_key, agent_id, content))
            except Exception as e:  # noqa: BLE001 - the reply is already in workflow state; never fail the step over this
                log.warning("agent_output_not_recorded", step_key=step_key, error_type=type(e).__name__)
        return refs if len(refs) == len(outputs) else []

    def link(
        self, set_state: Callable[[str, Any], None], keys: Sequence[str], value: str, refs: Sequence[dict[str, Any]]
    ) -> None:
        if refs:
            for key in keys:
                set_state(state_key(key), link(value, refs))

    async def resolve(
        self,
        reads: Sequence[str],
        get_state: Callable[[str], Any],
        set_state: Callable[[str, Any], None],
        as_text: Callable[[Any], str],
        deliver: Callable[[list[Dependency]], Awaitable[list[Dependency]]] | None = None,  # the receiving task's selection
    ) -> list[Dependency]:
        """One dependency per read key, in `reads` order. The same stored output is sent once, however many keys hold it. With
        `deliver`, each comes back carrying the handoff representation chosen for the receiving task."""
        found: list[Dependency] = []
        first_key: dict[tuple[str, tuple[str, ...]], str] = {}
        for key in dict.fromkeys(reads):
            value = get_state(key)
            refs = linked_outputs(get_state(state_key(key)), value)
            producer = self._producers.get(key)
            if not refs and producer and isinstance(value, str) and value:
                refs = tuple(await self.record(producer.step_key, [(producer.agent_id, value)]))
                self.link(set_state, [key], value, refs)
            text, duplicate_of = as_text(value), None
            if refs:
                identity = (text, tuple(sorted(r["output_version_id"] for r in refs)))
                duplicate_of = first_key.get(identity)
                first_key.setdefault(identity, key)
            handoffs, sources = await self._handoffs(key, refs)
            found.append(Dependency(key, text, refs, handoffs, duplicate_of, sources=sources, unavailable=value is None))
        return found if deliver is None else await deliver(found)

    async def dependency(
        self, key: str, text: str, step_key: str, agent_id: str, refs: Sequence[Mapping[str, Any]] | None = None
    ) -> Dependency:
        """One upstream reply that has no workflow-state key (a message another participant of an orchestration wrote): kept as
        an original, with its handoff, exactly like a graph step's output. Without a store it is a plain value, sent whole.
        `refs`: the original's references when the caller has already kept it."""
        if refs is None:
            refs = await self.record(step_key, [(agent_id, text)])
        refs = tuple(refs)
        handoffs, sources = await self._handoffs(key, refs)
        return Dependency(key, text, refs, handoffs, None, sources=sources)

    async def _handoffs(
        self, key: str, refs: Sequence[Mapping[str, Any]]
    ) -> tuple[tuple[Mapping[str, Any], ...], tuple[SourceOutput, ...]]:
        if self._store is None or not refs:
            return (), ()
        ids = [r["output_version_id"] for r in refs]
        handoffs: tuple[Mapping[str, Any], ...] = ()
        sources: tuple[SourceOutput, ...] = ()
        try:
            handoffs = tuple(await self._store.handoffs(ids))
            sources = tuple(await self._store.sources(ids))
        except Exception as e:  # noqa: BLE001 - without them the original in workflow state is sent
            log.warning("handoff_unavailable", read_key=key, error_type=type(e).__name__)
        return handoffs, sources

    @staticmethod
    def message(d: Dependency, *, accumulate: bool = False) -> Message:
        """One delimited upstream value as its own message: data, not instructions. `accumulate`: the grant it carries adds to
        what the receiving agent may already retrieve (a long conversation) instead of replacing it (a new step execution)."""
        grant = None if d.retrieval is None else {**d.retrieval, **({"accumulate": True} if accumulate else {})}
        marks = {} if grant is None else {"additional_properties": {RETRIEVAL_PROPERTY: grant}}
        return Message("user", [wrap(d.key, d.content)], **marks)

    def messages(self, instruction: str, dependencies: Sequence[Dependency], labels: Sequence[str] = ()) -> list[Message]:
        parts = [Message("user", [instruction], additional_properties={STEP_INPUT_PROPERTY: True})]
        parts += [self.message(d) for d in dependencies]  # each upstream value is its own delimited message
        if labels:
            parts.append(Message("user", ["Answer with exactly one of these labels and nothing else: " + ", ".join(labels)]))
        return parts
