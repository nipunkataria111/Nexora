"""Provider error scrubbing (pure functions). A provider can report a failure in two places; in BOTH the upstream's own words must
never travel further than the transport:

* an HTTP error status (4xx/5xx): the body is reduced to a fixed generic error document;
* an in-band `error` event inside a SUCCESSFUL (HTTP 200) event stream: each such event is replaced by the same generic event and
  a stable failure code is reported for it.

Only the error TYPE survives, and only when it is one of the provider's documented values (a fixed vocabulary, so it cannot carry
upstream text). Everything that is not an error is passed through byte for byte."""

import json
import re
from collections.abc import Mapping
from typing import Any

from nexus.domain.llm import ERROR_TYPE_CODES, GENERIC_ERROR_MESSAGE, code_for_error_type

_BLOCK_SEPARATOR = re.compile(r"(\r?\n\r?\n)")


def _safe_type(value: Any) -> str:
    return value if isinstance(value, str) and value in ERROR_TYPE_CODES else "api_error"


def _generic(error_type: str) -> dict[str, Any]:
    # carries both the Anthropic shape (`type` + `error`) and the OpenAI-compatible one (`error.message`), so either SDK parses it
    return {"type": "error", "error": {"type": error_type, "message": GENERIC_ERROR_MESSAGE}}


def _error_type_of(doc: Any) -> str | None:
    """The error type if this JSON document is an error document, else None."""
    if not isinstance(doc, dict):
        return None
    if "error" in doc:  # ANY `error` member marks an error document, whatever shape its value has (object, string, number...)
        inner = doc["error"]
        return _safe_type(inner.get("type")) if isinstance(inner, dict) else "api_error"
    if doc.get("type") == "error":
        return "api_error"
    return None


def sanitize_error_body(body: bytes) -> bytes:
    """Body of an HTTP error response -> the generic error document (keeping only a documented error type)."""
    try:
        doc = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        doc = None
    return json.dumps(_generic(_error_type_of(doc) or "api_error")).encode()


def scrub_sse(body: bytes) -> tuple[bytes, list[str]]:
    """Replace every in-band error event of an SSE body with the generic one. Returns (body, stable failure codes found)."""
    text = body.decode("utf-8", "surrogateescape")  # round-trips arbitrary bytes untouched
    parts = _BLOCK_SEPARATOR.split(text)
    codes: list[str] = []
    for i in range(0, len(parts), 2):  # even indexes are event blocks, odd ones the blank-line separators
        block = parts[i]
        name, data_lines = None, []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        try:
            doc = json.loads("\n".join(data_lines)) if data_lines else None
        except ValueError:
            doc = None
        error_type = _error_type_of(doc) or ("api_error" if name == "error" else None)
        if error_type is None:
            continue
        codes.append(code_for_error_type(error_type))
        parts[i] = f"event: error\ndata: {json.dumps(_generic(error_type))}"
    return "".join(parts).encode("utf-8", "surrogateescape"), codes


def scrub_ndjson(body: bytes) -> tuple[bytes, list[str]]:
    """Ollama streams newline-delimited JSON; a failure mid-stream arrives as a line `{"error": "..."}`. Every such line is
    replaced by a generic one; every other line passes through byte for byte."""
    lines = body.split(b"\n")
    codes: list[str] = []
    for i, line in enumerate(lines):
        if b'"error"' not in line:
            continue
        try:
            doc = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(doc, dict) and "error" in doc:
            codes.append("llm.upstream_error")
            lines[i] = json.dumps({"error": GENERIC_ERROR_MESSAGE}).encode()
    return b"\n".join(lines), codes


def is_ndjson(headers: Mapping[str, str]) -> bool:
    return any(k.lower() == "content-type" and v.lower().startswith("application/x-ndjson") for k, v in headers.items())


def is_event_stream(headers: Mapping[str, str]) -> bool:
    return any(k.lower() == "content-type" and v.lower().startswith("text/event-stream") for k, v in headers.items())
