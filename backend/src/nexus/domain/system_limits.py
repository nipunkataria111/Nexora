"""System safety ceilings (pure): the most any project, agent or run may use.

Every value comes from an administrator. Nothing is defaulted or suggested here, and the bounds below are the storage types' own
(a whole number that fits the column, a decimal that fits its precision), not policy. A limit left unset (None) means "not
configured": runs fail closed until it is set (decision N-3).
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from nexus.core.errors import ValidationFailedError

INTEGER_LIMITS = (
    "max_output_tokens",
    "max_run_tokens",
    "max_turns",
    "max_tool_calls",
    "max_concurrent_runs",
    "max_orchestration_rounds",
    "max_loop_iterations",
)
# Added after clients were written: a save that leaves one of these out keeps its current value (every other limit must be
# sent, null included, so that leaving one out can never unset it).
KEEP_WHEN_OMITTED = frozenset({"max_orchestration_rounds", "max_loop_iterations"})
# name -> (precision, scale) of its column; the value must fit exactly (it is rejected rather than silently rounded)
DECIMAL_LIMITS: dict[str, tuple[int, int]] = {"max_run_cost": (20, 8), "max_temperature": (4, 2)}
LIMIT_FIELDS = (*INTEGER_LIMITS, *DECIMAL_LIMITS)
NON_NEGATIVE_DECIMALS = frozenset({"max_temperature"})  # 0 is a valid temperature; a cost of 0 is not a limit
INTEGER_COLUMN_MAX = 2**31 - 1


def _integer_problem(name: str, value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= INTEGER_COLUMN_MAX:
        return f"{name} must be a whole number from 1 to {INTEGER_COLUMN_MAX}"
    return None


def _decimal_problem(name: str, value: Any) -> str | None:
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return f"{name} must be a number"
    precision, scale = DECIMAL_LIMITS[name]
    exponent = number.as_tuple().exponent
    if not number.is_finite() or not isinstance(exponent, int):
        return f"{name} must be a number"
    if number < 0 or (number == 0 and name not in NON_NEGATIVE_DECIMALS):
        return f"{name} must be greater than 0" if name not in NON_NEGATIVE_DECIMALS else f"{name} must be 0 or more"
    if -exponent > scale or number >= Decimal(10) ** (precision - scale):
        return f"{name} may have at most {scale} decimal places and {precision - scale} digits before the point"
    return None


def validate_system_limits(values: dict[str, Any]) -> dict[str, Any]:
    """`values` holds every limit (None = not configured). Returns them, decimals as Decimal; reports every problem at once."""
    problems: list[str] = []
    checked: dict[str, Any] = {}
    for name in LIMIT_FIELDS:
        if name not in values:
            problems.append(f"{name} is required (send null to leave it unset)")
            continue
        value = values[name]
        if value is None:
            checked[name] = None
            continue
        problem = _integer_problem(name, value) if name in INTEGER_LIMITS else _decimal_problem(name, value)
        if problem:
            problems.append(problem)
        else:
            checked[name] = value if name in INTEGER_LIMITS else Decimal(str(value))
    output, run = checked.get("max_output_tokens"), checked.get("max_run_tokens")
    if output is not None and run is not None and run < output:
        problems.append("max_run_tokens must be at least max_output_tokens (a run must fit one full response)")
    if problems:
        raise ValidationFailedError("; ".join(problems))
    return checked
