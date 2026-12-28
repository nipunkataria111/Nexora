"""Validation of a CompactHandoff against the immutable originals (pure, no model call).

A handoff is accepted as complete only when every mandatory requirement is satisfied and no check failed. Anything the checks
cannot establish is reported as unverified; it is never counted as satisfied. On failure the caller repairs (bounded) or sends
the whole original; this module only decides and explains.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from nexus.maf.context import requirements as req
from nexus.maf.context.compact_handoff import CompactHandoff, HandoffItem
from nexus.maf.context.handoff import content_hash
from nexus.maf.context.search import contains, words

POLICY_VERSION = "1"
_QUANTITY = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z$€£₹]{1,12})?")
_HEDGE = re.compile(
    r"\b(?:estimat\w*|assum\w*|approx\w*|expected|projected|forecast\w*|roughly|about|around|may|might|could|likely|probably|"
    r"suggest\w*|recommend\w*|propos\w*|target\w*|plan(?:ned)?)\b",
    re.I,
)
_UNKNOWN = re.compile(r"\b(?:unknown|tbd|n/a|not (?:yet )?(?:known|available|disclosed|confirmed|reported|stated))\b", re.I)
_NEGATION = re.compile(r"\b(?:no|not|never|none|without|lacks?)\b", re.I)
_UNIT_WORDS = {"k": "thousand", "m": "million", "bn": "billion"}


@dataclass(frozen=True)
class Issue:
    check: str  # grounding | exact_value | assumption | contradiction | requirement
    detail: str  # never contains output text beyond a short label
    claim_index: int | None = None


@dataclass
class Validation:
    issues: list[Issue] = field(default_factory=list)
    requirements: list[dict[str, str]] = field(default_factory=list)  # {requirement, status}
    accepted: bool = False

    def failed(self, check: str) -> bool:
        return any(i.check == check for i in self.issues)


def _quantities(text: str) -> set[tuple[str, str]]:
    return {
        (m[1].replace(",", ""), _UNIT_WORDS.get((m[2] or "").casefold(), (m[2] or "").casefold()))
        for m in _QUANTITY.finditer(text)
    }


def _grounding(item: HandoffItem, index: int, sources: Mapping[str, str]) -> list[Issue]:
    issues = []
    if not item.supporting_evidence:
        return [Issue("grounding", "claim has no source reference", index)]
    for e in item.supporting_evidence:
        content = sources.get(e.output_version_id)
        if content is None:
            issues.append(Issue("grounding", "source version does not exist", index))
        elif content_hash(content) != e.content_hash:
            issues.append(Issue("grounding", "source hash changed", index))
        elif not 0 <= e.start < e.end <= len(content):
            issues.append(Issue("grounding", "range outside the original", index))
        elif content[e.start : e.end] != e.source_quote:
            issues.append(Issue("grounding", "quote differs from the original range", index))
    return issues


def _supported(item: HandoffItem, sources: Mapping[str, str]) -> list[Issue]:
    """The cited passage must actually carry the claim's figures, identifiers and units, with the unit it states."""
    evidence = " ".join(e.source_quote for e in item.supporting_evidence)
    held = _quantities(evidence)
    issues = []
    for number, unit in sorted(_quantities(item.claim)):
        if len(number) < 2 and not unit:
            continue  # a lone digit is a count of words, not a figure
        if (
            (number, unit) not in held
            and not (not unit and any(n == number for n, _ in held))
            and not (unit and (number, "") in held)
        ):
            issues.append(Issue("exact_value", f"figure {number} {unit}".strip() + " is not in the cited evidence", None))
    for term in req.required_terms(item.claim):
        if not any(contains(e.source_quote, term) for e in item.supporting_evidence):
            issues.append(Issue("exact_value", f"identifier or date {term} is not in the cited evidence", None))
    return issues


def _assumption(item: HandoffItem) -> list[Issue]:
    evidence = " ".join(e.source_quote for e in item.supporting_evidence)
    out = []
    if item.category in ("key_findings", "decisions") and _HEDGE.search(evidence) and not _HEDGE.search(item.claim):
        if not item.limitations and item.confidence in ("high", "medium"):
            out.append(Issue("assumption", "an estimate, assumption or recommendation is stated as a settled fact or decision"))
    if _UNKNOWN.search(evidence) and not _UNKNOWN.search(item.claim) and _quantities(item.claim):
        out.append(Issue("assumption", "the original says the value is unknown, the claim states one"))
    if (
        _UNKNOWN.search(evidence)
        and _NEGATION.search(item.claim)
        and not _NEGATION.search(evidence)
        and item.category == "key_findings"
    ):
        out.append(Issue("assumption", "missing information is reported as a negative finding"))
    return out


def _contradictions(handoff: CompactHandoff, sources: Mapping[str, str]) -> list[Issue]:
    """Both sides of a genuine conflict in the originals must be among the cited evidence."""
    issues = []
    cited = [e.source_quote for i in handoff.items for e in i.supporting_evidence]
    asked = frozenset(words(" ".join(i.claim for i in handoff.items)))
    for c in req.contradictions(list(sources.values())):
        if not asked & frozenset(words(str(c["label"]))):
            continue  # a conflict that bears on nothing in this handoff
        shown = [v for v in c["values"] if any(str(c["label"]) in q.casefold() and str(v).split()[0] in q for q in cited)]
        if 0 < len(shown) < len(c["values"]):
            issues.append(Issue("contradiction", f'only one side of the conflict on "{c["label"]}" is cited'))
    return issues


def _requirement_status(requirement: req.Requirement, handoff: CompactHandoff) -> str:
    """satisfied | partial | missing | unverified. A shared word is not enough: a figure is asked for, a figure must be there."""
    if requirement.text in handoff.missing_requirements:
        return "missing"
    hits = [
        i
        for i in handoff.items
        if any(req.matches(requirement, t) for t in (i.claim, *(e.source_quote for e in i.supporting_evidence)))
    ]
    if not hits:
        return "missing" if requirement.terms else "unverified"
    evidence = " ".join(e.source_quote for i in hits for e in i.supporting_evidence)
    if requirement.words - frozenset(words(evidence + " " + " ".join(i.claim for i in hits))):
        return "partial"
    if req.lacks_value(requirement, [evidence]):
        return "partial"
    return "satisfied"


def validate(handoff: CompactHandoff, sources: Mapping[str, str], wanted: Sequence[req.Requirement]) -> Validation:
    result = Validation()
    for n, item in enumerate(handoff.items):
        result.issues += _grounding(item, n, sources)
        if not any(i.claim_index == n and i.check == "grounding" for i in result.issues):
            result.issues += [Issue(i.check, i.detail, n) for i in _supported(item, sources) + _assumption(item)]
    result.issues += _contradictions(handoff, sources)
    for r in wanted:
        status = _requirement_status(r, handoff)
        result.requirements.append({"requirement": r.text, "status": status})
        if status != "satisfied":
            result.issues.append(Issue("requirement", f"requirement is {status}"))
    result.accepted = not result.issues and bool(handoff.items) and handoff.schema_version > 0
    return result


def repair_candidates(result: Validation, handoff: CompactHandoff) -> list[int]:
    """Indexes of claims to drop in a bounded repair: only those that failed grounding or exact-value checks. Missing
    requirements are never repaired by dropping anything: they send more of the original."""
    return sorted({i.claim_index for i in result.issues if i.claim_index is not None and i.check in ("grounding", "exact_value")})
