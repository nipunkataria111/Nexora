"""Effective context-management settings (pure): global defaults from the environment, narrowed per project, agent and step.

`CONTEXT_OVERRIDES` is one JSON object:
    {"projects": {"<project id>": {...}}, "agents": {"<agent id>": {...}}, "steps": {"<workflow id>/<step key>": {...}}}
Precedence: global < project < agent < step. When a step has several agents (parallel), the most careful agent value wins for
switches (off beats on). The result is resolved ONCE, when a run is submitted, and stored in the run's immutable snapshot, so
a paused or retried run keeps the same behaviour whatever the environment says later.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

# string settings ordered from the most to the least careful: parallel agents of one step get the most careful of theirs
_CHOICES = {
    "delivery_mode": ("full", "shadow", "balanced", "selective"),
    "relevance_guard": ("semantic", "recoverable", "lexical"),
    "handoff_generation": ("auto", "deterministic", "model"),
    "compaction_strategy": ("adaptive", "lossless", "full"),
    "retrieval_strategy": ("hybrid", "keyword", "exact"),
}


@dataclass(frozen=True)
class ContextSettings:
    """Field name = setting name without the `context_` prefix."""

    delivery_mode: str = "balanced"  # "shadow": work out and record the handoff, deliver the originals; "selective" is opt-in
    task_inference: bool = True  # infer each receiving agent's task from its instructions and the request; off: request only
    task_override: str = ""  # optional advanced override of the inferred task (a step or agent entry of CONTEXT_OVERRIDES)
    task_aware_compaction: bool = True
    relevance_guard: str = "recoverable"  # what must vouch for an omission besides shared words
    handoff_enabled: bool = True
    handoff_generation: str = "auto"
    handoff_preserve_values: bool = True
    handoff_validation: bool = True
    completeness_validation: bool = True
    compaction_enabled: bool = True
    compaction_strategy: str = "adaptive"
    compaction_min_tokens: int = 1000
    compaction_select_min_tokens: int = 0
    compaction_min_saving_ratio: float = 0.2
    compaction_max_retention_ratio: float = 0.70  # more of the original than this retained: send the whole original
    compaction_min_saving_tokens: int = 300
    retrieval_enabled: bool = True
    backend_retrieval_enabled: bool = True
    retrieval_strategy: str = "hybrid"
    retrieval_budget_tokens: int = 6000
    retrieval_max_calls: int = 6
    retrieval_max_tokens_per_call: int = 2000
    retrieval_max_pages: int = 4
    retrieval_expected_ratio: float = 0.15
    full_output_fallback: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_settings(cls, s: Any) -> "ContextSettings":
        return cls(**{f.name: getattr(s, f"context_{f.name}") for f in fields(cls) if hasattr(s, f"context_{f.name}")})


def _checked(values: Any, where: str) -> dict[str, Any]:
    if not isinstance(values, Mapping):
        raise ValueError(f"CONTEXT_OVERRIDES {where} must be an object")
    known = ContextSettings().as_dict()
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"CONTEXT_OVERRIDES {where}: unknown setting '{key}'")
        default = known[key]
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        ok = (
            isinstance(value, str) and key not in _CHOICES
            if isinstance(default, str) and key not in _CHOICES
            else isinstance(value, bool)
            if isinstance(default, bool)
            else value in _CHOICES[key]
            if key in _CHOICES
            else number and value >= 0 and (isinstance(default, float) or isinstance(value, int))
        )
        if not ok:
            raise ValueError(f"CONTEXT_OVERRIDES {where}: invalid value for '{key}'")
        out[key] = value
    return out


def parse_overrides(raw: str) -> dict[str, dict[str, dict[str, Any]]]:
    if not raw.strip():
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) - {"projects", "agents", "steps"}:
        raise ValueError("CONTEXT_OVERRIDES must be an object with only 'projects', 'agents' and 'steps'")
    return {
        level: {str(k).lower() if level != "steps" else str(k): _checked(v, f"{level}.{k}") for k, v in entries.items()}
        for level, entries in data.items()
    }


def snapshot(
    base: ContextSettings, overrides: Mapping[str, Any], *, project_id: str, workflow_id: str, definition: Mapping[str, Any]
) -> dict[str, Any]:
    """What a run stores: the project-level result, plus only the differences of its agents and steps."""
    default = replace(base, **overrides.get("projects", {}).get(project_id.lower(), {}))
    agents: dict[str, Any] = {}
    steps: dict[str, Any] = {}
    for s in definition.get("steps") or []:
        for agent_id in [*(s.get("parallelAgentIds") or []), *([s["agentId"]] if s.get("agentId") else [])]:
            if found := overrides.get("agents", {}).get(str(agent_id).lower()):
                agents[str(agent_id)] = found
        if found := overrides.get("steps", {}).get(f"{workflow_id}/{s['key']}"):
            steps[s["key"]] = found
    return {"default": default.as_dict(), "agents": agents, "steps": steps}


class ContextConfig:
    """The settings of one run."""

    def __init__(self, stored: Mapping[str, Any] | None = None, fallback: ContextSettings | None = None) -> None:
        """`stored`: `snapshot()` of this run; `fallback`: for runs submitted before snapshots held these settings."""
        stored = stored or {}
        known = {f.name for f in fields(ContextSettings)}
        base = fallback or ContextSettings()
        self.default = replace(base, **{k: v for k, v in (stored.get("default") or {}).items() if k in known})
        self._agents: Mapping[str, Any] = stored.get("agents") or {}
        self._steps: Mapping[str, Any] = stored.get("steps") or {}

    def for_step(self, step_key: str, agent_ids: Iterable[str] = ()) -> ContextSettings:
        merged: dict[str, Any] = {}
        for agent_id in agent_ids:
            for key, value in (self._agents.get(agent_id) or {}).items():
                if key not in merged:
                    merged[key] = value
                elif isinstance(value, bool):
                    merged[key] = merged[key] and value
                elif isinstance(value, (int, float)):
                    merged[key] = min(merged[key], value)
                elif key in ("delivery_mode", "relevance_guard"):
                    merged[key] = min(merged[key], value, key=_CHOICES[key].index)
        merged.update(self._steps.get(step_key) or {})
        return replace(self.default, **merged)

    def any(self, name: str) -> bool:
        """Whether a switch is on anywhere in the run (decides which services are built at all)."""
        values = [getattr(self.default, name), *(o.get(name) for o in [*self._agents.values(), *self._steps.values()])]
        return any(bool(v) for v in values)

    def as_dict(self) -> dict[str, Any]:
        return {"default": self.default.as_dict(), "agents": dict(self._agents), "steps": dict(self._steps)}
