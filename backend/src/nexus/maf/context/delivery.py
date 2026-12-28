"""One consumer's representation of one dependency (pure): which ranges of the originals it gets, how that reads, and the key
under which the same decision is reused.

A plan holds character ranges and statuses only, never output text, so it can be stored with the run and rendered again from
the immutable originals: a resumed run, or another step with the same task, configuration and capabilities, decides nothing
twice.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from nexus.maf.context import planner, requirements, selection
from nexus.maf.context.engine import Dependency
from nexus.maf.context.model_assist import Full, Record
from nexus.maf.prompt_metrics import estimated_tokens

# the telemetry a stored plan brings back with it
_KEPT_FIELDS = (
    "requirements", "contradictions", "retrieved_tokens", "retrieval_calls", "handoff_method", "handoff_validation",
    "handoff_tokens", "task_needs", "fallback_reason", "relevance_judge",
)  # fmt: skip


@dataclass(frozen=True)
class Plan:
    kept: dict[str, list[tuple[int, int]]]  # version id -> delivered ranges
    tool: bool  # the consumer may fetch what was left out
    incomplete: bool
    absent: tuple[str, ...] = ()  # exact terms of the task that no upstream value of the step mentions


def cache_key(d: Dependency, *material: Any) -> str:
    """Source versions and their content, plus everything the decision depends on (task, settings, capabilities, room)."""
    sources = [[o["output_version_id"], o.get("content_hash", "")] for o in d.outputs]
    raw = json.dumps(["delivery", selection.STRATEGY_VERSION, d.key, sources, *material], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def stored_form(plan: Plan, record: Record) -> dict[str, Any]:
    values = asdict(record)
    return {"plan": asdict(plan), "record": {k: values[k] for k in _KEPT_FIELDS}}


def restore(stored: Mapping[str, Any], docs: Sequence[planner.Doc], record: Record) -> Plan | None:
    """The stored plan, or None when it does not fit these originals."""
    try:
        data = stored["plan"]
        kept = {d.version_id: [(a, b) for a, b in data["kept"][d.version_id]] for d in docs}
        if any(not 0 <= a <= b <= len(d.content) for d in docs for a, b in kept[d.version_id]):
            return None
        plan = Plan(kept, bool(data["tool"]), bool(data["incomplete"]), tuple(data["absent"]))
        for name in _KEPT_FIELDS:
            setattr(record, name, stored["record"][name])
    except (KeyError, TypeError, ValueError):
        return None
    return plan


def _notes(plan: Plan, record: Record) -> list[str]:
    notes = []
    for c in record.contradictions:
        where = f' (section "{c["section"]}")' if c.get("section") else ""
        values = "; ".join(c["values"])
        notes.append(
            f'Note: the original states different values for "{c["label"]}"{where}: {values}. Say so; do not pick one silently.'
        )
    if plan.absent:
        notes.append(f"Note: this earlier output does not mention {', '.join(plan.absent[:10])}. Do not invent it.")
    if plan.incomplete:
        missing = [r["requirement"] for r in record.requirements if r["missing"]]
        notes.append(
            "INCOMPLETE: not everything your task needs is below"
            + (f" (still missing for: {'; '.join(missing)[:300]})" if missing else "")
            + (". Retrieve it or say it is unknown; do not guess." if plan.tool else ". Say it is unknown; do not guess.")
        )
    return notes


def render(d: Dependency, docs: Sequence[planner.Doc], plan: Plan, record: Record) -> tuple[str, dict[str, Any] | None, int]:
    """(text to send, retrieval grant or None, characters left out). Raises Full when a valid excerpt cannot be built."""
    rendered, present, omitted, left_out = [], [], 0, []
    ranges: dict[str, list[list[int]]] = {}
    original = retained = 0  # meaningful (non-whitespace) characters of the originals, and of those delivered
    retained_chars = 0  # all characters of the originals present in the result, for token accounting
    for n, doc in enumerate(docs):
        prefix = f"o{n}." if len(docs) > 1 else ""
        everything = [(0, len(doc.content))]
        json_doc = doc.analysis.kind == "json"
        original += selection.meaningful_chars(doc.content, everything, structure=json_doc)
        if not doc.analysis.units:  # code, or a structure that cannot be taken apart: whole
            rendered.append(f"{doc.heading}{doc.content}")
            ranges[doc.version_id] = [[0, len(doc.content)]]
            present.append(f"{prefix}s0")
            retained += selection.meaningful_chars(doc.content, everything, structure=json_doc)
            retained_chars += len(doc.content)
            continue
        kept = plan.kept[doc.version_id]
        if doc.analysis.kind == "json":
            kept = selection.whole_units(doc.analysis, kept)
        text = selection.assemble(doc.content, doc.analysis, kept, prefix=prefix, source=d.key if plan.tool else None)
        problem = selection.invalid_reason(doc.content, doc.analysis, kept, text)
        if problem:
            raise Full(problem)
        omitted += len(doc.content) - sum(b - a for a, b in requirements.merge(kept))
        present_ranges = selection.retained_ranges(doc.content, doc.analysis, kept)
        retained += selection.meaningful_chars(doc.content, present_ranges, structure=json_doc)
        retained_chars += sum(b - a for a, b in present_ranges)
        rendered.append(f"{doc.heading}{text}")
        ranges[doc.version_id] = [list(r) for r in requirements.merge(kept)]
        complete = set(selection.complete_sections(doc.content, doc.analysis, kept))
        present += [f"{prefix}s{u}" for u in sorted(complete)]
        left_out += [f"{prefix}s{u.id}" for u in doc.analysis.units if u.id not in complete]  # wholly or partly
    result = "\n\n".join([*_notes(plan, record), *rendered])
    record.omitted_sections, record.incomplete = left_out[:200], plan.incomplete
    # content-based, not section-based: what of the ORIGINAL is in the result, against everything the generated text adds
    record.retention_ratio = (retained / original) if original else 1.0
    record.meaningful_omitted_chars = original - retained
    record.retained_original_tokens = estimated_tokens(retained_chars)
    record.excerpt_overhead_tokens = estimated_tokens(max(0, len(result) - retained_chars))
    if not plan.tool:
        return result, None, omitted
    grant = {
        "outputs": [{"output_version_id": o["output_version_id"], "content_hash": o["content_hash"]} for o in d.outputs],
        "complete": False,
        "present": present,
        "ranges": ranges,
    }
    return result, grant, omitted
