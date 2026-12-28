"""Deterministic reduction (pure): only changes that cannot change meaning. Values, code, tables' cells and wording are left
exactly as written; when equivalence is not certain the text stays."""

import re
from collections.abc import Sequence

from nexus.maf.context.units import Block, analyze, blocks

STUTTER_MIN_CHARS = 200  # a paragraph this long repeated back to back is a repetition, not emphasis
_JSON_SPACE = re.compile(r'("(?:\\.|[^"\\])*")|\s+')
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")


def _minify_json(text: str) -> str:
    return _JSON_SPACE.sub(lambda m: m[1] or "", text)  # whitespace outside strings only; no value is re-serialised


def _duplicates(text: str, found: list[Block], sections: bool) -> set[int]:
    """Indexes of blocks to drop: a block repeated immediately, and (Markdown) a leaf section identical in heading, parent
    headings and body to an earlier one."""
    drop = {
        i
        for i in range(1, len(found))
        if not found[i].has_code
        and not found[i].level
        and found[i].end - found[i].start >= STUTTER_MIN_CHARS
        and text[found[i].start : found[i].end] == text[found[i - 1].start : found[i - 1].end]
    }
    if not sections:
        return drop
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    stack: list[Block] = []
    heads = [i for i, b in enumerate(found) if b.level]
    for position, i in enumerate(heads):
        head = found[i]
        stack = [h for h in stack if h.level < head.level]
        stop = heads[position + 1] if position + 1 < len(heads) else len(found)
        leaf = stop == len(found) or found[stop].level <= head.level
        if leaf and stop > i + 1:
            identity = (
                tuple(text[h.start : h.end] for h in stack),
                tuple(text[b.start : b.end] for b in found[i:stop]),
            )
            if identity in seen:
                drop.update(range(i, stop))
            seen.add(identity)
        stack.append(head)
    return drop


def _tidy_table(block: str) -> str:
    lines = block.split("\n")
    if not all(_TABLE_ROW.match(line) for line in lines) or "`" in block:
        return block
    return "\n".join(re.sub(r"\| {2,}", "| ", re.sub(r" {2,}\|", " |", line)) for line in lines)


def reduce_text(text: str) -> str:
    kind = analyze(text).kind
    if kind == "json":
        return _minify_json(text)
    if kind == "code":
        return text
    found = blocks(text)
    drop = _duplicates(text, found, kind == "markdown")
    out = [text[: found[0].start] if found else text]
    previous: Block | None = None
    for i, b in enumerate(found):
        if i in drop:
            continue
        body = text[b.start : b.end]
        if previous is not None:
            # the separator as written, except that a run of blank lines before ordinary text counts as one
            gap = text[found[i - 1].end : b.start]
            if kind == "markdown" and gap.count("\n") > 2 and not body.startswith((" ", "\t")):
                gap = "\n\n"
            out.append(gap)
        out.append(_tidy_table(body) if kind == "markdown" and not b.has_code else body)
        previous = b
    if found and found[-1] is previous:
        out.append(text[previous.end :])
    return "".join(out)


def share_repeated_blocks(text: str, earlier: Sequence[tuple[str, str]], min_chars: int) -> str:
    """Replace blocks that an earlier upstream value already carries word for word with a pointer to it. `earlier`: (key,
    content actually being sent). JSON and code are left whole: a pointer would break them."""
    if not earlier or analyze(text).kind in ("json", "code"):
        return text
    framed = [(key, f"\n{content}\n") for key, content in earlier]
    out: list[str] = []
    position, last_key = 0, None
    for b in blocks(text):
        body = text[b.start : b.end]
        key = next((k for k, c in framed if f"\n{body}\n" in c), None) if len(body) >= min_chars else None
        if key is None:
            last_key = None
            continue
        if key == last_key:  # one pointer covers adjacent blocks from the same value
            position = b.end
            continue
        out.append(text[position : b.start])
        out.append(f'[same text as in "{key}" above; not repeated]')
        position, last_key = b.end, key
    out.append(text[position:])
    return "".join(out)
