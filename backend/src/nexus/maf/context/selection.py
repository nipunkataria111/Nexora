"""Building and checking a consumer-specific representation of one original (pure).

A representation is a set of character ranges of the original, copied out unchanged, with every omission announced. A model
may only say WHICH numbered parts the receiving agent needs; it never writes any of the text.
"""

import json
from collections.abc import Sequence, Set

from nexus.domain.untrusted import neutralise
from nexus.maf.context.requirements import merge
from nexus.maf.context.units import Analysis, Unit

STRATEGY_VERSION = 4  # part of the cache key: raise it whenever parts are split, kept or assembled differently
SMALL_MEMBER_CHARS = 300  # a JSON member this small is cheaper to keep than to fetch


def outline(text: str, analysis: Analysis, kept: Set[int], excerpt_chars: int) -> str:
    lines = []
    for u in analysis.units:
        head = f"[{u.id}] {u.title} ({u.end - u.start} characters)"
        if u.id in kept:
            lines.append(f"{head} - already kept")
            continue
        excerpt = " ".join(text[u.start : u.end].split())[:excerpt_chars]
        lines.append(f"{head}\n    {excerpt}")
    return neutralise("\n".join(lines))


def parse_object(reply: str) -> dict | None:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        found = json.loads(reply[start : end + 1])
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def parse_choice(reply: str, analysis: Analysis) -> frozenset[int] | None:
    """The ids in the model's {"keep": [...]} answer; None = not a usable answer (the whole output is then sent)."""
    choice = (parse_object(reply) or {}).get("keep")
    if not isinstance(choice, list) or not choice:
        return None
    if any(type(i) is not int or not 0 <= i < len(analysis.units) for i in choice):
        return None
    return frozenset(choice)


def whole_units(analysis: Analysis, ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """JSON stays valid only member by member: any range inside a member keeps the whole member (and small ones stay)."""
    return merge(
        (u.start, u.end)
        for u in analysis.units
        if u.end - u.start <= SMALL_MEMBER_CHARS or any(a < u.end and u.start < b for a, b in ranges)
    )


def _inside(u: Unit, ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    return [(max(a, u.start), min(b, u.end)) for a, b in ranges if a < u.end and u.start < b]


def complete_sections(text: str, analysis: Analysis, ranges: Sequence[tuple[int, int]]) -> list[int]:
    """Parts delivered in full: nothing but headings and blank space of them is left outside `ranges`."""
    done = []
    for u in analysis.units:
        position, rest = u.start, []
        for a, b in _inside(u, merge(ranges)):
            rest.append(text[position:a])
            position = b
        rest.append(text[position : u.end])
        if all(not line.strip() or line.lstrip().startswith("#") for piece in rest for line in piece.splitlines()):
            done.append(u.id)
    return done


def assemble(
    text: str,
    analysis: Analysis,
    ranges: Sequence[tuple[int, int]],
    *,
    prefix: str = "",
    source: str | None = None,
) -> str:
    """`ranges`: what to keep. `prefix`: distinguishes section ids of several outputs under one name. `source`: the name to
    retrieve omitted text by, when the reader can."""
    ranges = merge(ranges)
    full = set(complete_sections(text, analysis, ranges))
    header = (
        "(Excerpt for your task: text copied unchanged from the original. What was omitted is unknown to you, not absent "
        "from the source." + (f' It can be retrieved with source_output_id "{source}".)' if source else ")")
    )

    def omitted(units: list[Unit]) -> str:
        return "[omitted: " + "; ".join(" ".join(f"{prefix}s{u.id} {u.title}".split()) for u in units) + "]"

    if analysis.kind == "json":
        kept = [u for u in analysis.units if u.id in full]
        left = [u for u in analysis.units if u.id not in full]
        body = ",".join(text[u.start : u.end] for u in kept)
        closing = "}" if analysis.container == "{" else "]"
        return f"{header}\n{omitted(left)}\n{analysis.container}{body}{closing}"
    parts, gap, shown = [header], [], set()
    for u in analysis.units:
        inside = _inside(u, ranges)
        if not inside and u.id not in full:
            gap.append(u)
            continue
        if gap:
            parts.append(omitted(gap))
            gap = []
        for start, end in u.parents:  # a kept part stays under its headings
            if start not in shown and not any(a <= start < b for a, b in ranges):
                parts.append(text[start:end])
                shown.add(start)
        if u.id in full:
            parts.append(text[u.start : u.end])
            continue
        heading = text[u.start : u.end].split("\n", 1)[0]
        if heading.lstrip().startswith("#") and inside[0][0] > u.start:
            parts.append(heading)
        body = "\n".join(text[a:b] for a, b in inside)
        parts.append(f"{body}\n[partial: more of {prefix}s{u.id} omitted]")
    if gap:
        parts.append(omitted(gap))
    return "\n\n".join(parts)


def retained_ranges(text: str, analysis: Analysis, ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The parts of the ORIGINAL that `assemble` puts in its result: complete parts, the kept ranges of partial ones, and the
    headings a kept part stays under. Everything else in a result (header, markers, notes) is generated, not original."""
    ranges = merge(ranges)
    full = set(complete_sections(text, analysis, ranges))
    present: list[tuple[int, int]] = []
    shown: set[int] = set()
    for u in analysis.units:
        inside = _inside(u, ranges)
        if not inside and u.id not in full:
            continue
        if analysis.kind != "json":
            for start, end in u.parents:
                if start not in shown and not any(a <= start < b for a, b in ranges):
                    present.append((start, end))
                    shown.add(start)
        if u.id in full:
            present.append((u.start, u.end))
            continue
        heading = text[u.start : u.end].split("\n", 1)[0]
        if heading.lstrip().startswith("#") and inside[0][0] > u.start:
            present.append((u.start, u.start + len(heading)))
        present += inside
    return merge(present)


_STRUCTURE = frozenset("{}[],")  # JSON punctuation that assembly rebuilds around kept members


def meaningful_chars(text: str, ranges: Sequence[tuple[int, int]], *, structure: bool = False) -> int:
    """Non-whitespace characters of `text` inside `ranges`. `structure`: JSON punctuation does not count."""
    return sum(1 for a, b in merge(ranges) for c in text[a:b] if not c.isspace() and not (structure and c in _STRUCTURE))


def invalid_reason(text: str, analysis: Analysis, ranges: Sequence[tuple[int, int]], result: str) -> str | None:
    if analysis.kind != "json":
        return None if all(text[a:b] in result for a, b in merge(ranges)) else "not_verbatim"
    try:
        json.loads(result.split("\n", 2)[2])
    except (ValueError, IndexError, RecursionError):
        return "invalid_structure"
    return None


def provenance(analysis: Analysis, ranges: Sequence[tuple[int, int]]) -> dict[str, object]:
    """Character ranges of the source that were delivered, so exactly the rest can be fetched."""
    return {"ranges": [[a, b] for a, b in merge(ranges)], "sections": len(analysis.units)}
