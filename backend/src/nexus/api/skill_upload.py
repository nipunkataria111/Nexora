"""C# contract for POST /api/v1/skills: multipart binding, C#-shaped errors, response model, OpenAPI request body.

Behaviour was verified against real ASP.NET Core (net10) model binding using a scratch app with the C# DTO and action signature:
* form keys are case-insensitive; a repeated scalar key binds its FIRST value; form files never bind to text fields;
* empty/whitespace values are "no value": [Required] Name fails, defaulted fields take their default, Provenance is null;
  (deliberate Python deviation: Body is optional, see the router for how an uploaded .md document fills it);
* bools follow bool.TryParse ("true"/"false", any case); "" -> "The value '' is invalid.", other -> "The value 'x' is not valid.";
* Conflicts binds repeated `Conflicts` values, else contiguous `Conflicts[0..n]`; an empty entry binds as null;
* only `documents` (any case) binds files;
* binding errors -> 400 ValidationProblemDetails; controller rules -> 400 string (text/plain, or a JSON string when the client
  sends an Accept list without */* that prefers JSON); storage errors -> 400 problem with code config.invalid;
  a non-multipart body -> 415 problem.
"""

import json
import secrets
from datetime import datetime
from typing import Any

from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from starlette.datastructures import UploadFile

from nexus.application.skill_csharp_service import CreateSkillCommand
from nexus.domain.skill_contract import format_datetimeoffset, parse_csharp_bool

VALIDATION_TYPE = "https://tools.ietf.org/html/rfc9110#section-15.5.1"
UNSUPPORTED_TYPE = "https://tools.ietf.org/html/rfc9110#section-15.5.16"
# "Reviewed" is still bound (C# binding errors for invalid values) but ignored: new skills are always reviewed.
FIELDS = ("Body", "Reviewed", "Name", "Conflicts", "Provenance", "Version", "Description", "Category", "Status", "HasCode")
DEFAULTS = {"Version": "1.0.0", "Description": "", "Category": "General", "Status": "Draft"}


class SkillResponse(BaseModel):
    """C# Nexus.Contracts.SkillResponse, serialised camelCase by System.Text.Json."""

    model_config = ConfigDict(populate_by_name=True)
    id: str
    version: str
    hash: str
    body: str | None = None  # the skill.md content; None when the skill has no body (optional, unlike C#)
    reviewed: bool
    conflicts: list[str | None] | None = None
    provenance: str | None = None
    document: list[str] | None = None
    description: str = ""
    category: str = "General"
    status: str = "Draft"
    updated_at: datetime = Field(alias="updatedAt")
    has_code: bool = Field(default=False, alias="hasCode")
    name: str = ""

    @field_serializer("updated_at")
    def _dto(self, v: datetime) -> str:
        return format_datetimeoffset(v)


class ValidationProblemDetails(BaseModel):
    type: str = VALIDATION_TYPE
    title: str = "One or more validation errors occurred."
    status: int = 400
    errors: dict[str, list[str]]
    traceId: str  # noqa: N815


class PlatformProblem(BaseModel):
    type: str
    title: str = "Platform request rejected"
    status: int
    detail: str
    code: str
    traceId: str  # noqa: N815


# -- responses -----------------------------------------------------------------------------------------------------------
def _trace_id(request: Request) -> str:
    """ASP.NET ProblemDetails traceId = Activity.Id (W3C: 00-<trace>-<span>-00); reuse an incoming traceparent trace id."""
    tp = (request.headers.get("traceparent") or "").split("-")
    trace = tp[1] if len(tp) == 4 and len(tp[1]) == 32 else secrets.token_hex(16)
    return f"00-{trace}-{secrets.token_hex(8)}-00"


def _json(status: int, body: Any, media: str) -> Response:
    return Response(json.dumps(body, separators=(",", ":")), status_code=status, media_type=media)


def validation_problem(request: Request, errors: dict[str, list[str]]) -> Response:
    body = ValidationProblemDetails(errors=errors, traceId=_trace_id(request)).model_dump()
    return _json(400, body, "application/problem+json; charset=utf-8")


def platform_problem(request: Request, detail: str, code: str = "config.invalid") -> Response:
    body = PlatformProblem(type=VALIDATION_TYPE, status=400, detail=detail, code=code, traceId=_trace_id(request))
    return _json(400, body.model_dump(), "application/problem+json; charset=utf-8")


def unsupported_media_type(request: Request) -> Response:
    body = {"type": UNSUPPORTED_TYPE, "title": "Unsupported Media Type", "status": 415, "traceId": _trace_id(request)}
    return _json(415, body, "application/problem+json")


def _prefers_json(accept: str) -> bool:
    """MVC output-formatter selection for a string result (RespectBrowserAcceptHeader=false)."""
    types: list[tuple[float, int, str]] = []
    for i, part in enumerate(p for p in accept.split(",") if p.strip()):
        bits = [b.strip() for b in part.split(";")]
        q = 1.0
        for b in bits[1:]:
            if b.lower().startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        types.append((q, i, bits[0].lower()))
    if not types or any(t == "*/*" for _, _, t in types):
        return False  # */* present: Accept is ignored and the first formatter (text/plain) wins
    for q, _, t in sorted(types, key=lambda x: (-x[0], x[1])):
        if q <= 0:
            continue
        if t in ("text/plain", "text/*"):
            return False
        if t in ("application/json", "text/json", "application/*") or t.endswith("+json"):
            return True
    return False


def bad_request_string(request: Request, message: str) -> Response:
    """C# `return BadRequest("...")`."""
    if _prefers_json(request.headers.get("accept", "")):
        return _json(400, message, "application/json; charset=utf-8")
    return Response(message, status_code=400, media_type="text/plain; charset=utf-8")


def created(body: dict[str, Any]) -> Response:
    payload = SkillResponse.model_validate(body).model_dump(by_alias=True, mode="json")
    return _json(201, payload, "application/json; charset=utf-8")


# -- binding -------------------------------------------------------------------------------------------------------------
def is_multipart(request: Request) -> bool:
    return request.headers.get("content-type", "").split(";")[0].strip().lower() == "multipart/form-data"


def bind(items: list[tuple[str, Any]]) -> tuple[CreateSkillCommand | None, list[UploadFile], dict[str, list[str]]]:
    by_key: dict[str, list[Any]] = {}
    for k, v in items:
        by_key.setdefault(k.lower(), []).append(v)

    def first_text(key: str) -> str | None:
        vals = [v for v in by_key.get(key.lower(), []) if isinstance(v, str)]
        return vals[0] if vals else None

    def value(raw: str | None) -> str | None:  # ConvertEmptyStringToNull (whitespace counts as empty)
        return None if raw is None or not raw.strip() else raw

    errors: dict[str, list[str]] = {}
    bound: dict[str, Any] = {}
    for f in FIELDS:
        if f == "Conflicts":
            plain = [v for v in by_key.get("conflicts", []) if isinstance(v, str)]
            if not plain:
                i = 0
                while (raw := first_text(f"conflicts[{i}]")) is not None:
                    plain.append(raw)
                    i += 1
            bound[f] = [value(v) for v in plain] if plain else None
        elif f in ("Reviewed", "HasCode"):
            raw = first_text(f)
            if raw is None:
                bound[f] = False
            elif value(raw) is None:
                errors[f] = [f"The value '{raw}' is invalid."]
            elif (b := parse_csharp_bool(raw)) is None:
                errors[f] = [f"The value '{raw}' is not valid."]
            else:
                bound[f] = b
        else:
            v = value(first_text(f))
            if v is None and f == "Name":  # Body is optional (it may come from an uploaded .md document)
                errors[f] = [f"The {f} field is required."]
            bound[f] = v if v is not None else DEFAULTS.get(f)
    files = [v for v in by_key.get("documents", []) if isinstance(v, UploadFile)]
    if errors:
        return None, files, errors
    cmd = CreateSkillCommand(
        body=bound["Body"],
        name=bound["Name"],
        conflicts=bound["Conflicts"],
        provenance=bound["Provenance"],
        version=bound["Version"],
        description=bound["Description"],
        category=bound["Category"],
        status=bound["Status"],
        has_code=bound["HasCode"],
    )
    return cmd, files, errors


# -- OpenAPI -------------------------------------------------------------------------------------------------------------
def _s(t: str, **kw: Any) -> dict[str, Any]:
    return {"type": t, **kw}


CREATE_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["Name"],
                    "properties": {
                        "Body": _s(
                            "string",
                            description=(
                                "Optional skill.md Markdown. When omitted, the content of the uploaded .md document becomes "
                                "Body (the only .md, or the one named SKILL.md). When sent, Body wins and uploaded documents "
                                "are still stored and listed in `document`."
                            ),
                        ),
                        "Reviewed": _s(
                            "boolean",
                            deprecated=True,
                            description="Ignored (kept for C# compatibility): every new skill is reviewed automatically.",
                        ),
                        "Name": _s("string"),
                        "Conflicts": _s("array", items=_s("string")),
                        "Provenance": _s("string", description='Defaults to "unspecified".'),
                        "Version": _s("string", default="1.0.0"),
                        "Description": _s("string", default=""),
                        "Category": _s("string", default="General"),
                        "Status": _s("string", default="Draft", enum=["Active", "Draft", "Inactive"]),
                        "HasCode": _s("boolean", default=False),
                        "documents": _s(
                            "array",
                            items=_s("string", format="binary"),
                            description=(
                                "Optional non-empty .md, .py, .json, .txt or .zip files. All are stored; when Body is "
                                "omitted, the .md document's UTF-8 content is also used as Body."
                            ),
                        ),
                    },
                },
                "encoding": {"Conflicts": {"style": "form", "explode": True}},
            }
        },
    }
}

CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {
        "description": "Bad Request: ValidationProblemDetails (binding), a string (controller rule), or a platform problem",
        "content": {
            "application/problem+json": {
                "schema": {"oneOf": [ValidationProblemDetails.model_json_schema(), PlatformProblem.model_json_schema()]}
            },
            "text/plain": {"schema": _s("string")},
            "application/json": {"schema": _s("string")},
        },
    },
    415: {"description": "Unsupported Media Type (body is not multipart/form-data)"},
}
