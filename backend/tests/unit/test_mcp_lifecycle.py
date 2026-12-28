"""MCP lifecycle rules: statuses, synchronisation planning, names, configuration and review policy (pure)."""

import json

import pytest

from nexus.core.errors import ValidationFailedError
from nexus.domain.integrations import McpDiscovery, McpRejectedTool, McpToolDefinition, definition_from_wire
from nexus.domain.mcp_lifecycle import (
    MAX_ALIAS_CHARS,
    MAX_LOCAL_NAME_CHARS,
    KnownTool,
    ServerState,
    SyncChange,
    ToolFacts,
    ToolStatus,
    Unusable,
    alias_from_name,
    changed_fields,
    check_alias,
    check_review_policy,
    check_server_timeout,
    concerns_only_the_caller,
    connection_problem,
    credential_payload,
    local_tool_name,
    numbered_alias,
    plan_sync,
    shared_unusable_reason,
    state_after_failure,
    tool_status,
    unusable_reason,
    url_origin,
)


def facts(**changes) -> ToolFacts:
    base = dict(
        present=True,
        rejection_reason=None,
        current_fingerprint="a",
        current_review="approved",
        pinned_fingerprint="a",
        enabled=True,
    )
    return ToolFacts(**(base | changes))


@pytest.mark.parametrize(
    "changes, status",
    [
        ({}, ToolStatus.ACTIVE),
        ({"enabled": False}, ToolStatus.INACTIVE),
        ({"present": False}, ToolStatus.UNAVAILABLE),
        ({"rejection_reason": "bad"}, ToolStatus.INVALID),
        ({"current_review": "pending", "current_fingerprint": "b"}, ToolStatus.CHANGED),
        ({"current_review": "pending", "pinned_fingerprint": None}, ToolStatus.PENDING_REVIEW),
        ({"current_review": "rejected", "current_fingerprint": "b"}, ToolStatus.REJECTED),
        # the server went back to an older approved definition that is not the pinned one: it needs a new decision
        ({"current_fingerprint": "older"}, ToolStatus.CHANGED),
    ],
)
def test_tool_status(changes, status):
    assert tool_status(facts(**changes)) == status


def test_a_connection_problem_explains_before_the_tool_status():
    ok = dict(enabled=True, state="connected", auth_type="bearer", credential_state="active")
    assert connection_problem(**ok) is None
    assert unusable_reason(**ok, status=ToolStatus.ACTIVE) is None
    assert unusable_reason(**ok, status=ToolStatus.CHANGED) == Unusable.DEFINITION_CHANGED
    assert unusable_reason(**ok | {"state": "disconnected"}, status=ToolStatus.INACTIVE) == Unusable.DISCONNECTED
    assert connection_problem(**ok | {"enabled": False}) == Unusable.INTEGRATION_DISABLED
    assert connection_problem(**ok | {"state": "unverified"}) == Unusable.NOT_CONNECTED
    for state in (None, "revoked", "expired", "reauth_required"):
        assert connection_problem(**ok | {"credential_state": state}) == Unusable.CREDENTIAL_UNAVAILABLE
    assert connection_problem(**ok | {"auth_type": "none", "credential_state": None}) is None


def test_what_nobody_can_use_is_judged_without_anyones_credential():
    ok = dict(enabled=True, state="connected", status=ToolStatus.ACTIVE)
    assert shared_unusable_reason(**ok) is None
    assert shared_unusable_reason(**ok | {"state": "disconnected"}) == Unusable.DISCONNECTED
    assert shared_unusable_reason(**ok | {"enabled": False}) == Unusable.INTEGRATION_DISABLED
    assert shared_unusable_reason(**ok | {"state": "error"}) == Unusable.NOT_CONNECTED
    assert shared_unusable_reason(**ok | {"status": ToolStatus.CHANGED}) == Unusable.DEFINITION_CHANGED


@pytest.mark.parametrize(
    "auth_type, code, personal",
    [
        ("bearer", "mcp.auth_failed", True),
        ("headers", "mcp.authorization_required", True),
        ("bearer", "mcp.tool_unavailable", True),
        ("bearer", "mcp.definition_changed", True),
        ("bearer", "mcp.redirect_refused", True),
        ("bearer", "mcp.egress_denied", False),  # follows from the address: the same for everybody
        ("bearer", "mcp.invalid_connection", False),
        ("none", "mcp.auth_failed", False),  # there is no personal credential
        ("none", "mcp.definition_changed", False),
    ],
)
def test_which_failures_are_one_persons_own(auth_type, code, personal):
    assert concerns_only_the_caller(auth_type, code) is personal


@pytest.mark.parametrize(
    "state, code, after",
    [
        ("connected", "mcp.unreachable", ServerState.CONNECTED),
        ("connected", "mcp.timeout", ServerState.CONNECTED),
        ("connected", "mcp.auth_failed", ServerState.ERROR),
        ("connected", "mcp.egress_denied", ServerState.ERROR),
        ("unverified", "mcp.unreachable", ServerState.ERROR),
        ("disconnected", "mcp.unreachable", ServerState.DISCONNECTED),
    ],
)
def test_state_after_a_failure(state, code, after):
    assert state_after_failure(state, code) == after


def definition(name: str, fingerprint: str = "f1") -> McpToolDefinition:
    return McpToolDefinition(name, "", {"type": "object"}, None, {}, fingerprint)


def listing(*tools: McpToolDefinition, rejected: tuple[McpRejectedTool, ...] = ()) -> McpDiscovery:
    return McpDiscovery("2025-11-25", tools, rejected)


def changes_of(known: dict, discovery: McpDiscovery) -> dict[str, tuple[SyncChange, bool]]:
    return {s.remote_name: (s.change, s.suspends) for s in plan_sync(known, discovery)}


def test_a_sync_plan_reports_every_difference_and_suspends_what_no_longer_matches():
    known = {
        "same": KnownTool(True, None, "f1"),
        "edited": KnownTool(True, None, "f1"),
        "gone": KnownTool(True, None, "f1"),
        "long_gone": KnownTool(False, None, "f1"),
        "back": KnownTool(False, None, "f1"),
        "fixed": KnownTool(True, "was refused", None),
        "broken": KnownTool(True, None, "f1"),
        "still_broken": KnownTool(True, "refused", None),
    }
    discovery = listing(
        definition("same"),
        definition("edited", "f2"),
        definition("back"),
        definition("fixed"),
        definition("new"),
        rejected=(McpRejectedTool("broken", "refused"), McpRejectedTool("still_broken", "refused"), McpRejectedTool("", "x")),
    )
    assert changes_of(known, discovery) == {
        "same": (SyncChange.UNCHANGED, False),
        "edited": (SyncChange.CHANGED, True),
        "back": (SyncChange.RETURNED, True),
        "fixed": (SyncChange.RETURNED, True),
        "new": (SyncChange.ADDED, False),
        "broken": (SyncChange.INVALID, True),
        "still_broken": (SyncChange.UNCHANGED, False),
        "gone": (SyncChange.MISSING, True),
    }


def test_planning_the_same_listing_again_changes_nothing():
    known = {"a": KnownTool(True, None, "f1"), "b": KnownTool(True, "refused", None), "c": KnownTool(False, None, "f1")}
    discovery = listing(definition("a"), rejected=(McpRejectedTool("b", "refused"),))
    assert {s.change for s in plan_sync(known, discovery)} == {SyncChange.UNCHANGED}


def test_changed_fields_name_what_differs():
    old = {"description": "a", "input_schema": {"type": "object"}, "output_schema": None, "annotations": {}}
    assert changed_fields(old, old | {"description": "b", "annotations": {"readOnlyHint": True}}) == [
        "description",
        "annotations",
    ]
    assert changed_fields(old, dict(old)) == []


def test_local_names_fit_every_provider_and_stay_unique():
    assert local_tool_name("jira", "search.issues v2", set()) == "jira__search_issues_v2"
    long = local_tool_name("a" * MAX_ALIAS_CHARS, "x" * 128, set())
    assert len(long) == MAX_LOCAL_NAME_CHARS
    assert long != local_tool_name("a" * MAX_ALIAS_CHARS, "x" * 127, set())
    first = local_tool_name("jira", "Search", set())
    second = local_tool_name("jira", "search", {first.lower()})
    third = local_tool_name("jira", "search", {first.lower(), second.lower()})
    assert len({first.lower(), second.lower(), third.lower()}) == 3
    assert all(c.isascii() and (c.isalnum() or c in "_-") for c in local_tool_name("jira", "ünï/cöde 工具", set()))


def test_aliases():
    assert alias_from_name("  Jira (Cloud) ") == "jira-cloud"
    assert alias_from_name("工具") == "mcp"
    assert len(alias_from_name("n" * 100)) == MAX_ALIAS_CHARS
    assert len(numbered_alias("n" * MAX_ALIAS_CHARS, 12)) == MAX_ALIAS_CHARS
    assert check_alias("git_hub-2") == "git_hub-2"
    for bad in ("", "A", "a__b", "-a", "a-", "a b", "x" * (MAX_ALIAS_CHARS + 1)):
        with pytest.raises(ValidationFailedError):
            check_alias(bad)


def test_configuration_rules():
    assert check_server_timeout(None, max_seconds=30) is None
    for bad in (0, 31):
        with pytest.raises(ValidationFailedError):
            check_server_timeout(bad, max_seconds=30)
    assert url_origin("https://Example.com/mcp") == url_origin("https://example.com:443/other?x=1")
    assert url_origin("https://example.com/mcp") != url_origin("http://example.com/mcp")
    assert url_origin("https://example.com/mcp") != url_origin("https://example.com:8443/mcp")


def test_credential_payload_is_checked_and_never_echoed():
    assert json.loads(credential_payload("bearer", token="abc123def", headers=None)) == {"token": "abc123def"}
    assert json.loads(credential_payload("headers", token=None, headers={"X-Key": "v1"})) == {"headers": {"X-Key": "v1"}}
    for auth_type, token, headers in (
        ("none", None, None),
        ("bearer", "has space", None),
        ("bearer", None, {"X-Key": "v"}),
        ("headers", None, {"Host": "secret-value-9"}),
    ):
        with pytest.raises(ValidationFailedError) as e:
            credential_payload(auth_type, token=token, headers=headers)
        assert "secret-value-9" not in e.value.detail and "has space" not in e.value.detail


def policy(**changes) -> dict:
    base = dict(
        effect="read",
        requires_approval=True,
        is_idempotent=False,
        max_retries=0,
        retry_base_delay_seconds=None,
        timeout_seconds=None,
    )
    return base | changes


@pytest.mark.parametrize(
    "changes, annotations, problem",
    [
        ({"effect": "nonsense"}, {}, "effect must be one of"),
        ({"effect": "external", "requires_approval": False}, {}, "requiresApproval=true"),
        ({"effect": "write_artifact", "requires_approval": False}, {"destructiveHint": True}, "must require approval"),
        ({}, {"destructiveHint": True}, "cannot be 'read'"),
        ({"max_retries": 2, "retry_base_delay_seconds": 1}, {"idempotentHint": True}, "requires isIdempotent=true"),
        ({"max_retries": 2, "is_idempotent": True}, {}, "retryBaseDelaySeconds"),
        ({"max_retries": 9}, {}, "0-5"),
        ({"timeout_seconds": 31}, {}, "timeoutSeconds"),
    ],
)
def test_review_policy_problems(changes, annotations, problem):
    with pytest.raises(ValidationFailedError) as e:
        check_review_policy(policy(**changes), annotations, max_timeout_seconds=30)
    assert problem in e.value.detail


def test_a_server_annotation_never_relaxes_a_policy():
    check_review_policy(policy(effect="read", requires_approval=False), {"readOnlyHint": True}, max_timeout_seconds=30)
    check_review_policy(policy(effect="destructive"), {"destructiveHint": True}, max_timeout_seconds=30)
    # read-only and destructive at once: the read-only claim wins only in that it is not treated as destructive
    check_review_policy(policy(), {"destructiveHint": True, "readOnlyHint": True}, max_timeout_seconds=30)


@pytest.mark.parametrize(
    "value", ["\x00", "\\\x00", "\ud800", float("nan"), float("inf")], ids=["nul", "escaped-nul", "surrogate", "nan", "inf"]
)
def test_a_definition_that_cannot_be_stored_is_refused(value):
    raw = {"name": "t", "inputSchema": {"type": "object", "properties": {"x": {"default": value}}}}
    with pytest.raises(ValidationFailedError):
        definition_from_wire(raw, max_description_chars=100)


def test_the_literal_text_backslash_u0000_is_storable():
    raw = {"name": "t", "inputSchema": {"type": "object", "properties": {"x": {"default": "\\u0000"}}}}
    assert definition_from_wire(raw, max_description_chars=100).input_schema["properties"]["x"]["default"] == "\\u0000"
