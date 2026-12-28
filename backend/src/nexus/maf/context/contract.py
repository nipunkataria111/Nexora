"""The structured handoff contract (pure).

A handoff says WHERE in one immutable original the facts, decisions, constraints and so on are: every item is a character range,
never rewritten text. So nothing in a handoff can be invented or altered, and each item carries its own source reference.

Items are found structurally first (numbers, dates, identifiers, links, code, tables, headings, JSON keys), which works in any
language, then by cue words. A model may add classifications, again only by naming parts.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from nexus.maf.context.handoff import content_hash
from nexus.maf.context.units import Analysis, Unit, analyze, blocks

HANDOFF_VERSION = 2
CATEGORIES = (
    "facts",
    "decisions",
    "constraints",
    "assumptions",
    "risks",
    "evidence",
    "important_details",
    "unresolved_questions",
    "citations",
)
# without task-aware selection these are all kept; `facts` (values) only when `preserve_values` is on
CRITICAL = ("decisions", "constraints", "assumptions", "risks", "evidence", "important_details", "unresolved_questions")
_LONG_LINE = 400
_SENTENCE = re.compile(r"(?<=[.!?。！？؟।])\s+")
_VALUE = re.compile(r"\d|[$€£₹¥]|\b[a-z]+_[a-z0-9_]+\b")
# numbering is not a value: list markers, heading and table row numbers, citation marks like [3], and reference ids' labels
_NUMBERING = re.compile(r"^\s*(?:[-*+•]\s+)?(?:\|\s*)?(?:\d{1,3}[.)]\s+)|\[\d{1,3}\]", re.MULTILINE)
_LINK = re.compile(r"https?://\S+|\[[^\]\n]+\]\([^)\s]+\)|\[\d{1,3}\]|\bdoi:\S+", re.IGNORECASE)
_CUES: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "constraints": r"\b(?:must|shall|should not|never|do not|don't|cannot|can't|only|unless|except|constraints?"
        r"|requirements?|required|mandatory|prohibited|limit(?:ed|s)?|at (?:most|least)|no (?:more|less) than)\b",
        "decisions": r"\b(?:decision|decided|we (?:will|chose|recommend)|recommend\w*|conclusion|therefore|chosen|selected"
        r"|rejected|approved|agreed)\b",
        "assumptions": r"\b(?:assum\w+|presum\w+|estimat\w+|approximately|roughly|likely)\b",
        "risks": r"\b(?:risks?|warnings?|caveats?|limitations?|danger\w*|threat\w*|fail\w*|concerns?|dependency|dependencies)\b",
        "evidence": r"\b(?:sources?|citations?|references?|according to|survey|study|report(?:ed)? by|evidence)\b",
        "important_details": r"\b(?:no|not|none|without|lack\w*|missing|absent|exception)\b",
        "unresolved_questions": r"\b(?:unknown|unclear|unverified|uncertain\w*|open question|tbd|to be (?:confirmed|decided)"
        r"|not (?:yet )?(?:known|available|confirmed)|conflict\w*)\b",
    }.items()
}


@dataclass(frozen=True)
class Statement:
    """The smallest range that can be kept or left out on its own."""

    unit: int
    start: int
    end: int


def statements(text: str, analysis: Analysis) -> tuple[Statement, ...]:
    """Lines of each part (sentences of a very long line). Code, tables, indented text and JSON members stay whole."""
    found: list[Statement] = []
    for u in analysis.units:
        if analysis.kind == "json":
            found.append(Statement(u.id, u.start, u.end))
            continue
        body = text[u.start : u.end]
        for b in blocks(body):
            start, end = u.start + b.start, u.start + b.end
            chunk = text[start:end]
            lines = chunk.split("\n")
            if b.level:  # a heading is re-added with whatever is kept below it
                continue
            if b.has_code or all(x.lstrip().startswith("|") for x in lines) or any(x.startswith(("    ", "\t")) for x in lines):
                found.append(Statement(u.id, start, end))
                continue
            position = start
            for line in lines:
                if line.strip():
                    found += _sentences(u, text, position, position + len(line))
                position += len(line) + 1
    return tuple(found)


def _sentences(u: Unit, text: str, start: int, end: int) -> list[Statement]:
    if end - start <= _LONG_LINE:
        return [Statement(u.id, start, end)]
    out, position = [], start
    for gap in _SENTENCE.finditer(text, start, end):
        out.append(Statement(u.id, position, gap.start()))
        position = gap.end()
    return [*out, Statement(u.id, position, end)]


def unreadable_language(text: str) -> bool:
    """Mostly non-Latin script: the cue words cannot classify it, so only a model (or nothing) may leave parts out."""
    letters = [c for c in text[:20_000] if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if c > "ɏ") / len(letters) > 0.3


def classify(text: str, title: str) -> list[str]:
    found = [name for name, cue in _CUES.items() if cue.search(text) or (name != "important_details" and cue.search(title))]
    if "```" in text or "~~~" in text:
        found.append("important_details")
    if _LINK.search(text):
        found += ["evidence", "citations"]
    if _VALUE.search(_NUMBERING.sub("", text)):
        found.append("facts")
    return list(dict.fromkeys(found))


def build(
    content: str,
    *,
    source_step_id: str,
    source_output_id: str = "",
    source_output_version: str = "",
    model_parts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The task-independent handoff of one output. `model_parts`: {category: [part numbers]} from a model."""
    analysis = analyze(content)
    items: dict[str, list[dict[str, Any]]] = {c: [] for c in CATEGORIES}
    titles = {u.id: u.title for u in analysis.units}
    for s in statements(content, analysis):
        body = content[s.start : s.end]
        if analysis.kind == "json" and analysis.container == "{":
            body = body.split(":", 1)[-1]  # a member's NAME is not a value to preserve: only what it holds
        for category in classify(body, titles.get(s.unit, "")):
            items[category].append({"section": f"s{s.unit}", "start": s.start, "end": s.end})
    method = "deterministic"
    for category, parts in (model_parts or {}).items():
        if category not in items or not isinstance(parts, list):
            continue
        known = {(i["start"], i["end"]) for i in items[category]}
        for n in parts:
            if type(n) is int and 0 <= n < len(analysis.units):
                u = analysis.units[n]
                if (u.start, u.end) not in known:
                    items[category].append({"section": f"s{n}", "start": u.start, "end": u.end})
                    method = "model_assisted"
    return {
        "handoff_version": HANDOFF_VERSION,
        "source_step_id": source_step_id,
        "source_output_id": source_output_id,
        "source_output_version": source_output_version,
        "task_context": None,  # this record serves every consumer; what each one gets is decided for its task
        **items,
        "sections": [{"id": f"s{u.id}", "title": u.title, "start": u.start, "end": u.end} for u in analysis.units],
        "original_output_ref": source_output_version,
        "content_hash": content_hash(content),
        "metadata": {"method": method, "kind": analysis.kind, "sections": len(analysis.units), "size_chars": len(content)},
    }


def invalid_reason(handoff: Any, content: str) -> str | None:
    """Why a stored handoff must not be trusted for this original, or None."""
    if not isinstance(handoff, Mapping) or handoff.get("handoff_version") != HANDOFF_VERSION:
        return "unknown_handoff_version"
    if handoff.get("content_hash") != content_hash(content):
        return "handoff_content_mismatch"
    for category in CATEGORIES:
        for item in handoff.get(category) or []:
            if not isinstance(item, Mapping):
                return "handoff_malformed"
            a, b = item.get("start"), item.get("end")
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(content):
                return "handoff_range_invalid"
    return None


def critical_ranges(handoff: Mapping[str, Any], *, preserve_values: bool) -> list[tuple[int, int]]:
    wanted = (*CRITICAL, "facts") if preserve_values else CRITICAL
    return [(i["start"], i["end"]) for c in wanted for i in handoff.get(c) or []]


def tokens_of(handoff: Mapping[str, Any]) -> int:
    return len(json.dumps(handoff)) // 4
