"""The model's context capacity vs agent runtime configuration: capacity is the upper bound, each agent chooses its own values."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from nexus.core.config import Settings
from nexus.core.errors import ValidationFailedError
from nexus.domain.agent_defaults import default_limits
from nexus.domain.agents import effective_runtime, validate_agent
from nexus.domain.config_resolution import Ceilings, ConfigResolutionError, Layer, ResolvedConfig, resolve
from tests.unit.test_config_resolution import CEIL, MODEL, PROJECT, codes

OLLAMA = replace(MODEL, provider="ollama")


def _settings() -> Settings:
    """The defaults, whatever the environment or .env of this machine says about the database."""
    db = {"database_host": "h", "database_port": 5432, "database_name": "d", "database_user": "u", "database_password": "p"}
    return Settings(_env_file=None, **db)


def agent(**kw) -> dict:
    return {"name": "a", "status": "active", "llm_configuration_id": "cfg", "model_id": "m", **kw}


# -- resolution -----------------------------------------------------------------------------------------------------------
def test_two_agents_share_a_model_with_different_context_budgets_and_output_limits():
    a = resolve(CEIL, PROJECT, Layer(context_tokens=32_000, max_output_tokens=1500), OLLAMA)
    b = resolve(CEIL, PROJECT, Layer(context_tokens=16_000, max_output_tokens=1000), OLLAMA)
    assert (a.context_tokens, a.max_output_tokens) == (32_000, 1500)
    assert (b.context_tokens, b.max_output_tokens) == (16_000, 1000)
    assert a.model_context_tokens == b.model_context_tokens == 128_000 and a.provider == "ollama"


def test_an_agent_without_a_budget_keeps_the_pre_0008_meaning_the_model_capacity():
    r = resolve(CEIL, PROJECT, Layer(), MODEL)  # existing (cloud) agent: nothing arbitrary is assigned
    assert r.context_tokens == 128_000 and r.model_context_tokens == 128_000


def test_context_budget_cannot_exceed_the_model_capacity():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(context_tokens=200_000), MODEL)
    assert ("context_tokens", "config.exceeds_model") in codes(e)


def test_output_limit_must_fit_inside_the_agent_budget_not_just_the_model_window():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(context_tokens=1500, max_output_tokens=1500), MODEL)
    assert ("max_output_tokens", "config.exceeds_context_window") in codes(e)


def test_ollama_agents_must_choose_their_runtime_context_window():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(), OLLAMA)
    assert ("context_tokens", "config.missing") in codes(e)


def test_old_snapshots_still_load_and_new_ones_round_trip():
    old = resolve(CEIL, PROJECT, Layer(), MODEL).to_snapshot()
    for k in ("provider", "model_context_tokens"):
        old.pop(k)  # a run snapshot written before 0008
    r = ResolvedConfig.from_snapshot(old)
    assert r.provider is None and r.model_context_tokens is None and r.context_tokens == 128_000
    new = resolve(CEIL, PROJECT, Layer(context_tokens=8000), OLLAMA)
    assert ResolvedConfig.from_snapshot(new.to_snapshot()) == new


# -- agent save-time validation -------------------------------------------------------------------------------------------
def test_save_time_validation_against_the_selected_model():
    ok = dict(ceilings=CEIL, project=PROJECT, model=OLLAMA)
    validate_agent(agent(context_tokens=8000, max_output_tokens=1000, temperature=D("0.3")), **ok)
    for bad, words in [
        (agent(context_tokens=200_000), "context_tokens exceeds"),
        (agent(context_tokens=1000, max_output_tokens=1000), "below the agent's context budget"),
        (agent(context_tokens=8000, temperature=D("3")), "temperature exceeds"),
        (agent(), "contextTokens is required for Ollama"),
        (agent(context_tokens=8000, generation_options={"num_ctx": 4096}), "num_ctx"),
        (agent(context_tokens=0), "context_tokens must be positive"),
    ]:
        with pytest.raises(ValidationFailedError) as e:
            validate_agent(bad, **ok)
        assert words in str(e.value), (bad, str(e.value))


def test_effective_runtime_names_where_its_values_come_from():
    eff = effective_runtime(agent(max_output_tokens=500, generation_options={"top_p": 0.9}), MODEL)
    assert eff["context_tokens"] == 128_000 and eff["context_tokens_source"] == "model" and eff["top_p"] == 0.9
    own = effective_runtime(agent(context_tokens=4000), MODEL)
    assert own["context_tokens"] == 4000 and own["context_tokens_source"] == "agent"
    assert own["model_context_tokens"] == 128_000


DEFAULTS = _settings().agent_default_limits


# -- default limits of a new agent ----------------------------------------------------------------------------------------
def test_new_agents_get_the_configured_defaults():
    roomy = Ceilings(
        max_output_tokens=100_000,
        max_run_tokens=10_000_000,
        max_run_cost=D("100"),
        max_turns=100,
        max_tool_calls=100,
        max_concurrent_runs=5,
        max_temperature=D("2"),
    )
    assert default_limits(DEFAULTS, roomy, Layer(), 131_072) == {
        "max_output_tokens": 16_000,
        "max_tokens": 600_000,
        "max_cost": D("5"),
        "max_turns": 20,
        "max_tool_calls": 20,
        "temperature": D("0.2"),
    }


def test_defaults_never_exceed_what_the_system_project_or_budget_allow():
    limited = default_limits(DEFAULTS, CEIL, Layer(max_turns=3, temperature=D("0.1")), 4000)
    assert limited["max_output_tokens"] == 1000  # 16,000 and the 4,000 ceiling don't fit a 4,000 budget
    assert default_limits(DEFAULTS, CEIL, Layer(), 8000)["max_output_tokens"] == 4000  # the ceiling, which fits
    assert limited["max_tokens"] == 100_000 and limited["max_turns"] == 3 and limited["temperature"] == D("0.1")


def test_the_defaults_are_configuration_not_code(monkeypatch):
    monkeypatch.setenv("AGENT_DEFAULT_MAX_TURNS", "7")
    monkeypatch.setenv("AGENT_DEFAULT_MAX_OUTPUT_TOKENS", "1234")
    configured = _settings().agent_default_limits
    out = default_limits(configured, CEIL, Layer(), 128_000)
    assert (out["max_turns"], out["max_output_tokens"]) == (7, 1234)
