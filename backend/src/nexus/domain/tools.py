"""Tool definition rules (pure). Only kinds with an implemented, tested executor can be created."""

import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from nexus.core.errors import ValidationFailedError
from nexus.domain.hitl import ASK_HUMAN_NAME

SUPPORTED_KINDS = frozenset({"rest"})  # the Tools API creates these. `ask_human` is built in, not a tool definition
# Executed by the runtime. `mcp` rows are created only by reviewing a connection's tools, never through the Tools API.
RUNTIME_KINDS = SUPPORTED_KINDS | {"mcp"}
SUPPORTED_SHAPING = frozenset({"default", "text_head_tail"})  # artifact_file needs artifact storage
EFFECTS = frozenset({"read", "compute", "write_artifact", "write_workspace", "external", "destructive"})
APPROVAL_REQUIRED_EFFECTS = frozenset({"external", "destructive"})
MAX_TOOL_RETRIES = 5
MAX_RETRY_DELAY_SECONDS = 60
MAX_SCHEMA_BYTES = 64 * 1024
MAX_SCHEMA_DEPTH = 24
SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
# A REST tool that declares this parameter gets the run's project in it on every call, so neither the stored schema (e.g. an
# id copied from another project) nor the model chooses the project. MCP tools are left alone: theirs names the server's own.
PROJECT_ARGUMENT = "project_id"


def is_project_scoped(kind: str, schema: dict[str, Any]) -> bool:
    return kind == "rest" and PROJECT_ARGUMENT in schema.get("properties", {})


def model_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """What the model is shown for a project-scoped tool: no `project_id` to fill in."""
    shown = dict(schema)
    shown["properties"] = {k: v for k, v in schema.get("properties", {}).items() if k != PROJECT_ARGUMENT}
    if "required" in schema:
        shown["required"] = [k for k in schema["required"] if k != PROJECT_ARGUMENT]
    return shown


def execution_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """What the final arguments are validated against: any `const` or `enum` stored for `project_id` is dropped."""
    return {**schema, "properties": {**schema.get("properties", {}), PROJECT_ARGUMENT: {"type": "string"}}}


def check_schema_nesting(node: Any, depth: int = 0) -> None:
    """Bounded depth, local references only, no `$id`. Shared with the MCP rules, whose schemas come from a server."""
    if depth > MAX_SCHEMA_DEPTH:
        raise ValidationFailedError("parametersSchema is nested too deeply")
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("$ref", "$dynamicRef", "$recursiveRef") and not (isinstance(v, str) and v.startswith("#")):
                raise ValidationFailedError("parametersSchema may only use local '#/...' references")
            if k == "$id":
                raise ValidationFailedError("parametersSchema must not declare $id")
            check_schema_nesting(v, depth + 1)
    elif isinstance(node, list):
        for v in node:
            check_schema_nesting(v, depth + 1)


def validate_parameters_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValidationFailedError("parametersSchema must be a JSON Schema object with type 'object'")
    if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        raise ValidationFailedError("parametersSchema is too large")
    if schema.get("$schema", SCHEMA_DIALECT) != SCHEMA_DIALECT:
        raise ValidationFailedError("parametersSchema must use JSON Schema draft 2020-12")
    check_schema_nesting(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValidationFailedError("parametersSchema is not a valid JSON Schema") from None
    return schema


def effect_problems(f: Mapping[str, Any]) -> list[str]:
    """Shared by REST tools and reviewed MCP tools."""
    if f["effect"] in APPROVAL_REQUIRED_EFFECTS and not f["requires_approval"]:
        return ["tools with effect 'external' or 'destructive' must set requiresApproval=true"]
    return []


def retry_problems(f: Mapping[str, Any]) -> list[str]:
    """Shared by REST tools and reviewed MCP tools."""
    r = f.get("max_retries")
    if r is None or not 0 <= r <= MAX_TOOL_RETRIES:
        return [f"maxRetries is required and must be 0-{MAX_TOOL_RETRIES}"]
    if r == 0:
        return []
    problems: list[str] = []
    if not f["is_idempotent"]:
        problems.append("maxRetries > 0 requires isIdempotent=true (retrying a non-idempotent call can repeat side effects)")
    d = f.get("retry_base_delay_seconds")
    if d is None or not Decimal(0) < Decimal(str(d)) <= MAX_RETRY_DELAY_SECONDS:
        problems.append(f"retryBaseDelaySeconds (0-{MAX_RETRY_DELAY_SECONDS}] is required when maxRetries > 0")
    return problems


def validate_tool(f: dict[str, Any], *, max_timeout_seconds: float) -> None:
    """f: merged tool fields (snake_case). Collects every problem."""
    problems: list[str] = []
    if f["kind"] not in SUPPORTED_KINDS:
        problems.append(f"kind '{f['kind']}' has no executor yet (supported: {sorted(SUPPORTED_KINDS)})")
    if f["effect"] not in EFFECTS:
        problems.append(f"effect must be one of {sorted(EFFECTS)}")
    if f["result_shaping"] not in SUPPORTED_SHAPING:
        problems.append(f"resultShaping must be one of {sorted(SUPPORTED_SHAPING)}")
    problems += effect_problems(f)
    name = f["name"].strip()
    if not 1 <= len(name) <= 120 or any(ord(c) < 32 for c in name):
        problems.append("name must be 1-120 printable characters")
    if name.lower() == ASK_HUMAN_NAME:
        problems.append(f"the name '{ASK_HUMAN_NAME}' is reserved: every agent already has this function built in")
    if len(f.get("description") or "") > 2000:
        problems.append("description is limited to 2000 characters")
    t = f.get("timeout_seconds")
    if t is None or not 0 < t <= max_timeout_seconds:
        problems.append(f"timeoutSeconds is required and must be between 1 and {max_timeout_seconds:g}")
    problems += retry_problems(f)
    if f["kind"] == "rest" and not f.get("target"):
        problems.append("target URL is required for rest tools")
    if problems:
        raise ValidationFailedError("; ".join(problems))
