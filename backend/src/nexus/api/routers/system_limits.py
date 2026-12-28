"""The system safety ceilings. Any approved caller may READ them (the agent form shows what is allowed); only a system
administrator may change them. Nothing is defaulted: a limit nobody has set is null, and runs fail closed until it is."""

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic.alias_generators import to_camel
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, Principal, authenticated_only, get_conn, require_action
from nexus.api.schemas import ApiModel
from nexus.application import system_limits_service
from nexus.domain.system_limits import KEEP_WHEN_OMITTED

router = APIRouter(tags=["system limits"])


class SystemLimitsIn(ApiModel):
    """Every limit is required (null = leave it unset), so a client can never unset one by leaving it out."""

    max_output_tokens: int | None
    max_run_tokens: int | None
    max_run_cost: Decimal | None
    max_turns: int | None
    max_tool_calls: int | None
    max_concurrent_runs: int | None
    max_temperature: Decimal | None
    # Newer limits: leaving one out keeps its saved value (older clients do not send them).
    max_orchestration_rounds: int | None = None
    max_loop_iterations: int | None = None


class SystemLimitsOut(ApiModel):
    max_output_tokens: int | None
    max_run_tokens: int | None
    max_run_cost: float | None
    max_turns: int | None
    max_tool_calls: int | None
    max_concurrent_runs: int | None
    max_temperature: float | None
    max_orchestration_rounds: int | None = None
    max_loop_iterations: int | None = None
    updated_at: datetime | None


class LimitWarning(ApiModel):
    limit: str  # the limit's API name, e.g. maxOutputTokens
    kind: str  # what holds a value above it: "agents" or "projects"
    count: int


class SystemLimitsSaved(SystemLimitsOut):
    """What was saved, plus what the new limits now leave above them: those agents/projects are refused at their next run."""

    warnings: list[LimitWarning]


@router.get("/system-limits", response_model=SystemLimitsOut)
async def read_limits(_: Principal = Depends(authenticated_only), conn: AsyncConnection = Depends(get_conn)):
    return await system_limits_service.get_limits(conn)


@router.put("/system-limits", response_model=SystemLimitsSaved)
async def save_limits(
    body: SystemLimitsIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("platform.administer")),
    conn: AsyncConnection = Depends(get_conn),
):
    saved = await system_limits_service.update_limits(
        conn,
        actor=ctx.principal.user_id,
        values={k: v for k, v in body.model_dump().items() if k not in KEEP_WHEN_OMITTED or k in body.model_fields_set},
        request_id=getattr(request.state, "request_id", None),
    )
    return {**saved, "warnings": [{**w, "limit": to_camel(w["limit"])} for w in saved["warnings"]]}
