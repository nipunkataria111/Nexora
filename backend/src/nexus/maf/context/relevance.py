"""What ONE downstream task needs of an original, and which parts of its handoff are relevant to it (pure, no model call).

Nothing is kept merely because it is a number, a citation, a risk or a negation. An item of the handoff is kept when it matches
the task, shares a section with something that does, belongs to a category the task asks for, supports a kept claim, or is a
binding constraint or decision (those govern whatever is done next, whatever its topic). Everything else is announced as
omitted and stays retrievable. Whole-document delivery is decided by what the task does with the source, never by the mere
presence of words like "complete", "all" or "review".
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from nexus.maf.context import requirements as req
from nexus.maf.context.contract import CATEGORIES
from nexus.maf.context.planner import Doc

CONTEXT_SECTION_CHARS = 2000  # balanced delivery keeps a relevant section whole up to this size, for its context
_OPENING_CHARS = 600

_NOUNS = (
    "documents?|reports?|outputs?|drafts?|texts?|content|articles?|responses?|answers?|code|files?|contracts?|proposals?"
    "|manuscripts?|submissions?|transcripts?|analysis|material|research|stud(?:y|ies)"
)
_QUALIFIERS = "(?:(?:entire|whole|full|complete|upstream|previous|earlier|original|source|received|above|attached|final) +){0,3}"
# the task works ON the text itself: it cannot be done from a part of it
_TRANSFORM = (
    "(?:proof-?read|copy-?edit|translate|rewrite|re-?format|edit|polish|review|audit|critique|fact-?check|correct|revise"
    "|summari[sz]e|condense|reproduce|consolidate|merge|combine|compile)"
)
_SCOPED = r"(?!'s|’s| +(?:on|about|regarding|concerning|related|relating|for) )"  # "the report on pricing": a part of it
# "review this." or "translate it into French", but not "review this idea"
_BARE = r"(?=\s*(?:[.,;:!?]|$|(?:and|for|before|carefully|into|to|in|using|so|with|as|from)\b))"
_PRODUCES = re.compile(
    r"\b(?:write|produce|create|generate|draft|prepare|build|compose|deliver|output|return|provide|give|make)\b", re.IGNORECASE
)
_EXPLICIT = re.compile(
    r"\b(?:verbatim|word[- ]for[- ]word|line[- ]by[- ]line|character[- ]for[- ]character)\b"
    r"|\bin full\b(?! +(?:sentence|detail|colou?r))"
    r"|\bexactly as (?:written|stated|given|received)\b"
    r"|\b(?:return|reproduce|copy|repeat|output|echo)\b[^.\n]{0,40}\bunchanged\b",
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_GIST = re.compile(
    r"\b(?:brief|short|high[- ]level|quick) +(?:overview|summary) +of\b|\b(?:gist|key takeaways|main points) +(?:of|from)\b", re.I
)
# a task that asks for a KIND of information gets every item of that kind
_CATEGORY_ASKED = {
    "risks": r"\b(?:risks?|caveats?|limitations?|concerns?)\b",
    "evidence": r"\b(?:cite|citations?|sources?|references?|evidence)\b",
    "citations": r"\b(?:cite|citations?|references?)\b",
    "decisions": r"\b(?:decisions?|recommendations?|conclusions?)\b",
    "constraints": r"\b(?:constraints?|requirements?|compliance|guardrails?)\b",
    "assumptions": r"\bassumptions?\b",
    "unresolved_questions": r"\b(?:open questions?|unknowns|unresolved|gaps)\b",
    "facts": r"\b(?:all|every|each)(?: of)?(?: the)? (?:figures?|numbers?|metrics|values|amounts|dates)\b",
}
_BINDING = re.compile(
    r"\b(?:must|shall|never|do not|don't|cannot|can't|mandatory|prohibited|forbidden|decided|decision|approved|rejected)\b", re.I
)
_RULE_TITLE = re.compile(r"\b(?:constraints?|requirements?|rules|guardrails?|decisions?|non-negotiables?)\b", re.I)
_CITATION = re.compile(r"\[(\d{1,3})\]")


@dataclass(frozen=True)
class TaskNeeds:
    complete: str | None  # why the task needs this source whole, or None
    gist: bool  # an overview is what is asked for
    categories: tuple[str, ...]  # handoff categories the task asks for outright

    def as_list(self) -> list[str]:
        if self.complete:
            return ["complete_original"]
        kinds = ["summary"] if self.gist else []
        kinds += [c for c in self.categories]
        return kinds or ["relevant_sections_and_facts"]


def _needs_complete(task: str, read_key: str) -> str | None:
    named = "|".join(re.escape(w) for w in re.split(r"[_\W]+", read_key) if len(w) > 3)
    nouns = f"{_NOUNS}|{named}" if named else _NOUNS
    target = rf"(?:the|this|that|these|those|each|every) +{_QUALIFIERS}(?:\w+ +)?(?:{nouns})\b{_SCOPED}"
    acts_on = re.compile(
        rf"\b{_TRANSFORM}(?: +and +\w+)? +(?:{target}|(?P<it>it|them|this)\b{_BARE})",
        re.IGNORECASE,
    )
    whole = re.compile(
        rf"\b(?:the|this|these) +(?:entire|whole|full|complete) +(?:\w+ +){{0,2}}?(?:{nouns})\b{_SCOPED}"
        rf"|\beverything +(?:in|from) +(?:the|this)\b"
        rf"|\b(?:every|each) +(?:section|line|part|clause|paragraph) +(?:of|in) +(?:the|this)\b"
        rf"|\ball +(?:of +)?(?:the +)?(?:details|content|contents|points|findings|sections) +(?:in|of|from) +(?:the|this)\b",
        re.IGNORECASE,
    )
    for sentence in _SENTENCE.split(task):
        if _EXPLICIT.search(sentence):
            return "task_asks_for_the_exact_text"
        found = acts_on.search(sentence)
        # "write a plan and review it": "it" is the agent's own work, not the source
        if found and not (found["it"] and _PRODUCES.search(sentence[: found.start()])):
            return "task_works_on_the_whole_source"
        found = whole.search(sentence)
        if found and not _PRODUCES.search(sentence[: found.start()]):  # "write the full report" asks for a long ANSWER
            return "task_names_the_whole_source"
    return None


def classify(task: str, read_key: str = "") -> TaskNeeds:
    categories = tuple(name for name, p in _CATEGORY_ASKED.items() if re.search(p, task, re.IGNORECASE))
    return TaskNeeds(_needs_complete(task, read_key), bool(_GIST.search(task)), categories)


def _unit_of(doc: Doc, start: int) -> int:
    return next((u.id for u in doc.analysis.units if u.start <= start < u.end), -1)


def _lead_ins(doc: Doc, kept: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """ "Discounts for annual plans:" belongs to the line under it: a value is not delivered without what it is a value of."""
    wanted = {a for a, _ in kept}
    out = []
    for previous, part in zip(doc.parts, doc.parts[1:], strict=False):
        if (
            part.start in wanted
            and previous.unit == part.unit
            and doc.content[previous.start : previous.end].rstrip().endswith(":")
        ):
            out.append((previous.start, previous.end))
    return out


def _cited(doc: Doc, kept: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The reference entries behind citation marks that were kept."""
    marks = {m for a, b in kept for m in _CITATION.findall(doc.content[a:b])}
    if not marks:
        return []
    entry = re.compile(rf"^\s*(?:[-*+]\s+)?\[(?:{'|'.join(sorted(marks))})\]")
    return [(s.start, s.end) for s in doc.parts if entry.match(doc.content[s.start : s.end])]


def opening(doc: Doc) -> list[tuple[int, int]]:
    first = doc.analysis.units[0] if doc.analysis.units else None
    if first and doc.analysis.kind != "json" and first.end - first.start <= _OPENING_CHARS:
        return [(first.start, first.end)]  # the title or opening says what the document is
    return []


def select(
    doc: Doc,
    wanted: Sequence[req.Requirement],
    needs: TaskNeeds,
    *,
    balanced: bool,
    preserve_values: bool,
) -> tuple[list[tuple[int, int]], bool]:
    """(ranges of the handoff relevant to this task, whether anything tied them to the task). What the task requires and the
    handoff does not hold is NOT added here: the planner detects and retrieves it."""
    items = [(c, i["start"], i["end"]) for c in CATEGORIES for i in doc.handoff.get(c) or []]
    matched: set[tuple[int, int]] = set()
    for _, a, b in items:
        if any(req.matches(r, doc.content[a:b]) for r in wanted):
            matched.add((a, b))
    titled = {u.id for u in doc.analysis.units if any(not r.terms and req.matches(r, u.title) for r in wanted)}
    relevant = titled | {_unit_of(doc, a) for a, _ in matched}
    rules = {u.id for u in doc.analysis.units if _RULE_TITLE.search(u.title)}
    kept: list[tuple[int, int]] = []
    tied = bool(matched or titled)
    for category, a, b in items:
        unit = _unit_of(doc, a)
        if category in needs.categories:
            tied = True
        elif category == "facts" and not preserve_values and (a, b) not in matched:
            continue
        elif (a, b) not in matched and unit not in relevant:
            if category not in ("constraints", "decisions") or not (unit in rules or _BINDING.search(doc.content[a:b])):
                continue
        kept.append((a, b))
    if balanced:
        kept += [(u.start, u.end) for u in doc.analysis.units if u.id in relevant and u.end - u.start <= CONTEXT_SECTION_CHARS]
    kept += opening(doc)
    kept += _lead_ins(doc, kept)
    kept += _cited(doc, kept)
    return req.merge(kept), tied


def digest(doc: Doc) -> list[tuple[int, int]]:
    """A compact overview: the first statement of every part, and the binding constraints and decisions."""
    seen: set[int] = set()
    kept = []
    for s in doc.parts:
        if s.unit not in seen:
            seen.add(s.unit)
            kept.append((s.start, s.end))
    for category in ("constraints", "decisions"):
        kept += [
            (i["start"], i["end"]) for i in doc.handoff.get(category) or [] if _BINDING.search(doc.content[i["start"] : i["end"]])
        ]
    return req.merge([*kept, *opening(doc)])
