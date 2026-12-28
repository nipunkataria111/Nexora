"""Authentication type `basic`: the user enters a user name and a token, the server builds `Authorization: Basic ...`.
No I/O. The other types must behave exactly as before."""

import base64
import json

import pytest

from nexus.application.mcp_auth import FixedCredentialAuth
from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import AUTH_TYPES, MAX_USERNAME_CHARS, McpConnection, authentication_headers
from nexus.domain.mcp_lifecycle import auth_descriptors, check_auth_type, credential_payload

SECRET = "s3cr3t-T0ken_value"


def decoded(header: str) -> str:
    scheme, _, value = header.partition(" ")
    assert scheme == "Basic"
    return base64.b64decode(value).decode("utf-8")


def test_basic_builds_the_rfc7617_header():
    headers = authentication_headers("basic", username="jane@example.com", token=SECRET)
    assert set(headers) == {"Authorization"}
    assert decoded(headers["Authorization"]) == f"jane@example.com:{SECRET}"


def test_basic_encodes_a_non_ascii_user_name_as_utf8():
    headers = authentication_headers("basic", username="zoë@example.com", token=SECRET)
    assert decoded(headers["Authorization"]) == f"zoë@example.com:{SECRET}"


@pytest.mark.parametrize(
    "kw",
    [
        {"token": SECRET},  # no user name
        {"username": "", "token": SECRET},
        {"username": "a:b@example.com", "token": SECRET},  # a colon would move the split
        {"username": " jane@example.com", "token": SECRET},
        {"username": "jane\r\n@example.com", "token": SECRET},
        {"username": "jane\x00@example.com", "token": SECRET},
        {"username": "x" * (MAX_USERNAME_CHARS + 1), "token": SECRET},
        {"username": "jane@example.com"},  # no token
        {"username": "jane@example.com", "token": ""},
        {"username": "jane@example.com", "token": f"{SECRET} with space"},
        {"username": "jane@example.com", "token": f"{SECRET}\r\nX-Injected: 1"},
        {"username": "jane@example.com", "headers": {"X-Key": SECRET}},  # wrong credential for the type
    ],
)
def test_basic_refuses_bad_credentials_without_echoing_them(kw):
    with pytest.raises(ValidationFailedError) as e:
        authentication_headers("basic", **kw)
    assert SECRET not in e.value.detail and "jane" not in e.value.detail


@pytest.mark.parametrize("auth_type", ["none", "bearer", "headers"])
def test_a_user_name_belongs_to_basic_only(auth_type):
    with pytest.raises(ValidationFailedError):
        authentication_headers(auth_type, username="jane@example.com", token=SECRET, headers={"X-Key": "v"})


def test_existing_types_are_unchanged():
    assert authentication_headers("none") == {}
    assert authentication_headers("bearer", token="abc.def") == {"Authorization": "Bearer abc.def"}
    assert authentication_headers("headers", headers={"X-Api-Key": "k"}) == {"X-Api-Key": "k"}
    with pytest.raises(ValidationFailedError):
        authentication_headers("bearer", token="has space")
    assert json.loads(credential_payload("bearer", token="abc123def", headers=None)) == {"token": "abc123def"}
    assert json.loads(credential_payload("headers", token=None, headers={"X-Key": "v1"})) == {"headers": {"X-Key": "v1"}}


def test_basic_payload_round_trips_and_is_checked():
    payload = json.loads(credential_payload("basic", token=SECRET, headers=None, username="jane@example.com"))
    assert payload == {"username": "jane@example.com", "token": SECRET}
    with pytest.raises(ValidationFailedError) as e:
        credential_payload("basic", token=SECRET, headers=None, username="a:b")
    assert SECRET not in e.value.detail


async def test_basic_provider_serves_its_connection_and_never_prints():
    auth = FixedCredentialAuth("c1", "basic", username="jane@example.com", token=SECRET)
    assert SECRET not in repr(auth) and "jane" not in repr(auth)
    headers = await auth.request_headers(McpConnection("c1", "https://x.example/mcp", 5), None)
    assert decoded(headers["Authorization"]) == f"jane@example.com:{SECRET}"
    with pytest.raises(ValueError, match="another"):
        await auth.request_headers(McpConnection("c2", "https://x.example/mcp", 5), None)


def test_descriptor_offers_basic_after_the_existing_types():
    assert AUTH_TYPES[:4] == ("none", "bearer", "headers", "basic")
    assert check_auth_type("basic") == "basic"
    by_type = {d.type: d for d in auth_descriptors()}
    assert [d.type for d in auth_descriptors()][:4] == ["none", "bearer", "headers", "basic"]
    assert [(f.name, f.input) for f in by_type["basic"].fields] == [("username", "text"), ("token", "secret")]
    assert [(f.name, f.input) for f in by_type["bearer"].fields] == [("token", "secret")]
    assert [(f.name, f.input) for f in by_type["headers"].fields] == [("headers", "headers")]
