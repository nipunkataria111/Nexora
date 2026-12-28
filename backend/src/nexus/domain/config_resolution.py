"""Configuration resolution: system ceiling -> project -> agent -> immutable run snapshot.

Rules (decision register N-3/N-4):
* No arbitrary fallbacks: a value absent at agent AND project level is an error, never a default.
* System ceilings are upper bounds, not defaults. An unset ceiling fails closed (config.ceiling_missing).
* A lower layer may narrow but never exceed the layer above; violations are errors, never silently clamped.
* The model's discovered context capacity (agents.model_context_tokens) bounds the agent's context budget
  (agents.context_tokens), which defaults to it. When the capacity is UNKNOWN the agent's own budget is used unverified. A
  provider whose runtime window is set per request (Ollama `num_ctx`) requires an explicit budget, because that budget IS
  the runtime window.
* No model prices are kept, so the cost limit is carried with the run but nothing is charged against it.
All issues are collected so one request reports everything that is wrong.
"""

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from nexus.core.errors import DomainError
from nexus.domain.llm_providers import REGISTRY


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    detail: str


class ConfigResolutionError(DomainError):
    code = "config.invalid"
    status_hint = 422

    def __init__(self, issues: list[Issue]) -> None:
        super().__init__("; ".join(f"{i.field}: {i.code}" for i in issues))
        self.issues = issues


@dataclass(frozen=True)
class Ceilings:
    """system_limits row. None = not configured."""

    max_output_tokens: int | None = None
    max_run_tokens: int | None = None
    max_run_cost: Decimal | None = None
    max_turns: int | None = None
    max_tool_calls: int | None = None
    max_concurrent_runs: int | None = None
    max_temperature: Decimal | None = None
    max_orchestration_rounds: int | None = None
    max_loop_iterations: int | None = None


@dataclass(frozen=True)
class Layer:
    """project_settings or an agent's overrides. None = inherit / not set."""

    llm_configuration_id: str | None = None
    model_id: str | None = None
    temperature: Decimal | None = None
    max_output_tokens: int | None = None
    max_run_tokens: int | None = None
    max_run_cost: Decimal | None = None
    max_turns: int | None = None
    max_tool_calls: int | None = None
    max_concurrent_runs: int | None = None
    context_tokens: int | None = None  # agent level only: the agent's context budget


@dataclass(frozen=True)
class ModelInfo:
    """What is known about the selected model."""

    context_tokens: int | None = None  # discovered capacity; None = unknown
    provider: str | None = None


_LIMIT_FIELDS = ("max_output_tokens", "max_run_tokens", "max_run_cost", "max_turns", "max_tool_calls")


@dataclass(frozen=True)
class ResolvedConfig:
    llm_configuration_id: str
    model_id: str
    temperature: Decimal
    max_output_tokens: int
    max_run_tokens: int
    max_run_cost: Decimal
    max_turns: int
    max_tool_calls: int
    context_tokens: int  # the EFFECTIVE context budget of this agent (<= the model's capacity)
    extra: dict[str, Any] = field(default_factory=dict)
    provider: str | None = None  # None in snapshots taken before 0008 (all of them keyed cloud providers)
    model_context_tokens: int | None = None  # the model's capacity at resolution time (audit; None in old snapshots)

    def to_snapshot(self) -> dict[str, Any]:
        """JSON-safe, secret-free, stable representation stored on the run."""
        d = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in self.__dict__.items() if k != "extra"}
        return {**d, **self.extra}

    @classmethod
    def from_snapshot(cls, d: dict[str, Any]) -> "ResolvedConfig":
        """Rebuild from a run's stored snapshot (the worker never re-resolves live configuration). Older snapshots also hold
        model prices; they are ignored."""
        dec = lambda k: Decimal(str(d[k]))  # noqa: E731
        return cls(
            llm_configuration_id=d["llm_configuration_id"],
            model_id=d["model_id"],
            temperature=dec("temperature"),
            max_output_tokens=int(d["max_output_tokens"]),
            max_run_tokens=int(d["max_run_tokens"]),
            max_run_cost=dec("max_run_cost"),
            max_turns=int(d["max_turns"]),
            max_tool_calls=int(d["max_tool_calls"]),
            context_tokens=int(d["context_tokens"]),
            provider=d.get("provider"),
            model_context_tokens=int(d["model_context_tokens"]) if d.get("model_context_tokens") is not None else None,
        )

    def sha256(self) -> str:
        canonical = json.dumps(self.to_snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def _pick(agent: Layer, project: Layer, name: str):
    a, p = getattr(agent, name), getattr(project, name)
    return a if a is not None else p


def resolve(ceilings: Ceilings, project: Layer, agent: Layer, model: ModelInfo) -> ResolvedConfig:
    issues: list[Issue] = []

    def bad(f: str, code: str, detail: str) -> None:
        issues.append(Issue(f, code, detail))

    # 1) numeric limits: ceiling must exist; project <= ceiling; agent <= project (or ceiling); value must be present
    values: dict[str, Any] = {}
    for f in _LIMIT_FIELDS:
        ceil, pv, av = getattr(ceilings, f), getattr(project, f), getattr(agent, f)
        if ceil is None:
            bad(f, "config.ceiling_missing", "system ceiling is not configured (fail closed)")
        if pv is not None and ceil is not None and pv > ceil:
            bad(f, "config.exceeds_system_ceiling", f"project value {pv} > system ceiling {ceil}")
        if av is not None:
            if pv is not None and av > pv:
                bad(f, "config.exceeds_project", f"agent value {av} > project value {pv}")
            elif ceil is not None and av > ceil:
                bad(f, "config.exceeds_system_ceiling", f"agent value {av} > system ceiling {ceil}")
        eff = av if av is not None else pv
        if eff is None:
            bad(f, "config.missing", "not set on agent or project")
        elif eff <= 0:
            bad(f, "config.non_positive", "must be positive")
        values[f] = eff

    # 2) model selection
    llm = _pick(agent, project, "llm_configuration_id")
    mid = _pick(agent, project, "model_id")
    if llm is None or mid is None:
        bad("model", "config.missing", "llm configuration and model are not set on agent or project")

    # 3) temperature: present and within the system ceiling
    temp = _pick(agent, project, "temperature")
    if temp is None:
        bad("temperature", "config.missing", "not set on agent or project")
    else:
        if temp < 0:
            bad("temperature", "config.out_of_range", "must not be negative")
        if ceilings.max_temperature is None:
            bad("temperature", "config.ceiling_missing", "system temperature ceiling is not configured (fail closed)")
        elif temp > ceilings.max_temperature:
            bad("temperature", "config.exceeds_system_ceiling", f"{temp} > {ceilings.max_temperature}")
    # 4) token limits vs model capabilities and the agent's context budget
    mo = values["max_output_tokens"]
    budget = agent.context_tokens
    descriptor = REGISTRY.get(model.provider or "")
    if budget is not None and budget <= 0:
        bad("context_tokens", "config.non_positive", "must be positive")
    if budget is None and descriptor is not None and descriptor.requires_agent_context_budget:
        bad("context_tokens", "config.missing", f"{descriptor.display_name} agents must set their own context budget")
    if model.context_tokens is None:
        if budget is None:  # with an explicit (unverified) budget the run is bounded by it
            bad("context_tokens", "config.model_capability_unknown", "model context capacity could not be discovered")
    elif budget is not None and budget > model.context_tokens:
        bad("context_tokens", "config.exceeds_model", f"{budget} > model context capacity {model.context_tokens}")
    effective_ctx = budget if budget is not None else model.context_tokens
    if effective_ctx is not None and mo is not None and mo >= effective_ctx:
        bad("max_output_tokens", "config.exceeds_context_window", "output limit must be below the context budget")
    if mo is not None and values["max_run_tokens"] is not None and values["max_run_tokens"] < mo:
        bad("max_run_tokens", "config.below_single_call", "run token limit is below one full model response")

    if issues:
        raise ConfigResolutionError(issues)
    if not (llm and mid and temp is not None and effective_ctx is not None):
        # Unreachable guard: every missing value above already produced an issue.
        raise ConfigResolutionError([Issue("config", "config.invalid", "unresolved required value")])
    return ResolvedConfig(
        llm_configuration_id=llm,
        model_id=mid,
        temperature=temp,
        context_tokens=effective_ctx,
        provider=model.provider,
        model_context_tokens=model.context_tokens,
        **{k: values[k] for k in _LIMIT_FIELDS},
    )


def narrow_run_budget(resolved: ResolvedConfig, requested: dict[str, Any] | None) -> dict[str, Any]:
    """A run-specific budget (workflow budget or request) can only lower the resolved limits, never raise them."""
    base = {
        "max_tokens": resolved.max_run_tokens,
        "max_cost": resolved.max_run_cost,
        "max_turns": resolved.max_turns,
        "max_tool_calls": resolved.max_tool_calls,
    }
    issues = []
    for k, v in (requested or {}).items():
        if k not in base:
            issues.append(Issue(k, "config.unknown_budget_field", "unsupported budget field"))
        elif v is None or v <= 0:
            issues.append(Issue(k, "config.non_positive", "must be positive"))
        elif v > base[k]:
            issues.append(Issue(k, "config.exceeds_resolved_limit", f"{v} > {base[k]}"))
        else:
            base[k] = v
    if issues:
        raise ConfigResolutionError(issues)
    return base
