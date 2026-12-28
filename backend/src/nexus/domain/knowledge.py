"""Knowledge document rules (pure): which text of a completed run is "the document", its type and its title.

A run's final output is whatever the workflow produced, so nothing here names a workflow, agent or template. The output is
a string, or an object of named values (state keys) whose order is not kept by the database.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from nexus.core.errors import ValidationFailedError

MAX_CONTENT_CHARS = 1_000_000
MAX_TITLE_CHARS = 300
PREVIEW_CHARS = 280
_MARKDOWN = re.compile(r"(^|\n)\s{0,3}(#{1,6}\s|[-*+]\s|\d+\.\s|>\s|```|\|.*\|)|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\([^)\n]+\)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)


@dataclass(frozen=True)
class ExtractedDocument:
    content: str
    document_type: str  # markdown | text | json

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.content.encode()).hexdigest()


def _is_truncated(output: Any) -> bool:
    """The journal keeps only a preview of an output over the configured limit; a preview is never saved as the document."""
    return isinstance(output, dict) and output.get("truncated") is True and "preview" in output


def _text_type(text: str) -> str:
    return "markdown" if _MARKDOWN.search(text) else "text"


def _section_body(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    return "```json\n" + json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n```"


def extract_document(output: Any) -> ExtractedDocument | None:
    """The document in a run's final output, or None when there is none to save (nothing, empty, or only a truncated preview)."""
    if output is None or _is_truncated(output):
        return None
    if isinstance(output, str):
        text = output.strip()
        return ExtractedDocument(text, _text_type(text)) if text else None
    if isinstance(output, dict):
        parts = [(str(k), v) for k, v in output.items() if v is not None and (not isinstance(v, str) or v.strip())]
        if not parts:
            return None
        if len(parts) == 1:
            _, value = parts[0]
            if isinstance(value, str):
                return ExtractedDocument(value.strip(), _text_type(value))
            return ExtractedDocument(json.dumps(value, indent=2, ensure_ascii=False, default=str), "json")
        sections = [f"## {key}\n\n{_section_body(value)}" for key, value in sorted(parts)]
        return ExtractedDocument("\n\n".join(sections), "markdown")
    text = json.dumps(output, indent=2, ensure_ascii=False, default=str)
    return ExtractedDocument(text, "json")


def validate_content(doc: ExtractedDocument) -> None:
    if len(doc.content) > MAX_CONTENT_CHARS:
        raise ValidationFailedError(f"the generated document is larger than {MAX_CONTENT_CHARS} characters and cannot be saved")


def clean_title(title: str | None) -> str | None:
    if title is None:
        return None
    t = " ".join(title.split())
    if not t:
        raise ValidationFailedError("title must not be empty")
    if len(t) > MAX_TITLE_CHARS:
        raise ValidationFailedError(f"title is limited to {MAX_TITLE_CHARS} characters")
    return t


def derive_title(doc: ExtractedDocument, fallback: str) -> str:
    """The first Markdown heading of the document, else its first line, else `fallback` (the workflow's name)."""
    if doc.document_type == "markdown" and (m := _HEADING.search(doc.content)):
        candidate = re.sub(r"[*`]", "", m.group(1)).strip()
    elif doc.document_type == "text":
        candidate = next((ln.strip() for ln in doc.content.splitlines() if ln.strip()), "")
    else:
        candidate = ""
    candidate = " ".join(candidate.split())
    if not candidate:
        candidate = fallback.strip() or "Generated document"
    return candidate[:MAX_TITLE_CHARS]


def numbered_title(title: str, number: int) -> str:
    """`title (number)`, within the title limit: how a generated title is told apart from one already taken."""
    suffix = f" ({number})"
    return title[: MAX_TITLE_CHARS - len(suffix)] + suffix


def next_untitled(titles: list[str]) -> str:
    """The default name after the highest `untitled-N` among `titles`."""
    numbers = [int(m.group(1)) for t in titles if (m := re.fullmatch(r"untitled-([0-9]+)", t, re.IGNORECASE))]
    return f"untitled-{max(numbers, default=0) + 1}"


def preview(content: str) -> str:
    flat = " ".join(re.sub(r"[#>*_`|]", " ", content).split())
    return flat if len(flat) <= PREVIEW_CHARS else flat[: PREVIEW_CHARS - 1] + "…"
