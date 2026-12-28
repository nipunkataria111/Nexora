"""Agent definition rules (pure).

An agent stores its OWN runtime values (context budget, output limit, temperature, generation options) and the discovered
context capacity of its model, which bounds the budget."""

from typing import Any

from nexus.core.errors import ValidationFailedError
from nexus.domain.config_resolution import Ceilings, Layer, ModelInfo
from nexus.domain.llm_providers import OPTION_TYPES, REGISTRY, validate_generation_options

MAX_INSTRUCTIONS_CHARS = 50_000
STATUSES = frozenset({"active", "inactive"})
# Compatibility name: the generic option vocabulary (each provider accepts a subset, see llm_providers).
GENERATION_OPTION_TYPES: dict[str, tuple[type, ...]] = OPTION_TYPES


def _cap(name: str, value, *uppers) -> str | None:
    bounds = [u for u in uppers if u is not None]
    if value is not None and bounds and value > min(bounds):
        return f"{name} exceeds the limit set above it ({min(bounds)})"
    return None


def validate_agent(f: dict[str, Any], *, ceilings: Ceilings, project: Layer, model: ModelInfo | None) -> None:
    """f: merged agent fields. Collects every problem. Unset ceilings are NOT an error here (they fail closed at run time)."""
    problems: list[str] = []
    name = (f.get("name") or "").strip()
    if not 1 <= len(name) <= 120 or any(ord(c) < 32 for c in name):
        problems.append("name must be 1-120 printable characters")
    if len(f.get("instructions") or "") > MAX_INSTRUCTIONS_CHARS:
        problems.append(f"instructions are limited to {MAX_INSTRUCTIONS_CHARS} characters")
    if len(f.get("description") or "") > 2000:
        problems.append("description is limited to 2000 characters")
    if f.get("status") not in STATUSES:
        problems.append("status must be 'active' or 'inactive'")
    if (f.get("llm_configuration_id") is None) != (f.get("model_id") is None):
        problems.append("llmConfigurationId and modelId must be set together")
    for k in ("max_output_tokens", "max_tokens", "max_turns", "max_tool_calls", "context_tokens"):
        if f.get(k) is not None and f[k] <= 0:
            problems.append(f"{k} must be positive")
    if f.get("max_cost") is not None and f["max_cost"] <= 0:
        problems.append("max_cost must be positive")
    if f.get("temperature") is not None and f["temperature"] < 0:
        problems.append("temperature must not be negative")
    checks = [
        _cap("temperature", f.get("temperature"), ceilings.max_temperature, project.temperature),
        _cap("max_output_tokens", f.get("max_output_tokens"), ceilings.max_output_tokens, project.max_output_tokens),
        _cap("context_tokens", f.get("context_tokens"), model.context_tokens if model else None),
        _cap("max_tokens", f.get("max_tokens"), ceilings.max_run_tokens, project.max_run_tokens),
        _cap("max_cost", f.get("max_cost"), ceilings.max_run_cost, project.max_run_cost),
        _cap("max_turns", f.get("max_turns"), ceilings.max_turns, project.max_turns),
        _cap("max_tool_calls", f.get("max_tool_calls"), ceilings.max_tool_calls, project.max_tool_calls),
    ]
    problems += [c for c in checks if c]
    ctx, mo = f.get("context_tokens"), f.get("max_output_tokens")
    if ctx is not None and mo is not None and ctx > 0 and mo >= ctx:
        problems.append("max_output_tokens must be below the agent's context budget (contextTokens)")
    descriptor = REGISTRY.get(model.provider or "") if model else None
    if descriptor and descriptor.requires_agent_context_budget and model and ctx is None:
        problems.append(f"contextTokens is required for {descriptor.display_name} models (it sets the runtime context window)")
    opts = f.get("generation_options") or {}
    if not isinstance(opts, dict):
        problems.append("generationOptions must be an object")
    else:
        problems += validate_generation_options(descriptor, opts)
    if problems:
        raise ValidationFailedError("; ".join(problems))


def runtime_warnings(f: dict[str, Any], model: ModelInfo | None) -> list[str]:
    """Non-blocking findings for the editor about the context budget."""
    if model is None:
        return []
    budget = f.get("context_tokens")
    if model.context_tokens is None:
        return ["the model's context capacity could not be discovered; the context budget is unverified"]
    if budget is not None and budget > model.context_tokens:
        return [
            f"the context budget ({budget}) exceeds the model's context capacity ({model.context_tokens}); "
            "lower it, or runs of this agent are refused"
        ]
    return []


def effective_runtime(f: dict[str, Any], model: ModelInfo | None) -> dict[str, Any]:
    """What a run of this agent will use (before project/system ceilings narrow it), and where each value comes from."""
    ctx = f.get("context_tokens")
    opts = f.get("generation_options") or {}
    return {
        "context_tokens": ctx if ctx is not None else (model.context_tokens if model else None),
        "context_tokens_source": "agent" if ctx is not None else ("model" if model and model.context_tokens else None),
        "max_output_tokens": f.get("max_output_tokens"),
        "temperature": f.get("temperature"),
        "top_p": opts.get("top_p") if isinstance(opts, dict) else None,
        "model_context_tokens": model.context_tokens if model else None,
        "provider": model.provider if model else None,
    }
