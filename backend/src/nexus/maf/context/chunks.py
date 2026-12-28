"""The retrieval index of one output (pure): character ranges of the ORIGINAL, derived from it on demand.

Nothing is stored: an output version never changes, so the same version and `INDEX_VERSION` always give the same index, and a
resumed run rebuilds it. Section `sN` is unit N of `units.analyze`, the numbering an excerpt announces its omissions with.
Code blocks are never cut; JSON is cut only between members; a long table repeats its header; plain prose that has no other
boundary is cut at lines, then sentences.
"""

import re
from dataclasses import dataclass

from nexus.maf.context.units import Analysis, Block, analyze, blocks

INDEX_VERSION = 1
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    section: str  # "s3"
    chunk: str  # "s3.c0"
    start: int
    end: int
    title: str
    context: str = ""  # headings or table header needed to read the range, copied from the original


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    start: int
    end: int
    context: str = ""


@dataclass(frozen=True)
class Index:
    kind: str
    sections: tuple[Section, ...]
    chunks: tuple[Chunk, ...]


def _pack(spans: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    """Join neighbouring ranges while the result stays within `limit`; a single longer range is left whole."""
    packed: list[tuple[int, int]] = []
    for start, end in spans:
        if packed and end - packed[-1][0] <= limit:
            packed[-1] = (packed[-1][0], end)
        else:
            packed.append((start, end))
    return packed


def _lines(text: str, start: int, end: int) -> list[tuple[int, int]]:
    spans, position = [], start
    for line in text[start:end].splitlines(keepends=True):
        spans.append((position, position + len(line.rstrip("\r\n"))))
        position += len(line)
    return spans


def _sentences(text: str, start: int, end: int, limit: int) -> list[tuple[int, int]]:
    spans, position = [], start
    for gap in _SENTENCE.finditer(text, start, end):
        spans.append((position, gap.start()))
        position = gap.end()
    spans.append((position, end))
    return [(a, min(a + limit, b)) for s, b in spans for a in range(s, max(b, s + 1), limit)]


def _prose_pieces(text: str, block: Block, limit: int) -> list[tuple[int, int, str]]:
    """(start, end, context) for one block that is longer than `limit`."""
    if block.has_code:
        return [(block.start, block.end, "")]
    rows = _lines(text, block.start, block.end)
    if len(rows) > 2 and all(text[a:b].lstrip().startswith("|") for a, b in rows):
        header = text[rows[0][0] : rows[1][1]]
        return [(a, b, "" if a == block.start else header) for a, b in _pack(rows, limit)]
    pieces = []
    for a, b in rows:
        pieces += [(a, b)] if b - a <= limit else _sentences(text, a, b, limit)
    return [(a, b, "") for a, b in _pack(pieces, limit)]


def _split_prose(text: str, section: Section, limit: int) -> list[tuple[int, int, str]]:
    body = text[section.start : section.end]
    shifted = [Block(b.start + section.start, b.end + section.start, b.level, b.title, b.has_code) for b in blocks(body)]
    pieces: list[tuple[int, int, str]] = []
    run: list[tuple[int, int]] = []
    for b in shifted:
        if b.end - b.start <= limit:
            run.append((b.start, b.end))
            continue
        pieces += [(a, z, "") for a, z in _pack(run, limit)]
        run = []
        pieces += _prose_pieces(text, b, limit)
    return pieces + [(a, z, "") for a, z in _pack(run, limit)]


def _split_code(text: str, section: Section, limit: int) -> list[tuple[int, int, str]]:
    """Between top-level statements only: a block that starts indented belongs to the one before it."""
    spans: list[tuple[int, int]] = []
    for b in blocks(text):
        if spans and text[b.start : b.start + 1] in (" ", "\t", "}", ")", "]"):
            spans[-1] = (spans[-1][0], b.end)
        else:
            spans.append((b.start, b.end))
    return [(a, z, "") for a, z in _pack(spans, limit)] or [(section.start, section.end, "")]


def _split_json(text: str, section: Section, limit: int) -> list[tuple[int, int, str]]:
    """Between the members of a large member's value; each range stays valid text of the original."""
    opening = min((i for i in (text.find("{", section.start), text.find("[", section.start)) if i >= 0), default=-1)
    if not 0 <= opening < section.end:
        return [(section.start, section.end, "")]
    inner = analyze(text[opening : section.end])
    if inner.kind != "json" or len(inner.units) < 2:
        return [(section.start, section.end, "")]
    spans = [(opening + u.start, opening + u.end) for u in inner.units]
    return [(a, z, f"inside {section.title}") for a, z in _pack(spans, limit)]


def _sections(text: str, analysis: Analysis) -> tuple[Section, ...]:
    if not analysis.units:
        return (Section("s0", "whole output", 0, len(text)),)
    return tuple(
        Section(f"s{u.id}", " ".join(u.title.split()), u.start, u.end, "\n".join(text[a:b] for a, b in u.parents))
        for u in analysis.units
    )


def build_index(text: str, chunk_chars: int) -> Index:
    analysis = analyze(text)
    sections = _sections(text, analysis)
    split = {"json": _split_json, "code": _split_code}.get(analysis.kind, _split_prose)
    chunks: list[Chunk] = []
    for s in sections:
        pieces = [(s.start, s.end, "")] if s.end - s.start <= chunk_chars else split(text, s, chunk_chars)
        for n, (start, end, extra) in enumerate(pieces):
            context = "\n".join(x for x in (s.context, extra) if x)
            chunks.append(Chunk(s.id, f"{s.id}.c{n}", start, end, s.title, context))
    return Index(analysis.kind, sections, tuple(chunks))
