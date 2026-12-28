"""Pure token-usage rules: extraction from MAF UsageDetails, cost, Langfuse mapping, aggregation (no double counting)."""

from decimal import Decimal

import pytest

from nexus.domain.usage import (
    CallUsage,
    Pricing,
    UsageTotals,
    cost_of,
    langfuse_cost,
    langfuse_usage,
    totals_of,
    usage_from_details,
)

P = Pricing(Decimal("1"), Decimal("2"))  # per million


# -- extraction ---------------------------------------------------------------------------------------------------------------
def test_input_and_output_tokens_come_from_the_provider_keys():
    u = usage_from_details({"input_token_count": 1200, "output_token_count": 340, "total_token_count": 1540})
    assert (u.input_tokens, u.output_tokens, u.total_tokens, u.reported) == (1200, 340, 1540, True)


def test_total_is_input_plus_output_never_a_provider_total_that_disagrees():
    u = usage_from_details({"input_token_count": 10, "output_token_count": 5, "total_token_count": 999})
    assert u.total_tokens == 15


def test_cached_and_reasoning_are_subsets_and_kept_separately():
    u = usage_from_details(
        {
            "input_token_count": 1000,
            "output_token_count": 300,
            "cache_read_input_token_count": 800,
            "cache_creation_input_token_count": 100,
            "reasoning_output_token_count": 120,
            "openai.cached_input_tokens": 800,  # provider-specific duplicates are ignored
        }
    )
    assert (u.cached_input_tokens, u.cache_write_tokens, u.reasoning_tokens) == (800, 100, 120)
    assert u.total_tokens == 1300  # subsets never added


@pytest.mark.parametrize(
    "details",
    [None, {}, {"input_token_count": 10}, {"output_token_count": 5}, {"input_token_count": None, "output_token_count": 5}],
)
def test_missing_usage_is_unavailable_not_estimated(details):
    u = usage_from_details(details)
    assert not u.reported and u.total_tokens is None


@pytest.mark.parametrize("bad", [-1, True, "10", 1.5])
def test_malformed_counts_are_rejected(bad):
    u = usage_from_details({"input_token_count": bad, "output_token_count": 5})
    assert u.input_tokens is None and not u.reported


def test_inconsistent_subsets_are_dropped():
    u = usage_from_details(
        {"input_token_count": 10, "output_token_count": 5, "cache_read_input_token_count": 11, "reasoning_output_token_count": 6}
    )
    assert u.cached_input_tokens is None and u.reasoning_tokens is None and u.total_tokens == 15


# -- cost ---------------------------------------------------------------------------------------------------------------------
def test_cost_uses_model_specific_per_million_prices():
    c = cost_of(CallUsage(1_000_000, 500_000), Pricing(Decimal("0.25"), Decimal("2")))
    assert (c.input, c.output, c.total, c.cached_input_priced) == (Decimal("0.25"), Decimal("1"), Decimal("1.25"), False)


def test_cached_input_is_priced_at_the_configured_cached_rate():
    c = cost_of(CallUsage(1_000_000, 0, cached_input_tokens=400_000), Pricing(Decimal("1"), Decimal("2"), Decimal("0.1")))
    assert c.input == Decimal("0.64") and c.cached_input_priced  # 600k * 1 + 400k * 0.1


def test_without_a_cached_rate_cached_tokens_are_billed_at_the_input_rate():
    c = cost_of(CallUsage(1_000_000, 0, cached_input_tokens=400_000), P)
    assert c.input == Decimal("1") and not c.cached_input_priced


def test_no_usage_or_no_pricing_means_cost_unavailable_not_zero():
    assert cost_of(CallUsage(), P) is None
    assert cost_of(CallUsage(10, 5), Pricing(None, Decimal("2"))) is None
    assert langfuse_cost(None) is None


def test_zero_prices_are_a_real_zero_cost():
    assert cost_of(CallUsage(10, 5), Pricing(Decimal(0), Decimal(0))).total == 0


# -- Langfuse mapping -----------------------------------------------------------------------------------------------------------
def test_langfuse_usage_keys_partition_the_total():
    d = langfuse_usage(CallUsage(1000, 300, cached_input_tokens=800, reasoning_tokens=120))
    assert d == {"input": 200, "input_cached_tokens": 800, "output": 300, "total": 1300}
    assert d["input"] + d["input_cached_tokens"] + d["output"] == d["total"]  # a Langfuse-side sum cannot double count
    assert langfuse_usage(CallUsage()) is None


# -- aggregation --------------------------------------------------------------------------------------------------------------
def test_agent_total_is_the_sum_of_its_calls_without_double_counting():
    calls = [CallUsage(1000, 300), CallUsage(2000, 500), CallUsage(500, 200)]
    t = totals_of((u, cost_of(u, P), "succeeded") for u in calls)
    assert (t.input_tokens, t.output_tokens, t.total_tokens, t.llm_calls) == (3500, 1000, 4500, 3)
    assert t.total_cost == Decimal(3500 * 1 + 1000 * 2) / 1_000_000 and t.cost_status == "complete"


def test_calls_without_usage_are_counted_and_make_totals_a_lower_bound():
    t = totals_of([(CallUsage(10, 5), cost_of(CallUsage(10, 5), P), "succeeded"), (CallUsage(), None, "succeeded")])
    assert t.total_tokens == 15 and t.calls_without_usage == 1 and not t.usage_complete and t.cost_status == "partial"


def test_failed_calls_are_counted_but_add_no_tokens():
    t = totals_of([(CallUsage(10, 5), None, "succeeded"), (CallUsage(), None, "failed")])
    assert (t.llm_calls, t.failed_calls, t.total_tokens) == (2, 1, 15)


def test_cost_status_unavailable_when_no_call_has_a_cost():
    t = UsageTotals()
    t.add(CallUsage(10, 5), None)
    assert t.cost_status == "unavailable" and t.cost_dict()["total"] is None
