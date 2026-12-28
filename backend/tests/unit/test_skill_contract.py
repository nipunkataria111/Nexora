"""Pure C# contract helpers for skills (no DB)."""

import uuid
from datetime import UTC, datetime

import pytest

from nexus.api.skill_upload import _prefers_json, bind
from nexus.domain.skill_contract import (
    format_datetimeoffset,
    is_allowed_document,
    normalize_body,
    parse_csharp_bool,
    parse_skill_ref,
    resolve_name,
    to_csharp_id,
)


def test_datetimeoffset_matches_system_text_json():
    assert format_datetimeoffset(datetime(2026, 11, 27, 6, 34, 33, 189350, tzinfo=UTC)) == "2026-11-27T06:34:33.18935+00:00"
    assert format_datetimeoffset(datetime(2026, 11, 27, 6, 34, 33, tzinfo=UTC)) == "2026-11-27T06:34:33+00:00"


@pytest.mark.parametrize(("raw", "out"), [("true", True), ("FALSE", False), (" True ", True), ("1", None), ("yes", None)])
def test_bool_tryparse(raw, out):
    assert parse_csharp_bool(raw) is out


@pytest.mark.parametrize(
    ("accept", "json"),
    [
        ("", False),
        ("*/*", False),
        ("application/json", True),
        ("application/json, text/plain, */*", False),
        ("text/plain, application/json", False),
        ("text/plain;q=0.1, application/json", True),
        ("application/problem+json", True),
        ("text/html", False),
    ],
)
def test_string_result_negotiation(accept, json):
    assert _prefers_json(accept) is json


def test_ids_round_trip_and_documents():
    u = uuid.uuid4()
    assert parse_skill_ref(to_csharp_id(u)) == u and parse_skill_ref(str(u)) == u
    with pytest.raises(ValueError):
        parse_skill_ref("skill-nothex")
    assert is_allowed_document("a/b/README.MD") and is_allowed_document("x.zip")
    assert not is_allowed_document("md") and not is_allowed_document("a.md.exe")


def test_body_and_name_rules():
    assert normalize_body("\r\n x\r\ny \t") == "x\ny"
    assert resolve_name("  n ", "id", "") == "n"
    assert resolve_name(None, "id", "a\nName: 'From Body'\n") == "From Body"
    assert resolve_name(None, "id", "name:  \nname: later") == "id"


def test_bind_defaults_and_errors():
    cmd, files, errs = bind([("body", "b"), ("name", "n")])
    assert errs == {} and files == []
    assert (cmd.version, cmd.status, cmd.category, cmd.provenance, cmd.conflicts) == ("1.0.0", "Draft", "General", None, None)
    _, _, errs = bind([("Reviewed", "x")])
    assert list(errs) == ["Reviewed", "Name"]  # Body is optional


def test_pick_markdown_document():
    from nexus.domain.skill_contract import pick_markdown_document

    assert pick_markdown_document([]) is None
    assert pick_markdown_document(["a.py", "b.json"]) is None
    assert pick_markdown_document(["a.py", "dir/notes.MD"]) == 1  # the only .md, any case
    assert pick_markdown_document(["a.md", "x\\SKILL.md", "c.md"]) == 1  # several: the one named SKILL.md
    for ambiguous in (["a.md", "b.md"], ["SKILL.md", "skill.md"]):
        with pytest.raises(ValueError):
            pick_markdown_document(ambiguous)
