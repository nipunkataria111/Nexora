"""Atomic budget reserve / settle / release on budget_usage.

Reservation is ONE conditional UPDATE: the row lock serialises concurrent callers, so total (used + reserved) can never
exceed a limit no matter how many workers or parallel agents race. No read-modify-write, no retry loops.
"""

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.budgets import BudgetExceededError, Limits, Request, Reservation, UsageUnknownError

_ENSURE = text("insert into budget_usage (run_id, scope_key) values (:run, :scope) on conflict do nothing")

_RESERVE = text("""
    update budget_usage set
        reserved_tokens = reserved_tokens + :tokens, reserved_cost = reserved_cost + :cost,
        reserved_turns = reserved_turns + :turns, reserved_tool_calls = reserved_tool_calls + :calls,
        updated_at = now()
    where run_id = :run and scope_key = :scope and not usage_incomplete
      and tokens + reserved_tokens + :tokens <= :max_tokens
      and cost + reserved_cost + :cost <= :max_cost
      and turns + reserved_turns + :turns <= :max_turns
      and tool_calls + reserved_tool_calls + :calls <= :max_calls
    returning 1""")

_SETTLE = text("""
    update budget_usage set
        reserved_tokens = reserved_tokens - :r_tokens, reserved_cost = reserved_cost - :r_cost,
        reserved_turns = reserved_turns - :r_turns, reserved_tool_calls = reserved_tool_calls - :r_calls,
        tokens = tokens + :a_tokens, cost = cost + :a_cost, turns = turns + :a_turns,
        tool_calls = tool_calls + :a_calls, usage_incomplete = usage_incomplete or :incomplete, updated_at = now()
    where run_id = :run and scope_key = :scope""")

_RELEASE = text("""
    update budget_usage set reserved_tokens = reserved_tokens - :tokens, reserved_cost = reserved_cost - :cost,
        reserved_turns = reserved_turns - :turns, reserved_tool_calls = reserved_tool_calls - :calls, updated_at = now()
    where run_id = :run and scope_key = :scope""")

_DIAGNOSE = text("""
    select tokens + reserved_tokens as tokens, cost + reserved_cost as cost, turns + reserved_turns as turns,
           tool_calls + reserved_tool_calls as calls, usage_incomplete
    from budget_usage where run_id = :run and scope_key = :scope""")


def _dimension(row, limits: Limits, req: Request) -> str:
    if row is None:
        return "scope_missing"
    if row.usage_incomplete:
        raise UsageUnknownError("provider usage was not reported; further spending is refused")
    for name, used, add, cap in (
        ("tokens", row.tokens, req.tokens, limits.max_tokens),
        ("cost", row.cost, req.cost, limits.max_cost),
        ("turns", row.turns, req.turns, limits.max_turns),
        ("tool_calls", row.calls, req.tool_calls, limits.max_tool_calls),
    ):
        if used + add > cap:
            return name
    return "contention"


async def reserve(conn: AsyncConnection, run_id: str, scope_key: str, limits: Limits, req: Request) -> Reservation:
    await conn.execute(_ENSURE, {"run": run_id, "scope": scope_key})
    res = await conn.execute(
        _RESERVE,
        {
            "run": run_id,
            "scope": scope_key,
            "tokens": req.tokens,
            "cost": req.cost,
            "turns": req.turns,
            "calls": req.tool_calls,
            "max_tokens": limits.max_tokens,
            "max_cost": limits.max_cost,
            "max_turns": limits.max_turns,
            "max_calls": limits.max_tool_calls,
        },
    )
    if res.first() is None:
        row = (await conn.execute(_DIAGNOSE, {"run": run_id, "scope": scope_key})).first()
        raise BudgetExceededError(_dimension(row, limits, req))
    return Reservation(run_id, scope_key, req)


async def reserve_all(
    conn: AsyncConnection, run_id: str, scopes: Sequence[tuple[str, Limits]], req: Request
) -> list[Reservation]:
    """Reserve on several scopes (e.g. run + agent) all-or-nothing, using a savepoint."""
    sp = await conn.begin_nested()
    try:
        out = [await reserve(conn, run_id, scope, limits, req) for scope, limits in scopes]
    except BaseException:
        await sp.rollback()
        raise
    await sp.commit()
    return out


async def settle(
    conn: AsyncConnection,
    r: Reservation,
    *,
    actual_tokens: int | None,
    actual_cost: Decimal | None,
    turns: int | None = None,
    tool_calls: int | None = None,
) -> None:
    """Replace the reservation with actuals. None for tokens/cost = provider did not report usage: we record
    nothing invented, flag the scope `usage_incomplete`, and the scope refuses further reservations."""
    incomplete = actual_tokens is None or actual_cost is None
    await conn.execute(
        _SETTLE,
        {
            "run": r.run_id,
            "scope": r.scope_key,
            "r_tokens": r.request.tokens,
            "r_cost": r.request.cost,
            "r_turns": r.request.turns,
            "r_calls": r.request.tool_calls,
            "a_tokens": actual_tokens or 0,
            "a_cost": actual_cost or Decimal(0),
            "a_turns": r.request.turns if turns is None else turns,
            "a_calls": r.request.tool_calls if tool_calls is None else tool_calls,
            "incomplete": incomplete,
        },
    )


async def release(conn: AsyncConnection, r: Reservation) -> None:
    """The call never happened (failed before reaching the provider): give the reservation back."""
    await conn.execute(
        _RELEASE,
        {
            "run": r.run_id,
            "scope": r.scope_key,
            "tokens": r.request.tokens,
            "cost": r.request.cost,
            "turns": r.request.turns,
            "calls": r.request.tool_calls,
        },
    )
