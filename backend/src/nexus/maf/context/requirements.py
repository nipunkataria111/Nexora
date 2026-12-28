"""What a downstream task needs, and whether what it was given holds it (pure, no model call).

A requirement is one clause of the request or of the receiving agent's instructions. It is checked against the ORIGINAL: every
statement of the original that matches it has to be in the delivered context, or be fetched into it. A requirement that nothing
in the original matches cannot be checked and is never reported as satisfied.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from nexus.maf.context.contract import Statement
from nexus.maf.context.search import contains, required_terms, words
from nexus.maf.context.units import Analysis

_CLAUSE = re.compile(r"[.;:!?\n,()]+|\band\b|\bor\b|\bthen\b|\bbased on\b|\bincluding\b|\busing\b", re.IGNORECASE)
# words that say what to DO, or that name no information
_GENERIC = frozenset(
    words(
        "you your we our they them their his her act agent assistant task role work job please use make create write produce "
        "provide give show list describe explain analyze analyse compare calculate compute determine identify prepare build "
        "generate draft define find check ensure include answer respond return report output input result information data "
        "detail based above below previous earlier given clear concise short brief detailed professional expert helpful not "
        "only also each every any some other new good best all one two three four five can will should must may need want "
        "into about over under per than then so if when where what which who how why do does done be been being am are is "
        "summarise summarize extract assess evaluate outline highlight discuss examine consider tell"
    )
)
# imperative verbs that are information words elsewhere ("state of the market"): generic only as a clause's first word
_LEADING_VERBS = frozenset(words("state review"))
_MAX_REQUIREMENTS = 40
_WANTS_VALUE = re.compile(
    r"\b(?:price|prices|pricing|cost|costs|revenue|expenses?|profit|margin|budget|amount|total|count|number of|how (?:many|much)"
    r"|date|deadline|percentage|rate|growth)\b",
    re.IGNORECASE,
)
_NO_ANSWER = re.compile(r"\b(?:unknown|tbd|n/a|not (?:yet )?(?:known|available|disclosed|confirmed|reported))\b", re.IGNORECASE)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")
_LABELLED = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)?\*{0,2}([^:|=\n*]{3,80}?)\*{0,2}\s*[:=]\s*(\S.*?)\s*$")


@dataclass(frozen=True)
class Requirement:
    text: str
    words: frozenset[str]
    terms: tuple[str, ...] = ()  # identifiers, dates and amounts named by the task: must be matched exactly


def extract(task: str) -> tuple[Requirement, ...]:
    found: dict[frozenset[str], Requirement] = {}
    terms = required_terms(task)
    for term in terms:
        found[frozenset([term.casefold()])] = Requirement(term, frozenset(), (term,))
    for clause in _CLAUSE.split(task):
        tokens = words(clause)
        if tokens and tokens[0] in _LEADING_VERBS:
            tokens = tokens[1:]
        # the pieces of an identifier ("SKU" of SKU-5) are checked through the exact term, not as keywords that match every SKU
        pieces = frozenset(w for t in terms if contains(clause, t) for w in words(t))
        wanted = frozenset(w for w in tokens if len(w) > 2 and not w.isdigit()) - _GENERIC - pieces
        if wanted and wanted not in found:
            found[wanted] = Requirement(" ".join(clause.split())[:120], wanted)
    return tuple(found.values())[:_MAX_REQUIREMENTS]


@dataclass(frozen=True)
class TaskScope:
    """What the receiving step is asked to do, and nothing else. Only the workflow request (the one task text the engine
    holds; steps have no task field of their own and no "Fields passed") determines it. An agent's general instructions describe
    a role: they never add requirements, never stand in for an empty request, and are not read for whole-source operations."""

    requirements: tuple[Requirement, ...]
    determined: bool  # False: the request names nothing to check, so the scope is unknown (deliver whole)


def task_scope(request: str) -> TaskScope:
    found = extract(request)
    return TaskScope(found, bool(found))


def extract_task(request: str, instructions: Sequence[str] = ()) -> tuple[tuple[Requirement, ...], bool]:
    """(requirements of the request, False). Kept for callers of the earlier API: `instructions` are ignored by design."""
    return task_scope(request).requirements, False


def kind_of(requirement: Requirement) -> str:
    """The TYPE of information a requirement asks for (not a role): exact | numeric | date | conceptual."""
    if requirement.terms:
        return "date" if any(_DATE.search(t) for t in requirement.terms) else "exact"
    return "numeric" if wants_value(requirement) else "conceptual"


@lru_cache(maxsize=50_000)
def _held(text: str) -> frozenset[str]:
    return frozenset(words(text))  # every requirement is checked against every line: tokenise each line once


def matches(requirement: Requirement, text: str, held: frozenset[str] | None = None) -> bool:
    if requirement.terms:
        return any(contains(text, t) for t in requirement.terms)
    present = held if held is not None else _held(text)
    return len(requirement.words & present) * 2 >= len(requirement.words)


def needed_ranges(requirement: Requirement, text: str, analysis: Analysis, parts: Sequence[Statement]) -> list[tuple[int, int]]:
    """Ranges of the original that bear on one requirement: whole sections whose heading names it, else matching lines."""
    ranges: list[tuple[int, int]] = []
    titled = set()
    for u in analysis.units:
        if not requirement.terms and matches(requirement, u.title):
            titled.add(u.id)
            ranges.append((u.start, u.end))
    ranges += [(s.start, s.end) for s in parts if s.unit not in titled and matches(requirement, text[s.start : s.end])]
    return ranges


def covered(ranges: Sequence[tuple[int, int]], delivered: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The ranges that are NOT fully inside what is delivered."""
    return [(a, b) for a, b in ranges if not any(x <= a and b <= y for x, y in delivered)]


def merge(ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def wants_value(requirement: Requirement) -> bool:
    return not requirement.terms and _WANTS_VALUE.search(requirement.text) is not None


def lacks_value(requirement: Requirement, evidence: Sequence[str]) -> bool:
    return wants_value(requirement) and not any(_NUMBER.search(x) for x in evidence)


def status(requirement: Requirement, found: bool, undelivered: bool, evidence: str) -> str:
    """sufficient (available) | partially_sufficient | missing | unverified. `evidence`: the delivered text that matched.
    A matching word is not enough: a task that asks for a figure needs one, and "unknown" is not an answer."""
    if not found:
        return "missing" if requirement.terms else "unverified"
    if undelivered:
        return "partially_sufficient"
    if requirement.words - frozenset(words(evidence)):
        return "partially_sufficient"
    if _WANTS_VALUE.search(requirement.text) and not _NUMBER.search(evidence):
        return "partially_sufficient"
    lines = [x for x in evidence.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    if lines and all(_NO_ANSWER.search(x) for x in lines):
        return "partially_sufficient"
    return "sufficient"


# labels that recur in unrelated sections without naming one fact: only comparable inside the same section
_GENERIC_LABELS = frozenset(
    words(
        "claim problem fix note notes issue status result results example summary risk action step option reason detail details "
        "comment description impact finding recommendation observation item value"
    )
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_VALUE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z$€£₹]{1,12})?")


def _facts(value: str) -> dict[str, set[str]]:
    """unit -> number of ONE stated value, or nothing. "5 days" and "5 hours" are different facts, not different numbers. A value
    that holds several numbers ("2024-07-23", "2024-2030", a numbered list) is not one comparable figure: it is never reported
    as a conflict (the passages stay in the delivery through ordinary selection instead)."""
    found = list(_VALUE.finditer(value))
    if len(found) != 1:
        return {}
    m = found[0]
    return {(m[2] or "").casefold(): {m[1].replace(",", "")}}


def _values(text: str) -> dict[tuple[str, str], dict[str, set[str]]]:
    """(section or "", label) -> unit -> numbers. A generic label ("Claim", "Fix") is keyed by its section: the same word in
    another section is another fact."""
    out: dict[tuple[str, str], dict[str, set[str]]] = {}
    section = ""
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            section = " ".join(heading[1].split()).casefold()
            continue
        found = _LABELLED.match(line)
        if found and _NUMBER.search(found[2]):
            label = " ".join(found[1].split()).casefold()
            generic = all(w in _GENERIC_LABELS for w in words(label))
            held = out.setdefault((section if generic else "", label), {})
            for unit, numbers in _facts(" ".join(found[2].split()).rstrip(".")).items():
                held.setdefault(unit, set()).update(numbers)
    return out


def contradictions(texts: Sequence[str]) -> list[dict[str, Any]]:
    """The same fact (label, and for a generic label its section) stated with different numbers in the same unit, within or
    across originals. Reported, never resolved here."""
    seen: dict[tuple[str, str], dict[str, set[str]]] = {}
    for text in texts:
        for key, units in _values(text).items():
            held = seen.setdefault(key, {})
            for unit, numbers in units.items():
                held.setdefault(unit, set()).update(numbers)
    found = []
    for (section, label), units in seen.items():
        clashing = sorted(f"{n} {u}".strip() for u, numbers in units.items() if len(numbers) > 1 for n in numbers)
        if clashing:
            found.append({"label": label, "section": section, "values": clashing})
    return found[:20]


def unsupported_values(answer: str, sources: Sequence[str]) -> list[str]:
    """Numbers in an answer that appear in no source. A derived value (a calculated percentage) is listed too: it cannot be
    verified by looking it up, so the answer is not marked verified."""
    known = {m.group(0).replace(",", "").rstrip("%") for s in sources for m in _NUMBER.finditer(s)}
    found = [m.group(0).replace(",", "") for m in _NUMBER.finditer(answer)]
    return list(dict.fromkeys(v for v in found if len(v.rstrip("%")) > 1 and v.rstrip("%") not in known))[:20]
