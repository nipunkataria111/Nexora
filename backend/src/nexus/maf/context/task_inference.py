"""What the receiving agent is trying to accomplish (pure, deterministic, no model call).

Task inference answers "what is this agent doing now"; requirement extraction (`requirements`) then answers "which information of
the upstream outputs does that need". The two are separate: an agent's instructions help identify its task, but a sentence of
them is never a requirement every upstream output must satisfy.

Sources, strongest first: an explicit task override (optional, advanced); the receiving agent's own instructions, once role
sentences are set aside and only if they are specific; the workflow request; agent name and dependency keys (used to check that
the sources agree, never as requirements). Confidence comes from measurable signals, not from a model's opinion of itself:
  high    the task is stated and specific, and where two sources state it they agree
  medium  stated, but broad, or the sources diverge: the caller must be conservative (recoverable omission only, every
          requirement verified present)
  low     nothing specific enough to select by: the whole original is delivered
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from nexus.maf.context import requirements as req
from nexus.maf.context.relevance import _BINDING, _PRODUCES
from nexus.maf.context.search import words

INFERENCE_VERSION = 1
SPECIFIC_MAX = 8  # a text naming more topics than this describes a role, not a task
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_ROLE = re.compile(r"^\W*(?:you are|you're|you will act|act as|as an?|your role|your job is to be|you work as)\b", re.IGNORECASE)
_RANK = {"low": 0, "medium": 1, "high": 2}


@dataclass(frozen=True)
class AgentTaskContext:
    objective: str  # the text the task was inferred from (what requirement extraction and relevance read)
    required_information: tuple[str, ...]
    expected_output: tuple[str, ...]
    constraints: tuple[str, ...]
    source_dependencies: tuple[str, ...]
    confidence: str  # high | medium | low
    inference_method: str  # override | deterministic
    signals: tuple[str, ...]  # why that confidence, for the record (no task wording)

    @property
    def fingerprint(self) -> str:
        raw = json.dumps([self.objective, self.confidence, self.inference_method, list(self.source_dependencies)])
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


def text_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _task_sentences(instructions: str) -> str:
    """Instruction text without its role sentences ("You are an experienced analyst.")."""
    return "\n".join(s for s in _SENTENCE.split(instructions) if s.strip() and not _ROLE.match(s))


def _topics(text: str) -> frozenset[str]:
    return frozenset(w for r in req.extract(text) if not r.terms for w in r.words)


def _count(text: str) -> int:
    return sum(1 for r in req.extract(text) if not r.terms)


def infer(
    request: str,
    instructions: str = "",
    *,
    agent_name: str = "",
    dependency_keys: Sequence[str] = (),
    override: str = "",
) -> AgentTaskContext:
    deps = tuple(dependency_keys)
    if override.strip():
        return _context(override.strip(), deps, "high", "override", ("task_override",))
    own = _task_sentences(instructions)
    own_specific = bool(own.strip()) and 0 < _count(own) <= SPECIFIC_MAX
    asked = req.task_scope(request)
    asked_specific = asked.determined and _count(request) <= SPECIFIC_MAX
    signals: list[str] = []
    if own.strip() and not own_specific:
        signals.append("instructions_broad_ignored")
    if own_specific and asked.determined:
        # agreement: do the request, the instructions, the agent's name or the dependency keys share a topic?
        related = _topics(own) & (
            _topics(request) | frozenset(words(agent_name)) | frozenset(w for k in deps for w in words(k.replace("_", " ")))
        )
        if related:
            return _context(f"{own}\n{request}", deps, "high" if asked_specific else "medium", "deterministic",
                            (*signals, "instructions_and_request_agree"))  # fmt: skip
        return _context(f"{own}\n{request}", deps, "medium", "deterministic", (*signals, "instructions_and_request_diverge"))
    if own_specific:
        return _context(own, deps, "medium", "deterministic", (*signals, "instructions_only"))
    if asked.determined:
        return _context(request, deps, "high" if asked_specific else "medium", "deterministic",
                        (*signals, "request_specific" if asked_specific else "request_broad"))  # fmt: skip
    return _context("", deps, "low", "deterministic", (*signals, "no_specific_task"))


def combine(tasks: Sequence[AgentTaskContext]) -> AgentTaskContext:
    """One context for several agents sharing one delivery: every task's objective, the least confident confidence."""
    if len(tasks) == 1:
        return tasks[0]
    confidence = min((t.confidence for t in tasks), key=_RANK.__getitem__, default="low")
    objective = "\n".join(dict.fromkeys(t.objective for t in tasks if t.objective))
    deps = tuple(dict.fromkeys(k for t in tasks for k in t.source_dependencies))
    return _context(objective, deps, confidence, "deterministic", ("combined_agents",))


def _context(objective: str, deps: tuple[str, ...], confidence: str, method: str, signals: Sequence[str]) -> AgentTaskContext:
    found = req.extract(objective)
    sentences = [s.strip() for s in _SENTENCE.split(objective) if s.strip()]
    return AgentTaskContext(
        objective,
        tuple(r.text for r in found),
        tuple(s[:120] for s in sentences if _PRODUCES.search(s)),
        tuple(s[:120] for s in sentences if _BINDING.search(s)),
        deps,
        confidence if objective else "low",
        method,
        tuple(signals),
    )
