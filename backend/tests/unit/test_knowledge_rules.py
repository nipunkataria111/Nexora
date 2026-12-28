import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain import knowledge as k


def test_extract_nothing_to_save():
    for out in (None, "", "  ", {}, {"a": None}, {"a": " "}, {"truncated": True, "preview": "x"}):
        assert k.extract_document(out) is None


def test_extract_single_string_value_is_the_document_verbatim():
    d = k.extract_document({"anything": "# T\n\nbody"})
    assert d is not None and d.content == "# T\n\nbody" and d.document_type == "markdown"
    assert k.extract_document("plain words").document_type == "text"


def test_extract_several_values_become_sections_independent_of_key_order():
    a = k.extract_document({"b": "two", "a": "one"})
    assert a == k.extract_document({"a": "one", "b": "two"}) and a.content == "## a\n\none\n\n## b\n\ntwo"


def test_extract_structured_value_is_json_and_hash_is_stable():
    d = k.extract_document({"x": {"n": 1}})
    assert d.document_type == "json" and d.content_hash == k.extract_document({"x": {"n": 1}}).content_hash


def test_titles():
    md = k.ExtractedDocument("intro\n\n## **Policy** `v2`\n", "markdown")
    assert k.derive_title(md, "wf") == "Policy v2"
    assert k.derive_title(k.ExtractedDocument("\n\nFirst line\nsecond", "text"), "wf") == "First line"
    assert k.derive_title(k.ExtractedDocument("{}", "json"), "My workflow") == "My workflow"
    assert len(k.derive_title(k.ExtractedDocument("# " + "x" * 999, "markdown"), "wf")) == k.MAX_TITLE_CHARS
    assert k.clean_title(None) is None and k.clean_title(" a  b ") == "a b"
    for bad in ("  ", "x" * 301):
        with pytest.raises(ValidationFailedError):
            k.clean_title(bad)


def test_oversized_content_is_refused():
    with pytest.raises(ValidationFailedError):
        k.validate_content(k.ExtractedDocument("x" * (k.MAX_CONTENT_CHARS + 1), "text"))


def test_preview_is_short_and_plain():
    p = k.preview("# Title\n\n" + "word " * 200)
    assert len(p) <= k.PREVIEW_CHARS and "#" not in p and p.endswith("…")
