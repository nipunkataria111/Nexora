"""RFC 9457 problem+json. Unexpected errors expose only a trace id; never messages, stack traces or SQL."""

import uuid
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from nexus.core.errors import DomainError, TooManyRequestsError
from nexus.domain.config_resolution import ConfigResolutionError
from nexus.domain.workflows import WorkflowInvalidError

log = structlog.get_logger()
TITLES = {
    401: "Authentication required",
    403: "Forbidden",
    404: "Not found",
    409: "Conflict",
    413: "Payload too large",
    415: "Unsupported media type",
    422: "Validation failed",
    428: "Precondition required",
    500: "Internal error",
    503: "Dependency unavailable",
}


def problem(
    request: Request, status: int, code: str, detail: str = "", headers: dict[str, str] | None = None, **extra: Any
) -> JSONResponse:
    trace = getattr(request.state, "request_id", None) or str(uuid.uuid4())
    body = {
        "type": f"urn:nexus:error:{code}",
        "title": TITLES.get(status, "Error"),
        "status": status,
        "detail": detail,
        "code": code,
        "traceId": trace,
        "errors": [],
        **extra,
    }
    if status == 401:
        headers = {**(headers or {}), "WWW-Authenticate": 'Bearer error="invalid_token"'}
    return JSONResponse(body, status_code=status, media_type="application/problem+json", headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ConfigResolutionError)
    async def _config(request: Request, exc: ConfigResolutionError):
        return problem(
            request,
            422,
            exc.code,
            "configuration is invalid",
            errors=[{"loc": [i.field], "code": i.code, "msg": i.detail} for i in exc.issues],
        )

    @app.exception_handler(WorkflowInvalidError)
    async def _workflow(request: Request, exc: WorkflowInvalidError):
        return problem(
            request,
            422,
            exc.code,
            "workflow definition is invalid",
            errors=[{"loc": [i.path], "code": i.code, "msg": i.message} for i in exc.issues],
        )

    @app.exception_handler(DomainError)
    async def _domain(request: Request, exc: DomainError):
        if exc.status_hint == 500:  # unexpected/internal: trace id only
            log.error("domain_error_500", code=exc.code)
            return problem(request, 500, "internal.error")
        if exc.status_hint >= 502:  # dependency failures keep their status and code; details stay generic
            log.warning("dependency_failure", code=exc.code, status=exc.status_hint)
        hdr = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyRequestsError) else None
        return problem(request, exc.status_hint, exc.code, exc.detail, headers=hdr)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errs = [{"loc": [str(x) for x in e["loc"]], "code": e["type"], "msg": e["msg"]} for e in exc.errors()]
        return problem(request, 422, "validation.failed", "request validation failed", errors=errs)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        return problem(request, exc.status_code, "not_found" if exc.status_code == 404 else f"http.{exc.status_code}")

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.error("unhandled_exception", error_type=type(exc).__name__)  # type only; message may hold secrets/PII
        return problem(request, 500, "internal.error")
