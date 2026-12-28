"""The ONE provider registry (pure data). Every provider-specific rule the API, application layer and worker need lives here:
authentication, discovery protocol, endpoint rules and the generation options the provider accepts. The MAF builders live in
`nexus.maf.provider_builders` (the only layer allowed to import agent_framework); a start-up self-check asserts both halves
have exactly the same keys, so the two lists can never drift.

Adding a provider: one descriptor here, one builder there, and (if the provider is new to the database) the CHECK constraint
`ck_llm_configurations_provider`. Nothing else in the application names a provider."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from nexus.core.errors import ValidationFailedError

Hosting = Literal["cloud", "self_hosted", "cloud_or_self_hosted"]
AuthMode = Literal["required", "optional"]
Discovery = Literal["openai_data", "ollama_tags"]

# Option name -> accepted Python types. Shared vocabulary; each provider picks the subset it supports.
OPTION_TYPES: dict[str, tuple[type, ...]] = {
    "top_p": (int, float),
    "seed": (int,),
    "frequency_penalty": (int, float),
    "presence_penalty": (int, float),
    "stop": (list,),
    "reasoning_effort": (str,),
    "top_k": (int,),
    "min_p": (int, float),
    "repeat_penalty": (int, float),
}
# Generic options every pre-existing provider accepted before the registry existed (unchanged, so no stored agent breaks).
_LEGACY_OPTIONS = frozenset({"top_p", "seed", "frequency_penalty", "presence_penalty", "stop", "reasoning_effort"})


@dataclass(frozen=True)
class ProviderDescriptor:
    key: str
    display_name: str
    hosting: Hosting
    auth: AuthMode
    auth_header: str  # default header the key is sent in (an administrator may override it per configuration)
    auth_prefix: str
    models_path: str | None  # None => the administrator must supply it (deployment-specific, e.g. Azure)
    static_headers: dict[str, str] = field(default_factory=dict)
    models_query: str = ""
    discovery: Discovery = "openai_data"
    default_base_url: str | None = None  # a UI suggestion only: the backend never assumes a host
    allow_http: bool = False  # plain http may be stored (the egress policy still decides whether it can be reached)
    generation_options: frozenset[str] = _LEGACY_OPTIONS
    # Option the provider uses for its RUNTIME context window. When set, the agent's context budget is sent as that option on
    # every call (so the runtime window always equals the budget) and an agent on this provider must choose a budget.
    runtime_context_option: str | None = None
    forbidden_base_url_suffixes: tuple[str, ...] = ()
    base_url_hint: str = ""

    @property
    def requires_agent_context_budget(self) -> bool:
        return self.runtime_context_option is not None


REGISTRY: dict[str, ProviderDescriptor] = {
    "anthropic": ProviderDescriptor(
        key="anthropic",
        display_name="Anthropic",
        hosting="cloud",
        auth="required",
        auth_header="x-api-key",
        auth_prefix="",
        models_path="/v1/models",
        static_headers={"anthropic-version": "2023-06-01"},
        models_query="limit=1000",
        default_base_url="https://api.anthropic.com",
        forbidden_base_url_suffixes=("/v1",),
        base_url_hint="for Anthropic the baseUrl is the origin only (e.g. https://api.anthropic.com), without /v1",
    ),
    "openai_compatible": ProviderDescriptor(
        key="openai_compatible",
        display_name="OpenAI-compatible",
        hosting="cloud_or_self_hosted",
        auth="required",
        auth_header="Authorization",
        auth_prefix="Bearer ",
        models_path="/models",
        allow_http=True,  # vLLM / LM Studio on a local or private host; unchanged from before the registry
    ),
    "azure_openai": ProviderDescriptor(
        key="azure_openai",
        display_name="Azure OpenAI",
        hosting="cloud",
        auth="required",
        auth_header="api-key",
        auth_prefix="",
        models_path=None,
    ),
    "ollama": ProviderDescriptor(
        key="ollama",
        display_name="Ollama",
        hosting="self_hosted",
        auth="optional",  # keyless locally; Bearer when behind an authenticating reverse proxy or a hosted Ollama
        auth_header="Authorization",
        auth_prefix="Bearer ",
        models_path="/api/tags",
        discovery="ollama_tags",
        default_base_url="http://localhost:11434",
        allow_http=True,
        # num_ctx / num_predict are DERIVED from the agent's context budget and output limit, never set directly.
        generation_options=frozenset(
            {"top_p", "seed", "stop", "frequency_penalty", "presence_penalty", "top_k", "min_p", "repeat_penalty"}
        ),
        runtime_context_option="num_ctx",
        forbidden_base_url_suffixes=("/v1", "/api"),
        base_url_hint="for Ollama the baseUrl is the server origin (e.g. http://localhost:11434), without /api or /v1",
    ),
}
KEYED_PROVIDERS = frozenset(k for k, d in REGISTRY.items() if d.auth == "required")


def get_descriptor(provider: str) -> ProviderDescriptor:
    d = REGISTRY.get(provider)
    if d is None:
        raise ValidationFailedError(f"provider '{provider}' is not supported (supported: {sorted(REGISTRY)})")
    return d


def validate_base_url_for(d: ProviderDescriptor, base_url: str) -> None:
    """Provider-specific URL shape. Reachability (host allow-list, private endpoints, DNS) is the egress policy's job."""
    path = base_url.split("?")[0].rstrip()
    scheme = path.split("://", 1)[0].lower() if "://" in path else ""
    if scheme not in ("http", "https"):
        raise ValidationFailedError("baseUrl must be an http(s) URL")
    if scheme == "http" and not d.allow_http:
        raise ValidationFailedError(f"{d.display_name} requires an https baseUrl")
    for suffix in d.forbidden_base_url_suffixes:
        if re.search(re.escape(suffix) + r"/?$", path):
            raise ValidationFailedError(d.base_url_hint)


def validate_generation_options(d: ProviderDescriptor | None, opts: Mapping[str, object]) -> list[str]:
    """Problems with an agent's generation_options for this provider (None = provider unknown: the legacy generic set)."""
    allowed = d.generation_options if d else _LEGACY_OPTIONS
    problems: list[str] = []
    for k, raw in opts.items():
        types = OPTION_TYPES.get(k)
        if k not in allowed or types is None:
            name = f" for {d.display_name}" if d else ""
            problems.append(f"generationOptions.{k} is not a supported option{name} (allowed: {sorted(allowed)})")
            continue
        if isinstance(raw, bool) or not isinstance(raw, types):
            problems.append(f"generationOptions.{k} has the wrong type")
            continue
        v: Any = raw
        if k == "stop" and (len(v) > 4 or not all(isinstance(s, str) and len(s) <= 64 for s in v)):
            problems.append("generationOptions.stop must be at most 4 strings of at most 64 characters")
        elif k in ("top_p", "min_p") and not 0 <= v <= 1:
            problems.append(f"generationOptions.{k} must be between 0 and 1")
        elif k == "top_k" and v <= 0:
            problems.append("generationOptions.top_k must be positive")
    return problems


def runtime_options(provider: str | None, *, context_tokens: int | None) -> dict[str, int]:
    """Provider options DERIVED from the resolved configuration, applied on every call after the agent's own options."""
    d = REGISTRY.get(provider or "")
    if d is None or d.runtime_context_option is None or context_tokens is None:
        return {}
    return {d.runtime_context_option: context_tokens}
