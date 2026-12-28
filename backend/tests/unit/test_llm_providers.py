"""The provider registry: one list of providers, provider-specific rules, and the MAF builders matching it exactly."""

import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain.llm import PROFILES, validate_base_url, validate_provider
from nexus.domain.llm_providers import (
    KEYED_PROVIDERS,
    REGISTRY,
    get_descriptor,
    runtime_options,
    validate_generation_options,
)


def test_registry_and_maf_builders_have_exactly_the_same_providers():
    from nexus.maf.clients import SUPPORTED_PROVIDERS
    from nexus.maf.provider_builders import BUILDERS, assert_registry_matches

    assert set(BUILDERS) == set(REGISTRY) == set(SUPPORTED_PROVIDERS) == set(PROFILES)
    assert_registry_matches()  # the start-up self-check passes


def test_builder_registry_drift_is_detected(monkeypatch):
    from nexus.maf import provider_builders

    monkeypatch.setitem(provider_builders.BUILDERS, "gemini", lambda req: None)
    with pytest.raises(RuntimeError, match="differ"):
        provider_builders.assert_registry_matches()


@pytest.mark.parametrize("provider", ["nope", "foundry", "", "OLLAMA", "gemini"])
def test_unknown_providers_are_rejected(provider):
    with pytest.raises(ValidationFailedError):
        validate_provider(provider)


def test_keyed_providers_keep_requiring_a_key_and_only_ollama_is_optional():
    assert KEYED_PROVIDERS == {"anthropic", "openai_compatible", "azure_openai"}
    assert {k for k, d in REGISTRY.items() if d.auth == "optional"} == {"ollama"}


def test_existing_provider_profiles_are_unchanged():
    a, o, z = PROFILES["anthropic"], PROFILES["openai_compatible"], PROFILES["azure_openai"]
    assert (a.auth_header, a.auth_prefix, a.models_path, a.models_query) == ("x-api-key", "", "/v1/models", "limit=1000")
    assert a.static_headers == {"anthropic-version": "2023-06-01"}
    assert (o.auth_header, o.auth_prefix, o.models_path) == ("Authorization", "Bearer ", "/models")
    assert (z.auth_header, z.auth_prefix, z.models_path) == ("api-key", "", None)
    for d in (a, o, z):  # the generic option allow-list every stored agent was validated against
        assert d.generation_options == {"top_p", "seed", "frequency_penalty", "presence_penalty", "stop", "reasoning_effort"}


def test_ollama_descriptor():
    d = get_descriptor("ollama")
    assert d.default_base_url == "http://localhost:11434" and d.allow_http and d.hosting == "self_hosted"
    assert d.models_path == "/api/tags" and d.discovery == "ollama_tags" and d.requires_agent_context_budget
    assert "num_ctx" not in d.generation_options and "num_predict" not in d.generation_options  # derived, never stored
    assert "reasoning_effort" not in d.generation_options


@pytest.mark.parametrize(
    "provider,url,ok",
    [
        ("anthropic", "https://api.anthropic.com", True),
        ("anthropic", "https://api.anthropic.com/v1", False),
        ("anthropic", "http://api.anthropic.com", False),  # cloud providers: https only
        ("azure_openai", "http://x.openai.azure.com/openai/v1", False),
        ("openai_compatible", "http://localhost:1234/v1", True),  # LM Studio / vLLM: unchanged
        ("ollama", "http://localhost:11434", True),
        ("ollama", "https://ollama.example.com", True),
        ("ollama", "http://localhost:11434/api", False),
        ("ollama", "http://localhost:11434/v1/", False),
        ("ollama", "ftp://localhost:11434", False),
    ],
)
def test_base_url_rules_per_provider(provider, url, ok):
    if ok:
        validate_base_url(provider, url)
    else:
        with pytest.raises(ValidationFailedError):
            validate_base_url(provider, url)


def test_generation_options_are_provider_aware():
    ollama, anthropic = REGISTRY["ollama"], REGISTRY["anthropic"]
    assert validate_generation_options(ollama, {"top_p": 0.9, "top_k": 40, "seed": 1, "repeat_penalty": 1.1}) == []
    assert validate_generation_options(ollama, {"num_ctx": 4096})  # derived from the context budget only
    assert validate_generation_options(ollama, {"num_predict": 10})  # derived from maxOutputTokens only
    assert validate_generation_options(ollama, {"reasoning_effort": "high"})
    assert validate_generation_options(anthropic, {"top_k": 5})  # not on the generic list
    assert validate_generation_options(anthropic, {"reasoning_effort": "high"}) == []
    assert validate_generation_options(ollama, {"top_p": 1.5}) and validate_generation_options(ollama, {"top_k": 0})
    assert validate_generation_options(None, {"top_p": 0.5}) == []  # unknown provider: the legacy generic set


def test_runtime_options_set_num_ctx_only_for_providers_with_a_runtime_window():
    assert runtime_options("ollama", context_tokens=8192) == {"num_ctx": 8192}
    assert runtime_options("anthropic", context_tokens=8192) == {}
    assert runtime_options(None, context_tokens=8192) == {}  # a pre-0008 snapshot
    assert runtime_options("ollama", context_tokens=None) == {}
