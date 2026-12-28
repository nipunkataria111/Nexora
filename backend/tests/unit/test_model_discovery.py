"""Discovery parsers: provider-reported facts only; unknown stays unknown; malformed input never half-succeeds."""

import json

import pytest

from nexus.domain.llm import ProviderError
from nexus.domain.model_discovery import parse_ollama_show, parse_ollama_tags, parse_openai_data

TAGS = {
    "models": [
        {
            "name": "qwen2.5:3b",
            "model": "qwen2.5:3b",
            "size": 1929912432,
            "details": {
                "family": "qwen2",
                "parameter_size": "3.1B",
                "quantization_level": "Q4_K_M",
                "format": "gguf",
                "context_length": 32768,
            },
            "capabilities": ["completion", "tools"],
        },
        {"name": "llama3.1:8b", "model": "llama3.1:8b", "size": 4920753328, "details": {"family": "llama"}},
        {"name": "llava:7b", "model": "llava:7b", "details": {}, "capabilities": ["completion", "vision"]},
    ]
}


def b(doc) -> bytes:
    return json.dumps(doc).encode()


def test_ollama_tags_lists_every_installed_model_with_reported_metadata():
    models = {m.model_id: m for m in parse_ollama_tags(b(TAGS))}
    assert list(models) == ["qwen2.5:3b", "llama3.1:8b", "llava:7b"]
    assert models["qwen2.5:3b"].context_tokens == 32768
    assert models["llama3.1:8b"].context_tokens is None  # an older Ollama: nothing reported stays unknown


def test_empty_catalogue_is_a_valid_empty_listing():
    assert parse_ollama_tags(b({"models": []})) == []


@pytest.mark.parametrize("body", [b"not json", b"[]", b(b"{}".decode()), b({"models": "x"}), b({"data": []})])
def test_malformed_tags_are_refused(body):
    with pytest.raises(ProviderError) as e:
        parse_ollama_tags(body)
    assert e.value.code == "provider.bad_response"


def test_tags_entries_without_a_usable_name_are_skipped():
    out = parse_ollama_tags(b({"models": [{"model": ""}, {"model": 5}, "x", {"name": "ok:1"}, {"model": "a" * 201}]}))
    assert [m.model_id for m in out] == ["ok:1"]


def test_too_many_models_are_refused():
    with pytest.raises(ProviderError):
        parse_ollama_tags(b({"models": [{"model": f"m{i}"} for i in range(1001)]}))


def test_show_extracts_the_architecture_context_length():
    show = {"model_info": {"general.architecture": "llama", "llama.context_length": 131072, "llama.embedding_length": 4096}}
    assert parse_ollama_show(b(show)) == 131072


def test_show_with_unknown_or_ambiguous_context_length_reports_unknown():
    assert parse_ollama_show(b({"model_info": {"general.architecture": "x"}})) is None
    one = {"model_info": {"qwen2.context_length": 32768}}  # no architecture, exactly one candidate: accepted
    assert parse_ollama_show(b(one)) == 32768
    two = {"model_info": {"a.context_length": 1, "b.context_length": 2}}  # never pick among several
    assert parse_ollama_show(b(two)) is None


def test_openai_data_listing_is_unchanged():
    out = parse_openai_data(b({"data": [{"id": "m1"}, {"id": "m2", "display_name": "M Two"}, {"x": 1}]}))
    assert [(m.model_id, m.display_name) for m in out] == [("m1", None), ("m2", "M Two")]
    with pytest.raises(ProviderError) as e:
        parse_openai_data(b({"data": [], "has_more": True}))
    assert e.value.code == "provider.incomplete_listing"
    for bad in (b"x", b({"data": 1}), b([])):
        with pytest.raises(ProviderError):
            parse_openai_data(bad)
