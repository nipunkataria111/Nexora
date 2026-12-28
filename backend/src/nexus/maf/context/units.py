"""Output analysis (pure): split any agent output into parts that can be kept or left out WITHOUT rewriting anything.

Every `Unit` is a character range of the original, so whatever is built from units is verbatim and traceable. Nothing assumes
a role or a template: Markdown is cut at headings (or blank lines), JSON at its top-level members, and text that looks like
source code is never cut at all.
"""

import json
import re
from dataclasses import dataclass

from nexus.maf.context.handoff import detect_content_type

MIN_UNITS = 4  # fewer parts than this leaves nothing meaningful to choose between
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_CODE_LINE = re.compile(
    r"[;{}]\s*$|^\s*(?:def |class |import |from \S+ import |function |const |let |var |public |private |#include|return\b"
    r"|SELECT\b|INSERT\b|UPDATE\b|DELETE\b|CREATE\b|ALTER\b|WITH\b|FROM\b|WHERE\b|JOIN\b|GROUP BY\b|ORDER BY\b)"
)
_SPACE = re.compile(r"\s*")


@dataclass(frozen=True)
class Block:
    """Lines between blank lines; a fenced code block is never split, and a heading is a block of its own."""

    start: int
    end: int  # without the trailing newline
    level: int = 0  # heading level, 0 = not a heading
    title: str = ""
    has_code: bool = False


@dataclass(frozen=True)
class Unit:
    id: int
    start: int
    end: int
    title: str
    parents: tuple[tuple[int, int], ...] = ()  # (start, end) of the enclosing heading lines
    has_code: bool = False


@dataclass(frozen=True)
class Analysis:
    kind: str  # "json" | "markdown" | "text" | "code"
    units: tuple[Unit, ...] = ()
    container: str = ""  # JSON only: "{" or "["


def blocks(text: str) -> list[Block]:
    found: list[Block] = []
    start: int | None = None
    end = offset = 0
    fence = ""
    code = False

    def close() -> None:
        nonlocal start, code
        if start is not None:
            found.append(Block(start, end, has_code=code))
        start, code = None, False

    for line in text.splitlines(keepends=True):
        body, here = line.rstrip("\r\n"), offset
        offset += len(line)
        marker = _FENCE.match(body)
        if fence:
            end = here + len(body)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and body.strip() == marker[1]:
                fence = ""
            continue
        heading = None if marker else _HEADING.match(body)
        if heading:
            close()
            found.append(Block(here, here + len(body), len(heading[1]), heading[2]))
        elif not body.strip():
            close()
        else:
            if start is None:
                start, code = here, body.startswith(("    ", "\t"))
            end = here + len(body)
            if marker:
                fence, code = marker[1], True
    close()
    return found


def looks_like_code(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and sum(1 for line in lines if _CODE_LINE.search(line)) / len(lines) > 0.4


def _first_line(text: str) -> str:
    return text.strip().split("\n", 1)[0][:80]


def _section_units(text: str, found: list[Block]) -> tuple[Unit, ...]:
    """One unit per heading with the text up to the next heading; text before the first heading is its own unit."""
    units: list[Unit] = []
    stack: list[Block] = []
    group: list[Block] = []

    def close() -> None:
        if group:
            head = group[0]
            parents = tuple((h.start, h.end) for h in stack if head.level and h.level < head.level)
            title = head.title if head.level else _first_line(text[head.start : head.end])
            units.append(Unit(len(units), head.start, group[-1].end, title, parents, any(b.has_code for b in group)))
            if head.level:
                stack[:] = [h for h in stack if h.level < head.level] + [head]

    for block in found:
        if block.level:
            close()
            group = []
        group.append(block)
    close()
    return tuple(units)


def _block_units(text: str, found: list[Block]) -> tuple[Unit, ...]:
    units: list[Unit] = []
    stack: list[Block] = []
    for b in found:
        if b.level:
            stack = [h for h in stack if h.level < b.level] + [b]
            continue
        title = _first_line(text[b.start : b.end])
        parents = tuple((h.start, h.end) for h in stack)
        units.append(Unit(len(units), b.start, b.end, title, parents, b.has_code))
    return tuple(units)


def _json_units(text: str) -> Analysis:
    """Top-level members (or items) as ranges of the original text, so values keep their exact spelling and type."""
    decoder = json.JSONDecoder()

    def skip(i: int) -> int:
        return _SPACE.match(text, i).end()

    i = skip(0)
    container = text[i : i + 1]
    if container not in ("{", "["):
        return Analysis("json")
    i = skip(i + 1)
    units: list[Unit] = []
    keys: set[str] = set()
    while i < len(text) and text[i] not in "}]":
        start = i
        title = f"item {len(units)}"
        if container == "{":
            title, i = decoder.raw_decode(text, i)
            if title in keys:  # repeated keys: which one counts depends on the reader, so nothing is taken apart
                return Analysis("json", container=container)
            keys.add(title)
            i = skip(skip(i) + 1)  # past ":"
        _, i = decoder.raw_decode(text, i)
        units.append(Unit(len(units), start, i, str(title)[:80]))
        i = skip(i)
        if text[i : i + 1] == ",":
            i = skip(i + 1)
    return Analysis("json", tuple(units), container)


def analyze(text: str) -> Analysis:
    content_type = detect_content_type(text)
    if content_type == "application/json":
        return _json_units(text)
    if content_type == "text/plain" and looks_like_code(text):
        return Analysis("code")
    found = blocks(text)
    sections = _section_units(text, found)
    units = sections if len(sections) >= MIN_UNITS else _block_units(text, found)
    return Analysis("markdown" if content_type == "text/markdown" else "text", units)
