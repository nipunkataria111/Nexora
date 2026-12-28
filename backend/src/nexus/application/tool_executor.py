"""REST tool executor. Runs only through EgressPolicy. Arguments are validated against the tool's JSON Schema BEFORE any
network call; non-2xx upstream bodies are never returned (they may contain secrets or injected instructions); a stored
secret echoed back by the upstream is redacted; retries happen only for idempotent tools and are bounded."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from nexus.infrastructure.egress import EgressDeniedError, EgressLimitError, EgressPolicy

MAX_ARGUMENT_BYTES = 64 * 1024
RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
MAX_BACKOFF_SECONDS = 30.0
REDACTED = "***"


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    content: str
    error_code: str | None = None
    status: int | None = None
    truncated: bool = False
    output_size: int = 0
    attempts: int = 1
    outcome_unknown: bool = False  # request may have reached the upstream (timeout / dropped connection)


def argument_problems(schema: dict[str, Any], arguments: Any) -> list[str]:
    """Paths and validator names only: argument VALUES are never echoed."""
    v = Draft202012Validator(schema, format_checker=FormatChecker())
    errs = sorted(v.iter_errors(arguments), key=lambda e: list(e.absolute_path))
    return [f"/{'/'.join(map(str, e.absolute_path))}: {e.validator}" for e in errs[:5]]


def shape(text_: str, mode: str, limit: int) -> tuple[str, bool]:
    if len(text_) <= limit:
        return text_, False
    if mode == "text_head_tail":
        head, tail = limit * 2 // 3, limit // 3
        omitted = len(text_) - head - tail
        return f"{text_[:head]}\n…[{omitted} characters omitted]…\n{text_[-tail:]}", True
    return text_[:limit] + "\n…[truncated]", True


class RestToolExecutor:
    def __init__(
        self, egress: EgressPolicy, *, max_output_chars: int, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        self._egress, self._max_out, self._sleep = egress, max_output_chars, sleep

    async def execute(self, tool: dict[str, Any], arguments: dict[str, Any], *, secret: str | None) -> ToolResult:
        problems = argument_problems(tool["parameters_schema"], arguments)
        if problems:
            return ToolResult(False, "argument validation failed: " + "; ".join(problems), "tool.invalid_arguments", attempts=0)
        payload = json.dumps(arguments, separators=(",", ":")).encode()
        if len(payload) > MAX_ARGUMENT_BYTES:
            return ToolResult(False, "arguments are too large", "tool.arguments_too_large", attempts=0)
        headers = {"Content-Type": "application/json", "Accept": "text/plain, application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        retries = tool["max_retries"] if tool["is_idempotent"] else 0  # never auto-repeat a non-idempotent call
        delay = float(tool["retry_base_delay_seconds"] or 0)
        for attempt in range(1, retries + 2):
            try:
                resp = await self._egress.fetch(
                    "POST", tool["target"], headers=headers, content=payload, timeout=float(tool["timeout_seconds"])
                )
            except EgressDeniedError:
                return ToolResult(
                    False, "the tool endpoint is not permitted by the egress policy", "egress.denied", attempts=attempt
                )
            except EgressLimitError as e:
                unknown = e.reason in ("timeout", "connection_failed")
                if unknown and attempt <= retries:
                    await self._sleep(min(delay * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS))
                    continue
                code = {
                    "timeout": "tool.timeout",
                    "connection_failed": "tool.connection_failed",
                    "response_too_large": "tool.response_too_large",
                }.get(e.reason, "tool.error")
                return ToolResult(False, "the tool call did not complete", code, attempts=attempt, outcome_unknown=unknown)
            if resp.status in RETRYABLE_STATUS and attempt <= retries:
                await self._sleep(min(delay * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS))
                continue
            if not 200 <= resp.status < 300:
                return ToolResult(
                    False,
                    f"the tool endpoint returned an error (HTTP {resp.status // 100}xx)",
                    f"tool.upstream_{resp.status // 100}xx",
                    status=resp.status,
                    attempts=attempt,
                )
            body = resp.body.decode("utf-8", errors="replace")
            if secret:
                body = body.replace(secret, REDACTED)
            out, truncated = shape(body, tool["result_shaping"], self._max_out)
            return ToolResult(True, out, status=resp.status, truncated=truncated, output_size=len(body), attempts=attempt)
        return ToolResult(False, "the tool call did not complete", "tool.error", attempts=retries + 1)  # unreachable
