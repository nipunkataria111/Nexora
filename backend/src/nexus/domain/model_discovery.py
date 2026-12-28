"""Model discovery parsers (pure). Each provider's listing becomes `ModelListing`s; nothing here guesses a value the provider did
not report: a context capacity the provider is silent about stays None (= unknown)."""

import json
from dataclasses import dataclass
from typing import Any

from nexus.domain.llm import MAX_MODELS, ProviderError

# Listing fields under which providers report the context capacity.
_CONTEXT_KEYS = ("max_input_tokens", "context_length", "context_window", "max_model_len", "max_context_length")


@dataclass
class ModelListing:
    model_id: str
    display_name: str | None = None
    context_tokens: int | None = None  # provider-REPORTED context capacity (Ollama: the trained context length)


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise ProviderError("provider.bad_response") from None


def _obj(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _positive_int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 100_000_000 else None


def _data_listing(m: dict[str, Any]) -> ModelListing:
    context = next((n for n in (_positive_int(m.get(k)) for k in _CONTEXT_KEYS) if n), None)
    name = m.get("display_name") if isinstance(m.get("display_name"), str) else None
    return ModelListing(str(m["id"]), name, context)


def parse_openai_data(body: bytes) -> list[ModelListing]:
    """`{"data": [{"id", "display_name"?}], "has_more"?}`: Anthropic, OpenAI, Azure v1 and OpenAI-compatible servers."""
    doc = _json(body)
    try:
        data = doc["data"]
        if not isinstance(data, list):
            raise TypeError("data must be a list")
        if doc.get("has_more") is True:  # a paginated provider says there is MORE: never keep a silent subset
            raise ProviderError("provider.incomplete_listing")
        out = [_data_listing(m) for m in data if isinstance(m, dict) and m.get("id")]
    except (KeyError, TypeError, AttributeError):
        raise ProviderError("provider.bad_response") from None
    if len(out) > MAX_MODELS:
        raise ProviderError("provider.bad_response")
    return out


def parse_ollama_tags(body: bytes) -> list[ModelListing]:
    """`GET /api/tags`: `{"models": [{"model"|"name", "details": {...}}]}`. Newer Ollama versions also report
    `details.context_length` here, which makes `/api/show` unnecessary for those models."""
    doc = _json(body)
    if not isinstance(doc, dict) or not isinstance(doc.get("models"), list):
        raise ProviderError("provider.bad_response")
    out: list[ModelListing] = []
    for m in doc["models"]:
        if not isinstance(m, dict):
            continue
        mid = m.get("model") or m.get("name")
        if not isinstance(mid, str) or not mid.strip() or len(mid) > 200:
            continue
        context = _positive_int(_obj(m.get("details")).get("context_length"))
        name = m.get("name") if isinstance(m.get("name"), str) and m.get("name") != mid else None
        out.append(ModelListing(mid.strip(), name, context))
    if len(out) > MAX_MODELS:
        raise ProviderError("provider.bad_response")
    return out


def parse_ollama_show(body: bytes) -> int | None:
    """`POST /api/show`: the trained context length, under `model_info["<architecture>.context_length"]`; the architecture
    comes from `general.architecture`."""
    doc = _json(body)
    if not isinstance(doc, dict):
        raise ProviderError("provider.bad_response")
    info = _obj(doc.get("model_info"))
    arch = info.get("general.architecture")
    ctx = _positive_int(info.get(f"{arch}.context_length")) if isinstance(arch, str) else None
    if ctx is None:  # unknown architecture key: accept exactly one `*.context_length` entry, never pick among several
        found = [v for k, v in info.items() if isinstance(k, str) and k.endswith(".context_length") and _positive_int(v)]
        ctx = found[0] if len(found) == 1 else None
    return ctx


PARSERS = {"openai_data": parse_openai_data, "ollama_tags": parse_ollama_tags}
