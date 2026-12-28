"""MCP integration rules (pure). Everything here treats a server's data as hostile input: tool definitions are discovered at
run time and nothing about any provider, server or tool is written into the code.

* A definition's FINGERPRINT covers everything the model is shown or that changes how a call is governed: name, description,
  input schema, output schema and the safety annotations. Any change gives a new fingerprint.
* Schema keywords whose cost a server controls (regular expressions, references) are never evaluated here: arguments of such a
  tool get a bounded structural check and the server remains the validator.
* Authentication is "headers for a connection". New schemes (OAuth) only need to produce headers.
"""

import base64
import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from jsonschema import Draft7Validator, Draft201909Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError

from nexus.core.errors import ValidationFailedError
from nexus.domain.tools import MAX_SCHEMA_BYTES, SCHEMA_DIALECT, check_schema_nesting

# -- authentication --------------------------------------------------------------------------------------------------
AUTH_NONE = "none"
AUTH_BEARER = "bearer"
AUTH_HEADERS = "headers"
AUTH_BASIC = "basic"  # HTTP Basic: the user enters a user name (often an e-mail) and a token; the header is built here
AUTH_ENTRA = "entra"  # Microsoft Entra ID delegated sign-in: the user signs in; nothing is typed, and the token is refreshed
AUTH_TYPES = (AUTH_NONE, AUTH_BEARER, AUTH_HEADERS, AUTH_BASIC, AUTH_ENTRA)
FIXED_CREDENTIAL_TYPES = (AUTH_BEARER, AUTH_HEADERS, AUTH_BASIC)  # a value the user enters, sent as it is
MAX_AUTH_HEADERS = 20
MAX_HEADER_VALUE_CHARS = 8192
MAX_USERNAME_CHARS = 256
# Set by the protocol or the transport: a configured credential may never replace them.
_RESERVED_HEADERS = frozenset(
    {"host", "accept", "accept-encoding", "connection", "cookie", "expect", "keep-alive", "last-event-id", "te", "trailer",
     "transfer-encoding", "upgrade"}
)  # fmt: skip
_RESERVED_PREFIXES = ("content-", "mcp-", "proxy-")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}")
_HEADER_VALUE = re.compile(r"[\x21-\x7e](?:[\x20-\x7e\t]*[\x21-\x7e])?")
_SECRET_QUERY = re.compile(r"token|secret|passw|api[-_]?key|access[-_]?key|auth|credential|signature|^sig$|^key$", re.IGNORECASE)


def authentication_headers(
    auth_type: str,
    *,
    token: str | None = None,
    headers: Mapping[str, str] | None = None,
    username: str | None = None,
) -> dict[str, str]:
    """The request headers for a stored credential. Messages name the problem, never a value."""
    if auth_type not in AUTH_TYPES:
        raise ValidationFailedError(f"authentication type must be one of {list(AUTH_TYPES)}")
    if (
        (token is not None and auth_type not in (AUTH_BEARER, AUTH_BASIC))
        or (headers and auth_type != AUTH_HEADERS)
        or (username is not None and auth_type != AUTH_BASIC)
    ):
        raise ValidationFailedError(f"the credential does not match authentication type '{auth_type}'")
    if auth_type == AUTH_NONE:
        return {}
    if auth_type == AUTH_ENTRA:
        raise ValidationFailedError("this connection uses a Microsoft sign-in: there is no value to enter")
    if auth_type == AUTH_BEARER:
        if not _is_token(token):
            raise ValidationFailedError("a bearer token is required: printable ASCII without spaces")
        return {"Authorization": f"Bearer {token}"}
    if auth_type == AUTH_BASIC:
        return {"Authorization": _basic_authorization(username, token)}
    if not headers or len(headers) > MAX_AUTH_HEADERS:
        raise ValidationFailedError(f"between 1 and {MAX_AUTH_HEADERS} headers are required")
    seen: set[str] = set()
    for name, value in headers.items():
        low = name.lower()
        if not _HEADER_NAME.fullmatch(name):
            raise ValidationFailedError("a header name contains characters that are not allowed")
        if low in _RESERVED_HEADERS or low.startswith(_RESERVED_PREFIXES):
            raise ValidationFailedError(f"the header '{name}' is set by the protocol and cannot be configured")
        if low in seen:
            raise ValidationFailedError(f"the header '{name}' is given twice")
        if len(value) > MAX_HEADER_VALUE_CHARS or not _HEADER_VALUE.fullmatch(value):
            raise ValidationFailedError(f"the value of header '{name}' must be printable ASCII without line breaks")
        seen.add(low)
    return dict(headers)


def _is_token(token: str | None) -> bool:
    if not token:
        return False
    return len(token) <= MAX_HEADER_VALUE_CHARS and re.fullmatch(r"[\x21-\x7e]+", token) is not None


def _basic_authorization(username: str | None, token: str | None) -> str:
    """RFC 7617: `Basic base64(user-id ":" password)`, UTF-8. A colon cannot be part of the user-id: it would move the split."""
    if (
        not username
        or len(username) > MAX_USERNAME_CHARS
        or ":" in username
        or username != username.strip()
        or any(unicodedata.category(c).startswith("C") for c in username)
    ):
        raise ValidationFailedError(
            f"a user name is required: up to {MAX_USERNAME_CHARS} characters, without a colon or control characters"
        )
    if not _is_token(token):
        raise ValidationFailedError("a token is required: printable ASCII without spaces")
    encoded = base64.b64encode(f"{username}:{token}".encode()).decode("ascii")
    if len(encoded) + 6 > MAX_HEADER_VALUE_CHARS:
        raise ValidationFailedError("the user name and token are too long together")
    return f"Basic {encoded}"


# -- delegated sign-in (Microsoft Entra ID) -------------------------------------------------------------------------------
MAX_OAUTH_SCOPES = 10
# added by the sign-in itself: asking for them here would only hide a mistake
_IMPLICIT_SCOPES = frozenset({"openid", "profile", "offline_access", "email"})
_SCOPE = re.compile(
    r"(?:https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~%-]+)*/?(?:/[A-Za-z0-9._~-]+)?"
    r"|api://[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*"
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/[A-Za-z0-9._~-]+)"
)


def check_oauth_scopes(scopes: Any) -> list[str]:
    """What a Microsoft sign-in asks for, e.g. `https://mcp.dev.azure.com/.default`: 1 to 10 resource scopes, each a URI or
    `<application id>/<scope>`. Duplicates are dropped; the order is kept."""
    if not isinstance(scopes, list | tuple) or not scopes:
        raise ValidationFailedError("at least one scope is required, e.g. https://mcp.dev.azure.com/.default")
    cleaned: list[str] = []
    for scope in scopes:
        if not isinstance(scope, str) or not scope.strip():
            raise ValidationFailedError("a scope must be text")
        value = scope.strip()
        if value.lower() in _IMPLICIT_SCOPES:
            raise ValidationFailedError(f"'{value}' is added by the sign-in itself: leave it out")
        if len(value) > 300 or not _SCOPE.fullmatch(value):
            raise ValidationFailedError(
                "a scope must be a resource URI (https://… or api://…) or <application id>/<scope>, "
                "e.g. https://mcp.dev.azure.com/.default"
            )
        if value not in cleaned:
            cleaned.append(value)
    if len(cleaned) > MAX_OAUTH_SCOPES:
        raise ValidationFailedError(f"at most {MAX_OAUTH_SCOPES} scopes")
    return cleaned


@dataclass(frozen=True)
class DelegatedCredential:
    """One person's stored delegated sign-in for one connection, decrypted for one operation. `sealed_state` is what the
    sign-in library keeps (refresh token included): never printed."""

    id: Any  # the mcp_credentials row
    generation: int  # of the stored value; a newer sign-in has a higher one
    url: str
    scopes: tuple[str, ...]
    sealed_state: str = field(repr=False)


def check_server_url(url: str) -> str:
    """Shape only. Where the URL may point is decided by the egress policy, per request."""
    problem = "the MCP server URL must be an absolute http(s) URL without user information or fragment"
    if not url or len(url) > 2048 or any(ord(c) <= 32 for c in url):
        raise ValidationFailedError(problem)
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        raise ValidationFailedError(problem) from None
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc or parts.fragment:
        raise ValidationFailedError(problem)
    if any(_SECRET_QUERY.search(name) for name, _ in parse_qsl(parts.query, keep_blank_values=True)):
        raise ValidationFailedError("credentials must not be part of the URL: use the authentication settings")
    return url


# -- connections, definitions, results --------------------------------------------------------------------------------
@dataclass(frozen=True)
class McpConnection:
    id: str
    url: str
    timeout_seconds: float  # per request; the egress policy's total timeout is the ceiling


@dataclass(frozen=True)
class McpLimits:
    """Operator limits, from settings. They apply to every server alike."""

    max_tools: int
    max_discovery_pages: int
    max_concurrent_calls: int  # per connection, per process
    operation_timeout_seconds: float  # one whole discovery or call, however many requests it needs
    max_description_chars: int
    max_output_chars: int


@dataclass(frozen=True)
class McpToolDefinition:
    name: str  # the server's own name, used on the wire
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    annotations: dict[str, bool]  # the server's claims: they may tighten a policy, never relax it
    fingerprint: str


@dataclass(frozen=True)
class McpRejectedTool:
    name: str
    reason: str


@dataclass(frozen=True)
class McpDiscovery:
    protocol_version: str
    tools: tuple[McpToolDefinition, ...]
    rejected: tuple[McpRejectedTool, ...]


class McpOutcome(StrEnum):
    NOT_EXECUTED = "not_executed"  # provably never sent
    COMPLETED = "completed"  # the server answered the call (successfully or with a tool error)
    UNKNOWN = "outcome_unknown"  # sent, no trustworthy answer: it may or may not have run


@dataclass(frozen=True)
class McpCallResult:
    outcome: McpOutcome
    ok: bool
    content: str
    error_code: str | None = None
    cause: str | None = None  # for UNKNOWN: why there is no answer
    truncated: bool = False
    output_size: int = 0


# -- schemas ----------------------------------------------------------------------------------------------------------
_DIALECTS: dict[str, Any] = {
    SCHEMA_DIALECT: Draft202012Validator,
    "https://json-schema.org/draft/2019-09/schema": Draft201909Validator,
    "http://json-schema.org/draft-07/schema": Draft7Validator,
    "https://json-schema.org/draft-07/schema": Draft7Validator,
}
_SERVER_COSTED_KEYWORDS = frozenset({"pattern", "patternProperties", "$ref", "$dynamicRef", "$recursiveRef"})
_NAMED_SUBSCHEMAS = frozenset({"properties", "$defs", "definitions", "dependentSchemas", "dependencies"})  # keys are names
_DATA_KEYWORDS = frozenset({"enum", "const", "default", "examples"})  # values are data, not schemas
# Names the MCP client's call signature or protocol takes for itself: such an argument could not be delivered.
RESERVED_ARGUMENT_NAMES = frozenset({"self", "tool_name", "_meta"})
_ANNOTATIONS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
MAX_TOOL_NAME_CHARS = 128
_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "object": (dict,), "array": (list,),
    "null": (type(None),),
}  # fmt: skip


def _dialect(schema: Mapping[str, Any]) -> Any:
    declared = schema.get("$schema", SCHEMA_DIALECT)
    return _DIALECTS.get(declared.rstrip("#")) if isinstance(declared, str) else None


def uses_server_costed_keywords(schema: Any) -> bool:
    """True when evaluating this schema could take time its author chooses (a regular expression, reference fan-out)."""
    if isinstance(schema, list):
        return any(uses_server_costed_keywords(v) for v in schema)
    if not isinstance(schema, dict):
        return False
    for key, value in schema.items():
        if key in _SERVER_COSTED_KEYWORDS:
            return True
        if key in _DATA_KEYWORDS:
            continue
        if key in _NAMED_SUBSCHEMAS and isinstance(value, dict):
            value = list(value.values())
        if uses_server_costed_keywords(value):
            return True
    return False


def _check_schema(schema: Any, label: str) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise ValidationFailedError(f"{label} is not a JSON Schema object")
    try:
        check_schema_nesting(schema)  # first: bounds the depth for everything below
    except ValidationFailedError as e:
        raise ValidationFailedError(e.detail.replace("parametersSchema", label)) from None
    if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        raise ValidationFailedError(f"{label} is too large")
    validator = _dialect(schema)
    if validator is None:
        raise ValidationFailedError(f"{label} declares a JSON Schema dialect that is not supported")
    try:
        validator.check_schema(schema)
    except (SchemaError, RecursionError, OverflowError, ValueError, TypeError, re.error):
        raise ValidationFailedError(f"{label} is not a valid JSON Schema") from None
    return schema


def _hidden(c: str) -> bool:
    return unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs") and c not in "\n\t"


def _visible(text: str) -> str:
    """Control and invisible formatting characters can hide instructions from the person reviewing a definition."""
    return "".join(c for c in text if not _hidden(c))


def _clean_schema(node: Any) -> Any:
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if any(_hidden(c) for c in key):
            raise ValidationFailedError("inputSchema has a name containing control or invisible characters")
        if key in _DATA_KEYWORDS:
            out[key] = value
        elif key in ("description", "title") and isinstance(value, str):
            out[key] = _visible(value)
        else:
            out[key] = _clean_schema(value)
    return out


def _check_storable(schema: Any, label: str) -> None:
    """A definition is persisted and sent on as JSON text: NUL, unpaired surrogates and non-finite numbers cannot be."""
    try:
        encoded = json.dumps(schema, ensure_ascii=False, allow_nan=False)
        encoded.encode()
    except (ValueError, UnicodeError):
        raise ValidationFailedError(f"{label} holds a value that cannot be stored (non-finite number or broken text)") from None
    if "\\u0000" in encoded.replace("\\\\", ""):  # an escaped NUL, not the six literal characters
        raise ValidationFailedError(f"{label} holds a NUL character")


def definition_fingerprint(
    name: str, description: str, input_schema: Any, output_schema: Any, annotations: Mapping[str, bool]
) -> str:
    document = [name, description, input_schema, output_schema, dict(annotations)]
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def definition_from_wire(raw: Mapping[str, Any], *, max_description_chars: int) -> McpToolDefinition:
    """One entry of a `tools/list` result, as received. Raises ValidationFailedError with a reason safe to show."""
    name = raw.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= MAX_TOOL_NAME_CHARS or any(_hidden(c) or c in "\n\t" for c in name):
        raise ValidationFailedError(f"the tool name must be 1-{MAX_TOOL_NAME_CHARS} printable characters")
    description = raw.get("description") or ""
    if not isinstance(description, str) or len(description) > max_description_chars:
        raise ValidationFailedError(f"the description must be text of at most {max_description_chars} characters")
    input_schema = _check_schema(raw.get("inputSchema"), "inputSchema")
    if input_schema.get("type") != "object":
        raise ValidationFailedError("inputSchema must have type 'object'")
    properties = input_schema.get("properties")
    if reserved := sorted(RESERVED_ARGUMENT_NAMES & set(properties if isinstance(properties, dict) else ())):
        raise ValidationFailedError(f"inputSchema declares parameter names the MCP client reserves: {reserved}")
    output_schema = raw.get("outputSchema")
    if output_schema is not None:
        output_schema = _check_schema(output_schema, "outputSchema")
    given = raw.get("annotations")
    annotations = {k: given[k] for k in _ANNOTATIONS if isinstance(given, Mapping) and isinstance(given.get(k), bool)}
    cleaned = _clean_schema(input_schema)
    _check_storable(cleaned, "inputSchema")
    _check_storable(output_schema, "outputSchema")
    return McpToolDefinition(
        name=name,
        description=_visible(description),
        input_schema=cleaned,
        output_schema=output_schema,
        annotations=annotations,
        fingerprint=definition_fingerprint(name, description, input_schema, output_schema, annotations),
    )


def _structural_problems(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> list[str]:
    properties: dict[str, Any] = p if isinstance(p := schema.get("properties"), dict) else {}
    required: list[Any] = r if isinstance(r := schema.get("required"), list) else []
    problems = [f"/{n}: required" for n in required if isinstance(n, str) and n not in arguments]
    if schema.get("additionalProperties") is False and "patternProperties" not in schema:
        problems += [f"/{n}: additionalProperties" for n in arguments if n not in properties]
    for name, value in arguments.items():
        declared = properties.get(name)
        kinds = declared.get("type") if isinstance(declared, dict) else None
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not isinstance(kinds, list) or not all(k in _TYPES for k in kinds):
            continue
        if not any(isinstance(value, _TYPES[k]) and (k == "boolean" or not isinstance(value, bool)) for k in kinds):
            problems.append(f"/{name}: type")
    return problems


def mcp_argument_problems(definition: McpToolDefinition, arguments: Mapping[str, Any]) -> list[str]:
    """Paths and rule names only: argument VALUES are never echoed."""
    if reserved := sorted(RESERVED_ARGUMENT_NAMES & set(arguments)):
        return [f"/{n}: reserved" for n in reserved]
    schema = definition.input_schema
    if uses_server_costed_keywords(schema):
        return _structural_problems(schema, arguments)[:5]
    errors = sorted(_dialect(schema)(schema).iter_errors(dict(arguments)), key=lambda e: [str(p) for p in e.absolute_path])
    return [f"/{'/'.join(map(str, e.absolute_path))}: {e.validator}" for e in errors[:5]]
