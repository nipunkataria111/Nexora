"""Structured JSON logging with contextvars and secret redaction."""

import logging
import re
import sys
from typing import Any

import structlog

_SENSITIVE_KEYS = re.compile(r"(password|secret|token|api[_-]?key|authorization|credential)", re.I)
_URL_PASSWORD = re.compile(r"(://[^:/\s]+:)[^@/\s]+(@)")


def _redact(_: Any, __: str, event: dict[str, Any]) -> dict[str, Any]:
    for k, v in list(event.items()):
        if _SENSITIVE_KEYS.search(k):
            event[k] = "***"
        elif isinstance(v, str):
            event[k] = _URL_PASSWORD.sub(r"\1***\2", v)
    return event


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(stream=sys.stdout, level=level, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        cache_logger_on_first_use=True,
    )


def bind_context(**kw: str) -> None:
    """request_id, trace_id, project_id, run_id, agent_id, workflow_id, step_key, tool_id."""
    structlog.contextvars.bind_contextvars(**kw)
