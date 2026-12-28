"""Paging and de-duplication of retrieved passages (pure). A passage is identified by a character range of one immutable output
version, so what was already delivered can be cut out of it exactly."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True)
class Paging:
    cursor: tuple[int, int] = (0, 0)  # (position in the ordered passages, page number)
    around: int = 0
    max_tokens: int | None = None

    @property
    def offset(self) -> int:
        return self.cursor[0]

    @property
    def page(self) -> int:
        return self.cursor[1]


def parse_cursor(value: str | None) -> tuple[int, int]:
    try:
        offset, page = str(value or "0.0").split(".", 1)
        return max(0, int(offset)), max(0, int(page))
    except ValueError:
        return 0, 0


def slices(candidate: tuple[Any, str, float], limit: int) -> list[tuple[Any, str, float]]:
    """A passage longer than a page is returned in line-aligned slices, each labelled with its own range."""
    part, match_type, score = candidate
    if part.end - part.start <= limit:
        return [candidate]
    out, start, n = [], part.start, 0
    while start < part.end:
        end = min(part.end, start + limit)
        if end < part.end and (newline := part.source.content.rfind("\n", start + 1, end)) > start:
            end = newline + 1
        out.append((replace(part, id=f"{part.id}#{n}", start=start, end=end), match_type, score))
        start, n = end, n + 1
    return out


def _says_something(text: str) -> bool:
    """Blank space, punctuation and bare headings left over between delivered ranges are not new information."""
    return any(any(c.isalnum() for c in line) and not line.lstrip().startswith("#") for line in text.splitlines())


def undelivered(content: str, start: int, end: int, delivered: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The parts of [start, end) that are not inside `delivered` (sorted, merged ranges)."""
    gaps, position = [], start
    for a, b in delivered:
        if b <= position or a >= end:
            continue
        if a > position:
            gaps.append((position, a))
        position = b
    if position < end:
        gaps.append((position, end))
    out = []
    for a, b in gaps:
        text = content[a:b]
        a, b = a + len(text) - len(text.lstrip("\r\n")), b - (len(text) - len(text.rstrip()))
        if a < b and _says_something(content[a:b]):
            out.append((a, b))
    return out
