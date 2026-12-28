"""Lifecycle rules of MCP connections and their tools (pure).

    discovered -> invalid (reason kept) | pending review -> rejected | approved -> activated -> assigned -> executable
    approved --any model-facing definition change--> suspended, pending review
    any      --missing from a complete listing--> unavailable --returns--> inactive until re-activated

A synchronisation never changes an approved definition and never activates anything: it only records what the server lists
now and suspends what no longer matches. Nothing about a provider, server or tool is written here."""

import hashlib
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import (
    AUTH_BASIC,
    AUTH_BEARER,
    AUTH_ENTRA,
    AUTH_HEADERS,
    AUTH_NONE,
    AUTH_TYPES,
    MAX_AUTH_HEADERS,
    MAX_HEADER_VALUE_CHARS,
    MAX_USERNAME_CHARS,
    McpDiscovery,
    McpToolDefinition,
    authentication_headers,
)
from nexus.domain.tools import EFFECTS, effect_problems, retry_problems

KIND_MCP = "mcp"


class ServerState(StrEnum):
    UNVERIFIED = "unverified"  # configured, or changed since it last answered
    CONNECTED = "connected"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class CredentialState(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    REAUTH_REQUIRED = "reauth_required"


# Whose credential a connection with authentication uses. Only each user's own exists: a run uses the one of the person who
# started it, and nothing stands in for a missing one. The schema also allows one for the whole project; it is not offered.
# A connection's stored scope is not read (rows made while a project credential existed say so): whoever adds a second mode
# has to set those rows first.
SCOPE_USER = "user"
CREDENTIAL_SCOPES = ("project", SCOPE_USER)
ENABLED_CREDENTIAL_SCOPES = (SCOPE_USER,)


class ReviewState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ToolStatus(StrEnum):
    UNAVAILABLE = "unavailable"  # the server no longer lists it
    INVALID = "invalid"  # listed, but its definition is refused
    PENDING_REVIEW = "pending_review"  # never approved
    CHANGED = "changed"  # approved before, the listed definition differs: suspended until reviewed
    REJECTED = "rejected"
    INACTIVE = "inactive"  # approved, not activated
    ACTIVE = "active"


class Unusable(StrEnum):
    """Why an MCP tool cannot run. Stable codes: shown by the screens and part of a run's refusal code."""

    DISCONNECTED = "disconnected"
    INTEGRATION_DISABLED = "integration_disabled"
    NOT_CONNECTED = "not_connected"
    CREDENTIAL_UNAVAILABLE = "credential_unavailable"
    TOOL_UNAVAILABLE = "tool_unavailable"
    TOOL_INVALID = "tool_invalid"
    DEFINITION_NOT_APPROVED = "definition_not_approved"
    DEFINITION_CHANGED = "definition_changed"
    TOOL_INACTIVE = "tool_inactive"
    APPROVAL_NOT_BY_STARTER = "approval_not_by_starter"  # of a run's call: someone else approved the use of an account


_STATUS_PROBLEM = {
    ToolStatus.UNAVAILABLE: Unusable.TOOL_UNAVAILABLE,
    ToolStatus.INVALID: Unusable.TOOL_INVALID,
    ToolStatus.PENDING_REVIEW: Unusable.DEFINITION_NOT_APPROVED,
    ToolStatus.REJECTED: Unusable.DEFINITION_NOT_APPROVED,
    ToolStatus.CHANGED: Unusable.DEFINITION_CHANGED,
    ToolStatus.INACTIVE: Unusable.TOOL_INACTIVE,
}


@dataclass(frozen=True)
class ToolFacts:
    """What decides a catalogue tool's status."""

    present: bool
    rejection_reason: str | None
    current_fingerprint: str | None  # of the definition listed now
    current_review: str | None
    pinned_fingerprint: str | None  # of the approved definition the executable tool uses; None = never approved
    enabled: bool  # the executable tool is activated


def tool_status(facts: ToolFacts) -> ToolStatus:
    if not facts.present:
        return ToolStatus.UNAVAILABLE
    if facts.rejection_reason is not None:
        return ToolStatus.INVALID
    if facts.current_review == ReviewState.REJECTED:
        return ToolStatus.REJECTED
    if facts.current_review == ReviewState.APPROVED and facts.current_fingerprint == facts.pinned_fingerprint:
        return ToolStatus.ACTIVE if facts.enabled else ToolStatus.INACTIVE
    return ToolStatus.PENDING_REVIEW if facts.pinned_fingerprint is None else ToolStatus.CHANGED


def connection_problem(*, enabled: bool, state: str, auth_type: str, credential_state: str | None) -> Unusable | None:
    """Why one person can use none of the connection's tools. `credential_state`: of their own credential, None = none."""
    if state == ServerState.DISCONNECTED:
        return Unusable.DISCONNECTED
    if not enabled:
        return Unusable.INTEGRATION_DISABLED
    if auth_type != AUTH_NONE and credential_state != CredentialState.ACTIVE:
        return Unusable.CREDENTIAL_UNAVAILABLE
    if state != ServerState.CONNECTED:
        return Unusable.NOT_CONNECTED
    return None


def unusable_reason(
    *, enabled: bool, state: str, auth_type: str, credential_state: str | None, status: ToolStatus
) -> Unusable | None:
    """None = this person can execute it now. The connection is judged first: it explains why its tools were deactivated."""
    return connection_problem(enabled=enabled, state=state, auth_type=auth_type, credential_state=credential_state) or (
        _STATUS_PROBLEM.get(status)
    )


def shared_unusable_reason(*, enabled: bool, state: str, status: ToolStatus) -> Unusable | None:
    """Why NOBODY can execute it, whatever account they connected. What managing it and assigning it to agents depend on."""
    return unusable_reason(enabled=enabled, state=state, auth_type=AUTH_NONE, credential_state=None, status=status)


# Failures that show the connection cannot be used as configured; any other failure may pass by itself.
_BREAKING_FAILURES = frozenset(
    {"mcp.auth_failed", "mcp.authorization_required", "mcp.egress_denied", "mcp.redirect_refused", "mcp.invalid_connection"}
)
AUTH_FAILURE = "mcp.auth_failed"


# What one person's operation may meet because of their own token or access: it says nothing about anybody else's.
_PERSONAL_FAILURES = frozenset(
    {AUTH_FAILURE, "mcp.authorization_required", "mcp.definition_changed", "mcp.redirect_refused", "mcp.tool_unavailable"}
)


def concerns_only_the_caller(auth_type: str, code: str) -> bool:
    """With personal credentials such a failure must leave the connection, which everybody shares, as it is."""
    return auth_type != AUTH_NONE and code in _PERSONAL_FAILURES


def state_after_failure(state: str, code: str) -> str:
    if state == ServerState.DISCONNECTED:
        return ServerState.DISCONNECTED
    if state == ServerState.CONNECTED and code not in _BREAKING_FAILURES:
        return ServerState.CONNECTED
    return ServerState.ERROR


# -- synchronisation ----------------------------------------------------------------------------------------------------
class SyncChange(StrEnum):
    ADDED = "added"
    CHANGED = "changed"
    RETURNED = "returned"
    MISSING = "missing"
    INVALID = "invalid"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class KnownTool:
    """A catalogue entry as it is stored."""

    present: bool
    rejection_reason: str | None
    current_fingerprint: str | None


@dataclass(frozen=True)
class SyncStep:
    remote_name: str
    change: SyncChange
    definition: McpToolDefinition | None = None  # the listed definition (None: missing or invalid)
    reason: str | None = None  # why it is invalid

    @property
    def suspends(self) -> bool:
        """The executable tool must be deactivated: only a person may activate it again."""
        return self.change not in (SyncChange.ADDED, SyncChange.UNCHANGED)


def _listed_change(known: KnownTool | None, definition: McpToolDefinition) -> SyncChange:
    if known is None:
        return SyncChange.ADDED
    if known.current_fingerprint is not None and known.current_fingerprint != definition.fingerprint:
        return SyncChange.CHANGED
    if not known.present or known.rejection_reason is not None:
        return SyncChange.RETURNED
    return SyncChange.UNCHANGED


def plan_sync(known: Mapping[str, KnownTool], discovery: McpDiscovery) -> list[SyncStep]:
    """The difference between the catalogue and one COMPLETE listing. Applying it twice changes nothing the second time."""
    steps = [SyncStep(d.name, _listed_change(known.get(d.name), d), d) for d in discovery.tools]
    seen = {s.remote_name for s in steps}
    for refused in discovery.rejected:
        if not refused.name or refused.name in seen:  # a name that cannot identify one entry
            continue
        seen.add(refused.name)
        entry = known.get(refused.name)
        same = entry is not None and entry.present and entry.rejection_reason == refused.reason
        steps.append(SyncStep(refused.name, SyncChange.UNCHANGED if same else SyncChange.INVALID, reason=refused.reason))
    steps += [SyncStep(name, SyncChange.MISSING) for name, entry in known.items() if name not in seen and entry.present]
    return steps


def changed_fields(approved: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """What differs between two stored definitions. Empty although they are different versions: only characters that are
    removed before storing (control or invisible ones) differ."""
    return [f for f in ("description", "input_schema", "output_schema", "annotations") if approved[f] != current[f]]


# -- names --------------------------------------------------------------------------------------------------------------
MAX_ALIAS_CHARS = 24
MAX_LOCAL_NAME_CHARS = 64  # the strictest function-name limit among the supported model providers
_ALIAS = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")
_NOT_LOCAL = re.compile(r"[^A-Za-z0-9_-]")


def alias_from_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower())[:MAX_ALIAS_CHARS].strip("-")
    return slug or KIND_MCP


def check_alias(alias: str) -> str:
    if len(alias) > MAX_ALIAS_CHARS or not _ALIAS.fullmatch(alias):
        raise ValidationFailedError(
            f"alias must be at most {MAX_ALIAS_CHARS} characters: lower-case letters and digits, separated by single '-' or '_'"
        )
    return alias


def numbered_alias(alias: str, number: int) -> str:
    suffix = f"-{number}"
    return alias[: MAX_ALIAS_CHARS - len(suffix)].rstrip("-_") + suffix


def local_tool_name(alias: str, remote_name: str, taken: Collection[str]) -> str:
    """`<alias>__<remote name>` in the alphabet and length every model provider accepts. A short hash of the remote name is
    added when it is too long or already used. `taken`: lower-case names in use. The caller stores the result: it never
    changes afterwards."""
    base = f"{alias}__{_NOT_LOCAL.sub('_', remote_name)}"
    if len(base) <= MAX_LOCAL_NAME_CHARS and base.lower() not in taken:
        return base
    attempt = 0
    while True:
        digest = hashlib.sha256(f"{remote_name}\x00{attempt}".encode()).hexdigest()[:8]
        candidate = f"{base[: MAX_LOCAL_NAME_CHARS - len(digest) - 1]}_{digest}"
        if candidate.lower() not in taken:
            return candidate
        attempt += 1


# -- configuration ------------------------------------------------------------------------------------------------------
def check_server_name(name: str) -> str:
    cleaned = name.strip()
    if not 1 <= len(cleaned) <= 120 or any(ord(c) < 32 for c in cleaned):
        raise ValidationFailedError("name must be 1-120 printable characters")
    return cleaned


def check_server_timeout(seconds: int | None, *, max_seconds: float) -> int | None:
    """None = the platform's own request timeout."""
    if seconds is not None and not 0 < seconds <= max_seconds:
        raise ValidationFailedError(f"timeoutSeconds must be between 1 and {max_seconds:g}, or empty")
    return seconds


def url_origin(url: str) -> str:
    parts = urlsplit(url)
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{(parts.hostname or '').lower()}:{parts.port or default}"


def credential_payload(
    auth_type: str, *, token: str | None, headers: Mapping[str, str] | None, username: str | None = None
) -> str:
    """The checked credential as it is encrypted. Messages name the problem, never a value."""
    if auth_type == AUTH_NONE:
        raise ValidationFailedError("this connection uses no authentication: there is no credential to store")
    if auth_type == AUTH_ENTRA:
        raise ValidationFailedError("this connection uses a Microsoft sign-in: connect with 'Sign in with Microsoft'")
    authentication_headers(auth_type, token=token, headers=headers, username=username)
    if auth_type == AUTH_BEARER:
        return json.dumps({"token": token})
    if auth_type == AUTH_BASIC:
        return json.dumps({"username": username, "token": token})
    return json.dumps({"headers": dict(headers or {})})


@dataclass(frozen=True)
class AuthField:
    name: str  # the request field of the credential
    label: str
    input: str  # "secret" (one hidden value) | "text" (one visible value) | "headers" (name/value pairs) | "oauth" (sign in)
    max_length: int
    max_items: int | None = None


@dataclass(frozen=True)
class AuthDescriptor:
    type: str
    label: str
    description: str
    fields: tuple[AuthField, ...]


_DESCRIPTORS = {
    AUTH_NONE: AuthDescriptor(AUTH_NONE, "No authentication", "The server accepts requests without a credential.", ()),
    AUTH_BEARER: AuthDescriptor(
        AUTH_BEARER,
        "Bearer token",
        "Sent as `Authorization: Bearer <token>`.",
        (AuthField("token", "Token", "secret", MAX_HEADER_VALUE_CHARS),),
    ),
    AUTH_HEADERS: AuthDescriptor(
        AUTH_HEADERS,
        "Custom headers",
        "Sent with every request, for example an API key or a Basic `Authorization` value.",
        (AuthField("headers", "Headers", "headers", MAX_HEADER_VALUE_CHARS, MAX_AUTH_HEADERS),),
    ),
    AUTH_BASIC: AuthDescriptor(
        AUTH_BASIC,
        "E-mail or user name + API token",
        "For servers using Basic authentication, such as Atlassian (Jira, Confluence): enter your account's e-mail address "
        "and an API token, as they are. The `Authorization` header is built for you.",
        (
            AuthField("username", "E-mail or user name", "text", MAX_USERNAME_CHARS),
            AuthField("token", "API token", "secret", MAX_HEADER_VALUE_CHARS),
        ),
    ),
    AUTH_ENTRA: AuthDescriptor(
        AUTH_ENTRA,
        "Microsoft Entra ID (sign in)",
        "Each person signs in with their Microsoft work account; nothing is typed or pasted. Access is renewed automatically "
        "and ends when the account is disabled or the sign-in is removed. "
        "For Azure DevOps and other Microsoft-protected servers.",
        (AuthField("microsoft", "Microsoft account", "oauth", 0),),
    ),
}


def auth_descriptors(offered: Collection[str] | None = None) -> tuple[AuthDescriptor, ...]:
    """The authentication types in their fixed order; `offered` leaves out those this deployment cannot use."""
    return tuple(_DESCRIPTORS[t] for t in AUTH_TYPES if offered is None or t in offered)


def check_auth_type(auth_type: str) -> str:
    if auth_type not in AUTH_TYPES:
        raise ValidationFailedError(f"authentication type must be one of {list(AUTH_TYPES)}")
    return auth_type


# -- review -------------------------------------------------------------------------------------------------------------
HARMLESS_EFFECTS = frozenset({"read", "compute"})  # never for a tool its server declares destructive


def declares_destructive(annotations: Mapping[str, bool]) -> bool:
    return annotations.get("destructiveHint") is True and annotations.get("readOnlyHint") is not True


def check_review_policy(policy: Mapping[str, Any], annotations: Mapping[str, bool], *, max_timeout_seconds: float) -> None:
    """The reviewer decides the policy. A server's annotations may only tighten it, and never make a tool idempotent."""
    problems: list[str] = []
    if policy["effect"] not in EFFECTS:
        problems.append(f"effect must be one of {sorted(EFFECTS)}")
    problems += effect_problems(policy)
    if declares_destructive(annotations):
        if not policy["requires_approval"]:
            problems.append("the server declares this tool destructive: it must require approval")
        if policy["effect"] in HARMLESS_EFFECTS:
            problems.append(f"the server declares this tool destructive: the effect cannot be '{policy['effect']}'")
    timeout = policy.get("timeout_seconds")
    if timeout is not None and not 0 < timeout <= max_timeout_seconds:
        problems.append(f"timeoutSeconds must be between 1 and {max_timeout_seconds:g}, or empty")
    problems += retry_problems(policy)
    if problems:
        raise ValidationFailedError("; ".join(problems))
