"""How a new agent's runtime limits are filled in (pure). The values themselves are configuration (`Settings.agent_default_*`),
the same for every provider and model.

The context window budget has no fixed value: it is the discovered capacity of the selected model. `top_p` stays unset (the
provider's default). Administrator limits (system ceilings, project settings) narrow a default; they never widen it."""

from typing import Any

from nexus.domain.config_resolution import Ceilings, Layer

# agent field -> (system ceiling field, project layer field)
_BOUNDS = {
    "max_output_tokens": ("max_output_tokens", "max_output_tokens"),
    "max_tokens": ("max_run_tokens", "max_run_tokens"),
    "max_cost": ("max_run_cost", "max_run_cost"),
    "max_turns": ("max_turns", "max_turns"),
    "max_tool_calls": ("max_tool_calls", "max_tool_calls"),
    "temperature": ("max_temperature", "temperature"),
}


def default_limits(
    defaults: dict[str, Any], ceilings: Ceilings, project: Layer, context_budget: int | None = None
) -> dict[str, Any]:
    """The defaults for one new agent. `context_budget`: the agent's budget, when known; the output limit must fit inside it,
    so a model with a small window gets a quarter of it instead of the configured default."""
    out: dict[str, Any] = {}
    for field, value in defaults.items():
        ceiling, in_project = _BOUNDS[field]
        out[field] = min(v for v in (value, getattr(ceilings, ceiling), getattr(project, in_project)) if v is not None)
    if context_budget is not None and out["max_output_tokens"] >= context_budget:
        out["max_output_tokens"] = max(1, context_budget // 4)
    return out
