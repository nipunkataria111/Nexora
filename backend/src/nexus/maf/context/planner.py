"""Missing-information detection, backend-managed retrieval and evidence validation for one downstream task (pure).

Starts from what the handoff keeps, compares it with what the task requires, fetches the missing passages from the original
itself (no tool call, so it works with any model), checks that each fetched passage really bears on the requirement, and
records the completeness of every requirement.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from nexus.maf.context import requirements as req
from nexus.maf.context.contract import CATEGORIES, Statement, statements
from nexus.maf.context.handoff import content_hash
from nexus.maf.context.search import rank
from nexus.maf.context.units import Analysis, analyze
from nexus.maf.prompt_metrics import estimated_tokens


@dataclass
class Doc:
    """One original output as one task sees it."""

    version_id: str
    content: str
    heading: str = ""  # what the joined value puts before this output (parallel steps)
    handoff: Mapping[str, Any] = field(default_factory=dict)
    analysis: Analysis = None  # type: ignore[assignment]  # set by __post_init__
    parts: tuple[Statement, ...] = ()
    kept: list[tuple[int, int]] = field(default_factory=list)  # delivered ranges
    fetched: list[tuple[int, int]] = field(default_factory=list)  # of which: added by backend retrieval

    def __post_init__(self) -> None:
        self.analysis = analyze(self.content)
        self.parts = statements(self.content, self.analysis)

    def section(self, start: int) -> str:
        found = next((u.id for u in self.analysis.units if u.start <= start < u.end), 0)
        return f"s{found}"


@dataclass
class Completeness:
    requirements: list[dict[str, Any]]
    retrieved_tokens: int = 0
    retrieval_calls: int = 0  # ranges actually fetched from an original (the reported evidence lists are capped)
    unsatisfied: bool = False  # something the task needs exists in an original and is still not delivered
    checkable: bool = False  # at least one requirement matched something, so omissions could be judged at all


_APPROXIMATE = ("semantic", "keyword_ranked")
_RANKED_TOP = 2


def _ranked(requirement: req.Requirement, docs: Sequence[Doc]) -> list[tuple[Doc, int, int, str]]:
    flat = [(d, s) for d in docs for s in d.parts]
    titles = [{u.id: u.title for u in d.analysis.units} for d in docs]
    names = [t.get(s.unit, "") for d, t in zip(docs, titles, strict=True) for s in d.parts]
    ranking = rank(" ".join(sorted(requirement.words)), [d.content[s.start : s.end] for d, s in flat], names)
    if ranking.method == "exact":
        return []
    return [
        (flat[h.index][0], flat[h.index][1].start, flat[h.index][1].end, "keyword_ranked") for h in ranking.hits[:_RANKED_TOP]
    ]


def _figures_near(needed: Sequence[tuple[Doc, int, int, str]]) -> list[tuple[Doc, int, int]]:
    out: dict[tuple[str, int], tuple[Doc, int, int]] = {}
    for doc, a, _, _ in needed:
        unit = next((u for u in doc.analysis.units if u.start <= a < u.end), None)
        for s in doc.parts:
            if unit and s.unit == unit.id and any(c.isdigit() for c in doc.content[s.start : s.end]):
                out[(doc.version_id, s.start)] = (doc, s.start, s.end)
    return list(out.values())


class _Delivered:
    """What one document already delivers, kept merged and searched by position (a report may have thousands of lines)."""

    def __init__(self, doc: Doc) -> None:
        self.ranges = req.merge(doc.kept)
        self.fields: dict[int, set[str]] = {}
        for name in CATEGORIES:
            for item in doc.handoff.get(name) or []:
                self.fields.setdefault(item["start"], set()).add(name)
        self.content_hash = content_hash(doc.content)

    def holds(self, start: int, end: int) -> bool:
        at = bisect_right(self.ranges, (start, float("inf"))) - 1
        return at >= 0 and self.ranges[at][1] >= end

    def uncovered(self, start: int, end: int) -> int:
        """Characters of [start, end) that are not delivered yet: what fetching the range would actually add."""
        covered = sum(max(0, min(end, b) - max(start, a)) for a, b in self.ranges if a < end and start < b)
        return (end - start) - covered

    def add(self, start: int, end: int) -> None:
        first = bisect_left(self.ranges, (start, 0))
        if first and self.ranges[first - 1][1] >= start:
            first -= 1
        last = first
        while last < len(self.ranges) and self.ranges[last][0] <= end:
            start, end = min(start, self.ranges[last][0]), max(end, self.ranges[last][1])
            last += 1
        self.ranges[first:last] = [(start, end)]


def resolve(
    docs: Sequence[Doc],
    wanted: Sequence[req.Requirement],
    *,
    retrieve: bool,
    budget_tokens: int,
    semantic: Mapping[str, Sequence[tuple[str, int, int]]] | None = None,
) -> Completeness:
    """Mutates `docs[*].kept/fetched`. `semantic`: requirement text -> (version id, start, end) found by meaning, used only
    for requirements that no word of the original matches."""
    result = Completeness([])
    delivered = {d.version_id: _Delivered(d) for d in docs}
    fetched = {d.version_id: set(d.fetched) for d in docs}
    for requirement in wanted:
        needed: list[tuple[Doc, int, int, str]] = []
        for doc in docs:
            for a, b in req.needed_ranges(requirement, doc.content, doc.analysis, doc.parts):
                needed.append((doc, a, b, "exact" if requirement.terms else "keyword"))
        if not needed and not requirement.terms:
            by_id = {d.version_id: d for d in docs}
            needed = [(by_id[v], a, b, "semantic") for v, a, b in (semantic or {}).get(requirement.text, ()) if v in by_id]
        # a ranked guess says nothing about what the task needs, so it does not make omissions judgeable
        result.checkable = result.checkable or bool(needed)
        if not needed and not requirement.terms:  # nothing holds half its words: take the best keyword-ranked statements
            needed = _ranked(requirement, docs)
        references, retrieved, undelivered, handoff_fields, evidence = [], [], [], [], []
        for doc, a, b, method in needed:
            reference = {"output_version_id": doc.version_id, "section_id": doc.section(a), "range": [a, b]}
            have = delivered[doc.version_id]
            if have.holds(a, b):
                if (a, b) not in fetched[doc.version_id]:
                    handoff_fields += have.fields.get(a, ())
            elif retrieve:
                piece = doc.content[a:b]
                tokens = estimated_tokens(have.uncovered(a, b))  # only what is not already delivered is new
                # validated before it counts: it is a range of this version and, unless found by meaning, it states the item
                title = next((u.title for u in doc.analysis.units if u.start <= a < u.end), "")
                relevant = method in _APPROXIMATE or req.matches(requirement, f"{title}\n{piece}")
                if not relevant or result.retrieved_tokens + tokens > budget_tokens:
                    undelivered.append(reference)
                    continue
                doc.kept.append((a, b))
                doc.fetched.append((a, b))
                have.add(a, b)
                fetched[doc.version_id].add((a, b))
                result.retrieved_tokens += tokens
                result.retrieval_calls += 1
                retrieved.append({**reference, "method": method, "content_hash": have.content_hash})
            else:
                undelivered.append(reference)
                continue
            references.append(reference)
            evidence.append(doc.content[a:b])
        state = req.status(requirement, bool(needed), bool(undelivered), "\n".join(evidence))
        if retrieve and needed and not undelivered and state == "partially_sufficient" and req.lacks_value(requirement, evidence):
            # the words matched but the figure is elsewhere in the same section: fetch the section's figures
            for doc, a, b in _figures_near(needed):
                have = delivered[doc.version_id]
                tokens = estimated_tokens(have.uncovered(a, b))
                if have.holds(a, b) or result.retrieved_tokens + tokens > budget_tokens:
                    continue
                doc.kept.append((a, b))
                doc.fetched.append((a, b))
                have.add(a, b)
                fetched[doc.version_id].add((a, b))
                result.retrieved_tokens += tokens
                result.retrieval_calls += 1
                reference = {"output_version_id": doc.version_id, "section_id": doc.section(a), "range": [a, b]}
                references.append(reference)
                retrieved.append({**reference, "method": "surrounding_context", "content_hash": have.content_hash})
                evidence.append(doc.content[a:b])
            state = req.status(requirement, True, False, "\n".join(evidence))
        if needed and any(m in _APPROXIMATE for *_, m in needed) and state == "sufficient":
            state = "unverified"  # similar meaning or a few shared words are not proof that the value is there
        # a ranked guess that does not fit is not something the task is known to need
        guess = bool(needed) and all(m == "keyword_ranked" for *_, m in needed)
        result.unsatisfied = result.unsatisfied or (bool(undelivered) and not guess)
        result.requirements.append(
            {
                "requirement": requirement.text,
                "status": state,
                "handoff_fields": sorted(set(handoff_fields)),
                "source_references": references[:20],
                "retrieved_evidence": retrieved[:20],
                "missing": undelivered[:20],
            }
        )
    return result
