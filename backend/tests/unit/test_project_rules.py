import pytest

from nexus.application.project_service import like_escape, validate_fields
from nexus.core.errors import ValidationFailedError


def test_create_requires_a_name_and_trims_it():
    assert validate_fields({"name": "  Apollo  "}, creating=True) == {"name": "Apollo"}
    for bad in ({}, {"name": ""}, {"name": "   "}, {"name": None}, {"name": 5}, {"name": "x" * 121}):
        with pytest.raises(ValidationFailedError):
            validate_fields(bad, creating=True)
    assert len(validate_fields({"name": "x" * 120}, creating=True)["name"]) == 120


def test_field_rules():
    ok = validate_fields({"name": "a", "description": "d" * 2000, "phase": "p" * 64, "status": "archived"}, creating=True)
    assert ok["status"] == "archived" and ok["phase"] == "p" * 64
    for bad in (
        {"description": "d" * 2001},
        {"description": 5},
        {"phase": ""},
        {"phase": "p" * 65},
        {"status": "deleted"},
        {"status": None},
    ):
        with pytest.raises(ValidationFailedError):
            validate_fields({"name": "a", **bad}, creating=True)
    assert validate_fields({"name": "a", "phase": None}, creating=True)["phase"] is None  # phase may be cleared


def test_update_needs_at_least_one_field_and_name_cannot_be_blank():
    with pytest.raises(ValidationFailedError):
        validate_fields({}, creating=False)
    assert validate_fields({"status": "inactive"}, creating=False) == {"status": "inactive"}
    with pytest.raises(ValidationFailedError):
        validate_fields({"name": " "}, creating=False)


def test_unknown_keys_never_reach_sql():
    # update() builds its SET list from the keys validate_fields returns; nothing else may leak through
    out = validate_fields({"name": "n", "row_version": 99, "deleted_at": "x", "id": "y"}, creating=False)
    assert set(out) == {"name"}


def test_like_escape_neutralises_wildcards():
    assert like_escape("100%_done\\") == "100\\%\\_done\\\\"
