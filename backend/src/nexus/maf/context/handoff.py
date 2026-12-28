"""Generic handoff metadata (pure): what can be said about ANY agent output without a model call or an assumed structure.

A handoff references one immutable output version; it never replaces or rewrites the original. In workflow state (so MAF
checkpoints it) a state key an agent step wrote has a link under `__handoff__.<key>`:

    {"value_hash": sha256 of the state value, "outputs": [reference per source output]}

`value_hash` makes a link self-invalidating: when anything else later writes the key, the link no longer matches and is ignored.
A parallel step has one output per agent, so its link holds several references and the joined text is not stored again.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from nexus.maf.prompt_metrics import estimated_tokens

SCHEMA_VERSION = 1
PREVIEW_CHARS = 500
STATE_PREFIX = "__handoff__."  # a workflow's own state keys start with a letter, so they cannot collide
_MARKDOWN = re.compile(
    r"^ {0,3}#{1,6} \S"  # heading
    r"|^ {0,3}(?:```|~~~)"  # fenced code
    r"|^ {0,3}\|?(?: *:?-{3,}:? *\|)+"  # table separator row
    r"|^ {0,3}(?:[-*+]|\d{1,9}\.) \S"  # list item
    r"|\*\*[^*\n]+\*\*"
    r"|\[[^\]\n]+\]\([^)\s]+\)",
    re.MULTILINE,
)


@dataclass(frozen=True)
class OutputMetadata:
    schema_version: int
    content_type: str
    size_chars: int
    estimated_tokens: int | None
    preview: str
    is_truncated: bool  # the PREVIEW is shorter than the original; the original itself is never cut

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", "surrogatepass")).hexdigest()


def detect_content_type(content: str) -> str:
    stripped = content.strip()
    if stripped[:1] in ("{", "["):
        try:
            json.loads(stripped)
            return "application/json"
        except (ValueError, RecursionError):
            pass
    return "text/markdown" if _MARKDOWN.search(content) else "text/plain"


def describe(content: str) -> OutputMetadata:
    return OutputMetadata(
        schema_version=SCHEMA_VERSION,
        content_type=detect_content_type(content),
        size_chars=len(content),
        estimated_tokens=estimated_tokens(len(content)),
        preview=content[:PREVIEW_CHARS],
        is_truncated=len(content) > PREVIEW_CHARS,
    )


def state_key(key: str) -> str:
    return f"{STATE_PREFIX}{key}"


def link(value: str, outputs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"value_hash": content_hash(value), "outputs": [dict(o) for o in outputs]}


def linked_outputs(stored: Any, value: Any) -> tuple[dict[str, Any], ...]:
    """The references of `value`, or none when there is no link or it describes something the key no longer holds."""
    if not isinstance(stored, Mapping) or not isinstance(value, str) or stored.get("value_hash") != content_hash(value):
        return ()
    return tuple(stored.get("outputs") or ())
