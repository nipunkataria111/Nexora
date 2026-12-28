"""MCP rules without any I/O: credentials, URLs, definitions, fingerprints and argument checks."""

import time

import pytest

from nexus.application.mcp_auth import FixedCredentialAuth
from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import (
    McpConnection,
    McpToolDefinition,
    authentication_headers,
    check_server_url,
    definition_from_wire,
    mcp_argument_problems,
    uses_server_costed_keywords,
)


def wire(**fields) -> dict:
    base = {
        "name": "act",
        "description": "does something",
        "inputSchema": {"type": "object", "properties": {"note": {"type": "string"}}},
    }
    return base | fields


def define(**fields) -> McpToolDefinition:
    return definition_from_wire(wire(**fields), max_description_chars=100)


# ---- authentication --------------------------------------------------------------------------------------------------
def test_each_authentication_type_produces_its_headers():
    assert authentication_headers("none") == {}
    assert authentication_headers("bearer", token="abc.def") == {"Authorization": "Bearer abc.def"}
    assert authentication_headers("headers", headers={"Authorization": "Basic dXNlcjpwdw==", "X-Api-Key": "k"}) == {
        "Authorization": "Basic dXNlcjpwdw==",
        "X-Api-Key": "k",
    }


@pytest.mark.parametrize(
    "auth_type,kw",
    [
        ("oauth", {}),
        ("none", {"token": "t"}),
        ("bearer", {}),
        ("bearer", {"token": "has space"}),
        ("bearer", {"token": "line\r\nbreak"}),
        ("headers", {}),
        ("headers", {"headers": {"Host": "x"}}),
        ("headers", {"headers": {"Content-Type": "x"}}),
        ("headers", {"headers": {"Cookie": "x"}}),
        ("headers", {"headers": {"Mcp-Session-Id": "x"}}),
        ("headers", {"headers": {"Proxy-Authorization": "x"}}),
        ("headers", {"headers": {"Bad Name": "x"}}),
        ("headers", {"headers": {"X-A": "secretvalue\r\nX-B: injected"}}),
        ("headers", {"headers": {"X-A": " padded "}}),
        ("headers", {"headers": {"X-A": "1", "x-a": "2"}}),
        ("headers", {"headers": {f"X-{i}": "v" for i in range(21)}}),
    ],
)
def test_unsafe_credentials_are_refused_without_echoing_them(auth_type, kw):
    with pytest.raises(ValidationFailedError) as e:
        authentication_headers(auth_type, **kw)
    assert "secretvalue" not in e.value.detail


async def test_a_credential_serves_only_its_own_connection_and_never_prints():
    auth = FixedCredentialAuth("c1", "bearer", token="secret-token-value")
    assert "secret-token-value" not in repr(auth)
    with pytest.raises(ValueError, match="another"):
        await auth.request_headers(McpConnection("c2", "https://x.example/mcp", 5), None)


@pytest.mark.parametrize("url", ["https://mcp.example.com/mcp", "https://mcp.example.com:8443/a?toolsets=issues"])
def test_ordinary_server_urls_are_accepted(url):
    assert check_server_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "mcp.example.com",
        "ftp://mcp.example.com",
        "https://user:pw@mcp.example.com/mcp",
        "https://mcp.example.com/mcp#x",
        "https://mcp.example.com/mcp?api_key=abc",
        "https://mcp.example.com/mcp?access_token=abc",
        "https://mcp.example.com:99999/mcp",
        "https://mcp.example.com/a b",
    ],
)
def test_other_server_urls_are_refused(url):
    with pytest.raises(ValidationFailedError):
        check_server_url(url)


# ---- definitions -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "change",
    [
        {"name": "act2"},
        {"description": "does something else"},
        {"description": "does something\u200b"},  # an invisible change is still a change
        {"inputSchema": {"type": "object"}},
        {"outputSchema": {"type": "object"}},
        {"annotations": {"readOnlyHint": True}},
        {"annotations": {"destructiveHint": False}},
        {"annotations": {"idempotentHint": True}},
        {"annotations": {"openWorldHint": False}},
    ],
)
def test_every_model_facing_or_safety_change_changes_the_fingerprint(change):
    assert define(**change).fingerprint != define().fingerprint


@pytest.mark.parametrize("change", [{"title": "Act"}, {"_meta": {"a": 1}}, {"icons": []}, {"annotations": {"title": "A"}}])
def test_presentation_details_do_not(change):
    assert define(**change).fingerprint == define().fingerprint


def test_key_order_does_not_change_the_fingerprint():
    schema = {"properties": {"note": {"type": "string"}}, "type": "object"}
    assert define(inputSchema=schema).fingerprint == define().fingerprint


def test_hidden_characters_are_removed_from_what_the_model_is_shown():
    tricky = "list\u202eitems\U000e0041\x07\nnext"
    schema = {"type": "object", "properties": {"a": {"type": "string", "description": tricky, "default": "k\u200b"}}}
    d = define(description=tricky, inputSchema=schema)
    assert d.description == "listitems\nnext"
    assert d.input_schema["properties"]["a"] == {"type": "string", "description": "listitems\nnext", "default": "k\u200b"}
    with pytest.raises(ValidationFailedError):
        define(inputSchema={"type": "object", "properties": {"a\u200b": {}}})


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"name": "x" * 129},
        {"name": "a\nb"},
        {"name": 7},
        {"description": "d" * 101},
        {"inputSchema": None},
        {"inputSchema": {"type": "array"}},
        {"inputSchema": {"type": "object", "properties": {"self": {}}}},
        {"inputSchema": {"type": "object", "properties": {"a": {"type": "no-such-type"}}}},
        {"inputSchema": {"type": "object", "$id": "https://example.test/x"}},
        {"inputSchema": {"type": "object", "properties": {"a": {"$ref": "file:///etc/passwd"}}}},
        {"inputSchema": {"type": "object", "description": "x" * 70_000}},
        {"outputSchema": []},
        {"outputSchema": {"type": "no-such-type"}},
    ],
)
def test_unusable_definitions_are_refused(change):
    with pytest.raises(ValidationFailedError):
        define(**change)


def test_deeply_nested_schemas_are_refused():
    schema: dict = {"type": "object"}
    for _ in range(2000):
        schema = {"type": "object", "properties": {"a": schema}}
    with pytest.raises(ValidationFailedError):
        define(inputSchema=schema)


@pytest.mark.parametrize(
    "dialect",
    ["http://json-schema.org/draft-07/schema#", "https://json-schema.org/draft/2019-09/schema",
     "https://json-schema.org/draft/2020-12/schema"],
)  # fmt: skip
def test_common_schema_dialects_are_accepted_and_applied(dialect):
    schema = {"$schema": dialect, "type": "object", "properties": {"n": {"type": "integer"}}}
    d = define(inputSchema=schema)
    assert mcp_argument_problems(d, {"n": 1}) == [] and mcp_argument_problems(d, {"n": "1"}) == ["/n: type"]


# ---- arguments -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "schema,costly",
    [
        ({"type": "object", "properties": {"pattern": {"type": "string"}, "$ref": {"type": "string"}}}, False),
        ({"type": "object", "properties": {"a": {"enum": [{"pattern": "x"}], "default": {"$ref": "x"}}}}, False),
        ({"type": "object", "properties": {"a": {"pattern": "x"}}}, True),
        ({"type": "object", "anyOf": [{"patternProperties": {}}]}, True),
        ({"type": "object", "$defs": {"a": {}}, "properties": {"a": {"$ref": "#/$defs/a"}}}, True),
    ],
)
def test_only_keywords_count_as_costly_not_names_or_data(schema, costly):
    assert uses_server_costed_keywords(schema) is costly


def test_plain_schemas_are_fully_validated():
    d = define(inputSchema={"type": "object", "properties": {"a": {"type": "object", "required": ["b"]}}})
    assert mcp_argument_problems(d, {"a": {}}) == ["/a: required"]


def test_costly_schemas_get_a_bounded_structural_check_without_running_the_regex():
    schema = {
        "type": "object",
        "properties": {"v": {"type": "string", "pattern": "^(a+)+$"}, "n": {"type": ["integer", "null"]}},
        "required": ["v"],
        "additionalProperties": False,
    }
    d = define(inputSchema=schema)
    started = time.monotonic()
    assert mcp_argument_problems(d, {"v": "a" * 5000 + "!"}) == []
    assert time.monotonic() - started < 1
    assert mcp_argument_problems(d, {"n": True, "x": 1}) == ["/v: required", "/x: additionalProperties", "/n: type"]


def test_values_are_never_echoed_in_problems():
    d = define()
    assert "hunter2" not in " ".join(mcp_argument_problems(d, {"note": ["hunter2"]}))
