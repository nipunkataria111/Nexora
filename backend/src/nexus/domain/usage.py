"""LLM token usage and cost: pure rules shared by the recorder (worker), the usage APIs and the tracer.

Conventions (verified against the installed MAF connectors: agent_framework_openai `_parse_usage_from_openai`,
agent_framework_anthropic `_parse_usage_from_anthropic`):
* `input_tokens` is the provider's full prompt count INCLUDING cached/cache-write tokens (OpenAI `prompt_tokens`; Anthropic
  `input_tokens + cache_creation + cache_read`, summed by the MAF connector). `cached_input_tokens` is a SUBSET of it.
* `output_tokens` INCLUDES reasoning tokens. `reasoning_tokens` is a SUBSET of it.
* total = input + output. Subsets are reported, never added, so nothing is counted twice.
* Counts come only from provider-reported usage. When the provider omits them they stay None ("unavailable"); nothing is
  estimated from characters or messages.
* Cost is an ESTIMATE from configured per-million prices (the run's immutable config snapshot) and is kept separate from usage.
  No usage => no cost (None, never 0).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

MILLION = Decimal(1_000_000)
CALL_STATUSES = ("succeeded", "failed", "interrupted")


def _count(value: Any) -> int | None:
    """A provider count is trusted only if it is a real non-negative int (bool is an int subclass: rejected)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


@dataclass(frozen=True)
class CallUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None  # cache READ, subset of input_tokens
    cache_write_tokens: int | None = None  # cache creation, subset of input_tokens
    reasoning_tokens: int | None = None  # subset of output_tokens

    @property
    def reported(self) -> bool:
        """Usable for accounting only when BOTH input and output counts were reported."""
        return self.input_tokens is not None and self.output_tokens is not None

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


NO_USAGE = CallUsage()


def usage_from_details(details: Mapping[str, Any] | None) -> CallUsage:
    """MAF `UsageDetails` (provider-neutral keys) -> CallUsage. Unknown or malformed values become None."""
    if not details:
        return NO_USAGE
    inp, out = _count(details.get("input_token_count")), _count(details.get("output_token_count"))
    cached = _count(details.get("cache_read_input_token_count"))
    write = _count(details.get("cache_creation_input_token_count"))
    reasoning = _count(details.get("reasoning_output_token_count"))
    # a subset larger than its whole is inconsistent provider data: keep the whole, drop the subset
    if inp is not None:
        cached = cached if cached is None or cached <= inp else None
        write = write if write is None or write <= inp else None
    if out is not None and reasoning is not None and reasoning > out:
        reasoning = None
    return CallUsage(inp, out, cached, write, reasoning)


@dataclass(frozen=True)
class Pricing:
    """Per-million-token prices. `cached_input_per_million` None = no cached discount configured for this model."""

    input_per_million: Decimal | None
    output_per_million: Decimal | None
    cached_input_per_million: Decimal | None = None

    @property
    def available(self) -> bool:
        return self.input_per_million is not None and self.output_per_million is not None


@dataclass(frozen=True)
class CallCost:
    input: Decimal
    output: Decimal
    total: Decimal
    cached_input_priced: bool  # True: cache reads were billed at the configured cached rate


def cost_of(usage: CallUsage, pricing: Pricing) -> CallCost | None:
    """None when usage was not reported or no price is configured (cost UNAVAILABLE, never zero)."""
    inp, out = usage.input_tokens, usage.output_tokens
    in_price, out_price, cached_price = pricing.input_per_million, pricing.output_per_million, pricing.cached_input_per_million
    if inp is None or out is None or in_price is None or out_price is None:
        return None
    cached = usage.cached_input_tokens or 0
    if cached_price is not None and cached > 0:
        input_cost = (Decimal(inp - cached) * in_price + Decimal(cached) * cached_price) / MILLION
    else:
        input_cost = Decimal(inp) * in_price / MILLION
    output_cost = Decimal(out) * out_price / MILLION
    return CallCost(input_cost, output_cost, input_cost + output_cost, cached_price is not None and cached > 0)


def langfuse_usage(usage: CallUsage) -> dict[str, int] | None:
    """Langfuse `usage_details`: the keys partition the total (input excludes cache reads, which get their own key), so a
    Langfuse-side sum never counts a token twice. Reasoning (a subset of output) is NOT a key here; it goes to metadata."""
    inp, out = usage.input_tokens, usage.output_tokens
    if inp is None or out is None:
        return None
    cached = usage.cached_input_tokens or 0
    d = {"input": inp - cached, "output": out, "total": inp + out}
    if cached:
        d["input_cached_tokens"] = cached
    return d


def langfuse_cost(cost: CallCost | None) -> dict[str, float] | None:
    if cost is None:
        return None
    return {"input": float(cost.input), "output": float(cost.output), "total": float(cost.total)}


# -- aggregation ------------------------------------------------------------------------------------------------------------
@dataclass
class UsageTotals:
    """Sum over individual calls. Every call contributes once; a call without reported usage adds no tokens and is counted
    in `calls_without_usage` so totals are known to be lower bounds."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    llm_calls: int = 0
    failed_calls: int = 0
    calls_without_usage: int = 0
    calls_with_cost: int = 0
    input_cost: Decimal = field(default_factory=Decimal)
    output_cost: Decimal = field(default_factory=Decimal)
    total_cost: Decimal = field(default_factory=Decimal)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def usage_complete(self) -> bool:
        return self.calls_without_usage == 0

    @property
    def cost_status(self) -> str:
        """complete: every call with usage has a cost and no call lacks usage; partial: some; unavailable: none."""
        if self.calls_with_cost == 0:
            return "unavailable"
        reported = self.llm_calls - self.calls_without_usage
        return "complete" if self.calls_with_cost == reported and self.usage_complete else "partial"

    def add(self, usage: CallUsage, cost: CallCost | None, *, status: str = "succeeded") -> None:
        self.llm_calls += 1
        if status != "succeeded":
            self.failed_calls += 1
        if not usage.reported:
            self.calls_without_usage += 1
            return
        self.input_tokens += usage.input_tokens or 0
        self.output_tokens += usage.output_tokens or 0
        self.cached_input_tokens += usage.cached_input_tokens or 0
        self.reasoning_tokens += usage.reasoning_tokens or 0
        if cost is not None:
            self.calls_with_cost += 1
            self.input_cost += cost.input
            self.output_cost += cost.output
            self.total_cost += cost.total

    def as_dict(self) -> dict[str, Any]:
        return {
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "totalTokens": self.total_tokens,
            "cachedInputTokens": self.cached_input_tokens,
            "reasoningTokens": self.reasoning_tokens,
            "llmCalls": self.llm_calls,
            "failedCalls": self.failed_calls,
            "callsWithoutUsage": self.calls_without_usage,
            "usageComplete": self.usage_complete,
        }

    def cost_dict(self) -> dict[str, Any]:
        unavailable = self.cost_status == "unavailable"
        return {
            "status": self.cost_status,
            "basis": "estimate from configured model pricing",
            "input": None if unavailable else str(self.input_cost),
            "output": None if unavailable else str(self.output_cost),
            "total": None if unavailable else str(self.total_cost),
        }


def totals_of(calls: Iterable[tuple[CallUsage, CallCost | None, str]]) -> UsageTotals:
    t = UsageTotals()
    for usage, cost, status in calls:
        t.add(usage, cost, status=status)
    return t
