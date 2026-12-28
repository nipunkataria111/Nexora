from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from nexus.domain.agents import runtime_warnings
from nexus.domain.config_resolution import Ceilings, ConfigResolutionError, Layer, ModelInfo, narrow_run_budget, resolve

CEIL = Ceilings(
    max_output_tokens=4000,
    max_run_tokens=100_000,
    max_run_cost=D("50"),
    max_turns=40,
    max_tool_calls=100,
    max_concurrent_runs=10,
    max_temperature=D("1.5"),
)
MODEL = ModelInfo(context_tokens=128_000)
PROJECT = Layer(
    llm_configuration_id="cfg",
    model_id="m",
    temperature=D("0.7"),
    max_output_tokens=2000,
    max_run_tokens=50_000,
    max_run_cost=D("20"),
    max_turns=20,
    max_tool_calls=50,
)


def codes(exc) -> set[tuple[str, str]]:
    return {(i.field, i.code) for i in exc.value.issues}


def test_agent_inherits_project_and_overrides_narrower():
    r = resolve(CEIL, PROJECT, Layer(temperature=D("0.2"), max_turns=5), MODEL)
    assert (r.temperature, r.max_turns, r.max_tool_calls, r.max_run_tokens) == (D("0.2"), 5, 50, 50_000)


def test_agent_cannot_exceed_project_or_system():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(max_turns=21, max_run_cost=D("21")), MODEL)
    assert {("max_turns", "config.exceeds_project"), ("max_run_cost", "config.exceeds_project")} <= codes(e)


def test_project_cannot_exceed_system_ceiling():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, Layer(**{**PROJECT.__dict__, "max_run_tokens": 100_001}), Layer(), MODEL)
    assert ("max_run_tokens", "config.exceeds_system_ceiling") in codes(e)


def test_unset_system_ceilings_fail_closed():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(Ceilings(), PROJECT, Layer(), MODEL)
    assert {f for f, c in codes(e) if c == "config.ceiling_missing"} >= {"max_run_tokens", "max_run_cost", "temperature"}


def test_absent_value_is_an_error_not_a_default():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, Layer(llm_configuration_id="c", model_id="m"), Layer(), MODEL)
    assert {("temperature", "config.missing"), ("max_turns", "config.missing"), ("max_run_cost", "config.missing")} <= codes(e)


def test_missing_model_selection_is_reported():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, Layer(**{**PROJECT.__dict__, "model_id": None}), Layer(), MODEL)
    assert ("model", "config.missing") in codes(e)


def test_temperature_is_bounded_by_the_system_ceiling():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(temperature=D("1.8")), MODEL)
    assert ("temperature", "config.exceeds_system_ceiling") in codes(e)


def test_an_unknown_context_capacity_without_a_budget_fails_closed():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(), ModelInfo())
    assert ("context_tokens", "config.model_capability_unknown") in codes(e)


def test_output_tokens_must_fit_the_context_window():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(), ModelInfo(context_tokens=2000))
    assert ("max_output_tokens", "config.exceeds_context_window") in codes(e)


def test_budget_must_cover_one_full_response():
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(max_run_tokens=100), MODEL)
    assert ("max_run_tokens", "config.below_single_call") in codes(e)


def test_snapshot_is_json_safe_stable_and_hashable():
    a, b = resolve(CEIL, PROJECT, Layer(), MODEL), resolve(CEIL, PROJECT, Layer(), MODEL)
    assert a.sha256() == b.sha256() and isinstance(a.to_snapshot()["max_run_cost"], str)
    assert a.sha256() != resolve(CEIL, PROJECT, Layer(max_turns=3), MODEL).sha256()


def test_run_override_can_only_lower():
    r = resolve(CEIL, PROJECT, Layer(), MODEL)
    assert narrow_run_budget(r, {"max_turns": 3})["max_turns"] == 3
    assert narrow_run_budget(r, None)["max_tokens"] == 50_000
    for bad in ({"max_turns": 21}, {"max_tokens": 0}, {"unknown": 1}):
        with pytest.raises(ConfigResolutionError):
            narrow_run_budget(r, bad)


@given(st.integers(1, 4000), st.integers(1, 4000), st.integers(1, 100_000), st.integers(1, 100_000))
def test_property_resolved_never_exceeds_ceiling(p_out, a_out, p_run, a_run):
    project = Layer(**{**PROJECT.__dict__, "max_output_tokens": p_out, "max_run_tokens": p_run})
    try:
        r = resolve(CEIL, project, Layer(max_output_tokens=a_out, max_run_tokens=a_run), MODEL)
    except ConfigResolutionError:
        return
    assert r.max_output_tokens <= CEIL.max_output_tokens and r.max_run_tokens <= CEIL.max_run_tokens
    assert r.max_output_tokens <= p_out and r.max_run_tokens <= p_run


def test_an_explicit_budget_runs_a_model_whose_capacity_is_unknown():
    unknown = ModelInfo()
    r = resolve(CEIL, PROJECT, Layer(context_tokens=16_000), unknown)
    assert (r.context_tokens, r.model_context_tokens) == (16_000, None)
    with pytest.raises(ConfigResolutionError) as e:  # without a budget there is still nothing to bound the run by
        resolve(CEIL, PROJECT, Layer(), unknown)
    assert ("context_tokens", "config.model_capability_unknown") in codes(e)


def test_a_known_capacity_still_bounds_the_budget_and_is_its_default():
    assert resolve(CEIL, PROJECT, Layer(), MODEL).context_tokens == 128_000
    assert resolve(CEIL, PROJECT, Layer(context_tokens=9000), MODEL).context_tokens == 9000
    with pytest.raises(ConfigResolutionError) as e:
        resolve(CEIL, PROJECT, Layer(context_tokens=128_001), MODEL)
    assert ("context_tokens", "config.exceeds_model") in codes(e)


def test_budget_above_a_shrunk_capacity_is_warned_about():
    warnings = runtime_warnings({"context_tokens": 200_000}, MODEL)
    assert any("exceeds the model's context capacity (128000)" in w for w in warnings)
    unknown = ModelInfo()
    assert any("unverified" in w for w in runtime_warnings({"context_tokens": 4000}, unknown))
