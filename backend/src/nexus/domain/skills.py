"""Skill content rules (pure). Skills are instructions only: no scripts, no tool grants."""

import hashlib
import re
from collections.abc import Collection
from typing import Any

import yaml

from nexus.core.errors import ValidationFailedError

MAX_BODY_CHARS = 100_000
FRONTMATTER_KEYS = frozenset({"license", "compatibility", "metadata"})
STATUSES = frozenset({"draft", "active", "inactive"})
TOOL_GRANT_KEYS = frozenset({"allowed-tools", "allowed_tools", "allowedtools", "tools"})


def body_sha256(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def validate_metadata(name: str | None, description: str | None, category: str | None) -> None:
    problems: list[str] = []
    if name is not None and (not 1 <= len(name.strip()) <= 120 or any(ord(c) < 32 for c in name)):
        problems.append("name must be 1-120 printable characters")
    if description is not None and len(description) > 2000:
        problems.append("description is limited to 2000 characters")
    if category is not None and not 1 <= len(category.strip()) <= 64:
        problems.append("category must be 1-64 characters")
    if problems:
        raise ValidationFailedError("; ".join(problems))


def validate_content(body: str, frontmatter: dict[str, Any] | None) -> dict[str, Any]:
    problems: list[str] = []
    if not body.strip():
        problems.append("body is required")
    if len(body) > MAX_BODY_CHARS:
        problems.append(f"body is limited to {MAX_BODY_CHARS} characters")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in body) or "\x7f" in body:
        problems.append("body must not contain control characters")
    fm = frontmatter or {}
    if not isinstance(fm, dict):
        problems.append("frontmatter must be an object")
        fm = {}
    for k in fm:
        if str(k).lower() in TOOL_GRANT_KEYS:
            problems.append("frontmatter cannot grant tools: tools come only from the agent's tool mapping")
        elif k not in FRONTMATTER_KEYS:
            problems.append(f"frontmatter.{k} is not supported (allowed: {sorted(FRONTMATTER_KEYS)})")
    if len(str(fm)) > 4000:
        problems.append("frontmatter is too large")
    if problems:
        raise ValidationFailedError("; ".join(problems))
    return fm


# -- repeated text -------------------------------------------------------------------------------------------------------------
# A skill's name and description reach the model on their own (catalogue entry or <name>/<description> elements). The rules
# below find further copies of the same text. They only ever remove an exact repeat; anything that differs is kept.
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?\n)??---[ \t]*(?:\n|\Z)", re.DOTALL)
_TOP_LEVEL_KEY = re.compile(r"[A-Za-z_][\w.-]*(?=[ \t]*:(?:\s|$))")


def _flat(value: str) -> str:
    return " ".join(value.split())


def stands_alone(text: str, within: str) -> bool:
    """True when `text` is present in `within` as whole lines. A mention in the middle of a sentence does not count: the
    words around it may change its meaning ("never claim that ...")."""
    needle, haystack = (v.replace("\r\n", "\n").strip() for v in (text, within))
    return bool(needle) and f"\n{needle}\n" in f"\n{haystack}\n"


def _mapping(block: str) -> dict[Any, Any] | None:
    try:
        value = yaml.safe_load(block) if block.strip() else {}
    except (yaml.YAMLError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def strip_repeated_front_matter(body: str, *, names: Collection[str], descriptions: Collection[str], instructions: str) -> str:
    """Removes the `name` and `description` entries of a body's leading YAML front matter when the model already gets that
    exact value: one of `names` / `descriptions`, or (description only) whole lines of the agent's `instructions`. Every
    other entry and the text below keep their exact form. Front matter that cannot be read safely is left untouched."""
    text = body.replace("\r\n", "\n")
    found = _FRONT_MATTER.match(text)
    if found is None:
        return body
    block = found.group(1) or ""
    data = _mapping(block)
    if not data:
        return body

    def repeated(key: str) -> bool:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            return False
        if key == "name":
            return _flat(value) in {_flat(n) for n in names}
        return _flat(value) in {_flat(d) for d in descriptions if d} or stands_alone(value, instructions)

    drop = {key for key in ("name", "description") if repeated(key)}
    if not drop:
        return body
    kept: list[str] = []
    skipping = False
    for line in block.splitlines(keepends=True):
        key = _TOP_LEVEL_KEY.match(line)
        if key:
            skipping = key.group(0) in drop
        elif line[:1] not in (" ", "\t", "\n", ""):  # a top-level line that is not a plain key (comment, quoted key)
            skipping = False
        if not skipping:
            kept.append(line)
    remaining = "".join(kept)
    # the edit must remove exactly the chosen entries; anchors, multi-line quoting and the like fail this and stay as they are
    if _mapping(remaining) != {k: v for k, v in data.items() if k not in drop}:
        return body
    rest = text[found.end() :]
    return f"---\n{remaining}---\n{rest}" if remaining.strip() else rest.lstrip("\n")
