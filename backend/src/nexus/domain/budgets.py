"""Pure budget arithmetic. No framework imports. All limits are explicit (config resolution rejects absent values)."""

from dataclasses import dataclass
from decimal import Decimal

from nexus.core.errors import DomainError


class BudgetExceededError(DomainError):
    code = "budget.exceeded"
    status_hint = 409

    def __init__(self, dimension: str) -> None:
        super().__init__(f"budget exceeded: {dimension}")
        self.dimension = dimension


class UsageUnknownError(DomainError):
    """Provider omitted usage earlier in this scope; further spending is refused (fail closed)."""

    code = "budget.usage_unknown"
    status_hint = 409


@dataclass(frozen=True)
class Limits:
    max_tokens: int
    max_cost: Decimal
    max_turns: int
    max_tool_calls: int

    def __post_init__(self) -> None:
        if min(self.max_tokens, self.max_turns, self.max_tool_calls) <= 0 or self.max_cost <= 0:
            raise ValueError("budget limits must be positive")


@dataclass(frozen=True)
class Request:
    tokens: int = 0
    cost: Decimal = Decimal(0)
    turns: int = 0
    tool_calls: int = 0

    def __post_init__(self) -> None:
        if min(self.tokens, self.turns, self.tool_calls) < 0 or self.cost < 0:
            raise ValueError("budget request must not be negative")


@dataclass(frozen=True)
class Reservation:
    run_id: str
    scope_key: str
    request: Request


def agent_scope(agent_id: str) -> str:
    return f"agent:{agent_id}"


RUN_SCOPE = "run"
