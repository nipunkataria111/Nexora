from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from nexus.infrastructure.db.migration_head import code_head

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "live"}


@router.get("/ready")
async def ready(request: Request):
    """DB reachable and applied migration == code head. No detail leaks to callers."""
    try:
        async with request.app.state.engine.connect() as c:
            applied = (await c.execute(text("select version_num from alembic_version"))).scalar_one_or_none()
    except Exception:  # noqa: BLE001  readiness must report, never raise
        return JSONResponse({"status": "not_ready"}, status_code=503)
    return JSONResponse(
        {"status": "ready"} if applied == code_head() else {"status": "not_ready"},
        status_code=200 if applied == code_head() else 503,
    )
