"""Run rules (pure): states, input validation, run budget, idempotency fingerprint."""

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any

from nexus.core.errors import ValidationFailedError
from nexus.domain.config_resolution import Ceilings, ConfigResolutionError, Issue

ACTIVE_STATUSES = ("pending", "queued", "running", "awaiting_approval", "awaiting_input", "cancelling")
TERMINAL_STATUSES = ("cancelled", "completed", "failed", "interrupted")
RESUMABLE_STATUSES = ("failed", "interrupted")
# Stable failure codes of workflow control flow, with what the screens tell people (the journal's run.failed event carries
# the message, so no screen keeps its own list of codes).
LOOP_LIMIT_EXCEEDED = "loop_limit_exceeded"
ORCHESTRATION_LIMIT_EXCEEDED = "orchestration_limit_exceeded"
ORCHESTRATION_INVALID_OUTPUT = "orchestration_invalid_output"
ORCHESTRATION_UNAVAILABLE = "orchestration_unavailable"
FAILURE_MESSAGES = {
    LOOP_LIMIT_EXCEEDED: "A loop reached its maximum number of iterations before its exit condition was met.",
    ORCHESTRATION_LIMIT_EXCEEDED: "The agents reached the workflow's round or handoff limit before finishing the task.",
    ORCHESTRATION_INVALID_OUTPUT: "The coordinating agent's model did not return a usable decision (the structured answer "
    "the orchestration needs, naming one of its participants). Choose a model that reliably supports structured output, "
    "or try again.",
    ORCHESTRATION_UNAVAILABLE: "This workflow type is not available in the installed agent framework.",
}
MAX_INPUT_BYTES = 256 * 1024
MAX_INSTRUCTION_CHARS = 20_000
_TYPES = {"string": str, "boolean": bool, "object": dict, "array": list}
BUDGET_DIMS = (
    ("maxTokens", "max_tokens", "max_run_tokens"),
    ("maxCost", "max_cost", "max_run_cost"),
    ("maxTurns", "max_turns", "max_turns"),
    ("maxToolCalls", "max_tool_calls", "max_tool_calls"),
)


def request_fingerprint(workflow_id: str, instruction: str, inputs: dict[str, Any], budget: dict[str, Any] | None) -> str:
    canon = json.dumps({"w": workflow_id, "i": instruction, "in": inputs, "b": budget or {}}, sort_keys=True, default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


def validate_inputs(definitions: dict[str, Any], inputs: dict[str, Any], instruction: str) -> None:
    problems: list[str] = []
    if not instruction.strip() or len(instruction) > MAX_INSTRUCTION_CHARS:
        problems.append(f"instruction is required and limited to {MAX_INSTRUCTION_CHARS} characters")
    if len(json.dumps(inputs, default=str)) > MAX_INPUT_BYTES:
        problems.append("inputs are too large")
    for name in inputs:
        if name not in definitions:
            problems.append(f"inputs.{name} is not a declared workflow input")
    for name, d in definitions.items():
        if name not in inputs:
            if d.get("required"):
                problems.append(f"inputs.{name} is required")
            continue
        v, t = inputs[name], d["type"]
        ok = (
            (isinstance(v, (int, float)) and not isinstance(v, bool))
            if t == "number"
            else (isinstance(v, int) and not isinstance(v, bool))
            if t == "integer"
            else isinstance(v, _TYPES[t])
        )
        if not ok:
            problems.append(f"inputs.{name} must be of type {t}")
    if problems:
        raise ValidationFailedError("; ".join(problems))


def _num(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def run_budget(workflow_budget: dict[str, Any] | None, requested: dict[str, Any] | None, ceilings: Ceilings) -> dict[str, Any]:
    """Per dimension: system ceiling (must be configured) >= workflow budget >= request. Unset dimensions fall back to the
    configured ceiling (never an invented number). Violations are errors, never clamped."""
    out: dict[str, Any] = {}
    issues: list[Issue] = []
    known = {camel for camel, _, _ in BUDGET_DIMS}
    for k in requested or {}:
        if k not in known:
            issues.append(Issue(f"budget.{k}", "config.unknown_budget_field", "unsupported budget field"))
    for camel, snake, ceil_name in BUDGET_DIMS:
        ceil = getattr(ceilings, ceil_name)
        if ceil is None:
            issues.append(Issue(f"budget.{camel}", "config.ceiling_missing", "system ceiling is not configured (fail closed)"))
            continue
        value, limit = Decimal(str(ceil)), Decimal(str(ceil))
        for label, src in (("workflow", workflow_budget), ("request", requested)):
            if src and camel in src:
                n = _num(src[camel])
                if n is None or isinstance(src[camel], bool) or n <= 0:
                    issues.append(Issue(f"budget.{camel}", "config.non_positive", f"{label} value must be a positive number"))
                elif n > limit:
                    issues.append(Issue(f"budget.{camel}", "config.exceeds_resolved_limit", f"{label} value {n} > limit {limit}"))
                else:
                    value = limit = n
        out[snake] = int(value) if snake != "max_cost" else Decimal(format(value.normalize(), "f"))  # 10.00000000 -> 10
    if issues:
        raise ConfigResolutionError(issues)
    return out
