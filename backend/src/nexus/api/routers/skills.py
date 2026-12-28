import dataclasses
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import AuthContext, get_conn, require_action
from nexus.api.pagination import decode_cursor, page
from nexus.api.schemas import ApiModel
from nexus.api.skill_upload import (
    CREATE_OPENAPI_EXTRA,
    CREATE_RESPONSES,
    SkillResponse,
    bad_request_string,
    bind,
    created,
    is_multipart,
    platform_problem,
    unsupported_media_type,
    validation_problem,
)
from nexus.application import skill_csharp_service, skill_service
from nexus.application.skill_csharp_service import StoredDocument
from nexus.core.errors import PreconditionFailedError
from nexus.domain.skill_contract import (
    CSHARP_STATUSES,
    MSG_DOCUMENTS,
    MSG_MARKDOWN_AMBIGUOUS,
    MSG_MARKDOWN_ENCODING,
    MSG_STATUS,
    is_allowed_document,
    parse_skill_ref,
    pick_markdown_document,
    to_csharp_id,
)
from nexus.infrastructure.storage.skill_documents import SkillDocumentStorageError, safe_file_name

library = APIRouter(prefix="/skills", tags=["skills"])
agent_skills = APIRouter(prefix="/projects/{project_id}/agents/{agent_id}/skills", tags=["skills"])
# Skill ids: a UUID, or the C# form "skill-<32 hex>" returned by POST /skills (same identity, lossless mapping).
# Documented as a plain string (not format: uuid) so Swagger UI does not reject the C# form client-side.
SkillRef = Annotated[
    UUID,
    BeforeValidator(parse_skill_ref),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": (
                r"^(skill-[0-9a-fA-F]{32}|"
                r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12})$"
            ),
            "description": "Skill id: the C# form skill-<32 hex> (as returned by POST/GET /skills) or a UUID.",
            "examples": ["skill-80d89fc147e144df83ef562afc857d90"],
        }
    ),
]


class SkillPatch(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=64)
    status: str | None = None
    # Content change: appends a new internal version (reviewed automatically, made current). An omitted field is carried over.
    body: str | None = Field(default=None, max_length=100_000)
    frontmatter: dict[str, Any] | None = None


class SkillOut(ApiModel):
    id: UUID
    scope: str
    name: str
    description: str
    category: str | None
    status: str
    current_version: int | None
    has_code: bool
    source_skill_id: UUID | None
    created_at: datetime
    updated_at: datetime


class PageInfo(BaseModel):
    limit: int
    nextCursor: str | None = None  # noqa: N815


class SkillPage(BaseModel):
    items: list[SkillResponse]
    page: PageInfo


class AttachIn(ApiModel):
    skill_id: SkillRef
    pinned_version: int | None = Field(default=None, ge=1)
    # True: the skill's instructions are in the agent's prompt from the first call, so no `load_skill` call is needed.
    # Omitted: an existing attachment keeps its setting; a new one is loaded on demand.
    preload: bool | None = None


class PreloadIn(ApiModel):
    preload: bool


def _skill(row: dict) -> SkillOut:
    return SkillOut.model_validate({k: v for k, v in row.items() if k in SkillOut.model_fields})


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _expected(if_match: str | None) -> int:
    if not if_match:
        raise PreconditionFailedError("If-Match header is required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise PreconditionFailedError("invalid If-Match") from None


# -- library (system permissions) ----------------------------------------------------------------------------------------
@library.post(
    "",
    status_code=201,
    response_model=SkillResponse,
    openapi_extra=CREATE_OPENAPI_EXTRA,
    responses=CREATE_RESPONSES,
    description=(
        "C# contract (SkillController.Create): multipart/form-data with the CreateSkillRequest fields and optional `documents` "
        "files (.md, .py, .json, .txt, .zip). Documents are stored as attachments; `Body` is the skill.md content. `Body` is "
        "optional: when it is omitted, the uploaded .md document (the only one, or the one named SKILL.md) becomes `Body`; "
        "when it is sent, it wins and every document is still stored."
    ),
)
async def create(
    request: Request,
    ctx: AuthContext = Depends(require_action("skill.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    if not is_multipart(request):
        return unsupported_media_type(request)
    form = await request.form()
    cmd, files, errors = bind(list(form.multi_items()))
    if cmd is None:
        return validation_problem(request, errors)
    if not cmd.name.strip():
        return bad_request_string(request, "Skill name is required and cannot be empty.")
    if cmd.status not in CSHARP_STATUSES:
        return bad_request_string(request, MSG_STATUS)
    sizes = [f.size if f.size is not None else len(await f.read()) for f in files]
    if any(n == 0 or not is_allowed_document(f.filename or "") for f, n in zip(files, sizes, strict=True)):
        return bad_request_string(request, MSG_DOCUMENTS)
    if cmd.body is None:  # Body omitted: the uploaded skill.md (if any) is the skill's Markdown
        try:
            idx = pick_markdown_document([f.filename or "" for f in files])
        except ValueError:
            return bad_request_string(request, MSG_MARKDOWN_AMBIGUOUS)
        if idx is not None:
            await files[idx].seek(0)
            try:
                cmd = dataclasses.replace(cmd, body=(await files[idx].read()).decode("utf-8-sig"))
            except UnicodeDecodeError:
                return bad_request_string(request, MSG_MARKDOWN_ENCODING)
    skill_id = uuid4()
    storage = request.app.state.skill_documents
    stored: list[StoredDocument] = []
    try:
        for f in files:
            await f.seek(0)
            doc = await storage.upload("global", to_csharp_id(skill_id), f.filename or "", f.content_type, await f.read())
            stored.append(
                StoredDocument(doc.blob_name, safe_file_name(f.filename or ""), doc.content_type, doc.length, doc.sha256)
            )
    except SkillDocumentStorageError as e:
        return platform_problem(request, str(e))
    body = await skill_csharp_service.create_skill(
        conn, actor=ctx.principal.user_id, skill_id=skill_id, cmd=cmd, documents=stored, request_id=_rid(request)
    )
    resp = created(body)
    row = await skill_service.get_skill(conn, skill_id)
    resp.headers["ETag"] = f'"{row["row_version"]}"'
    return resp


@library.get("", response_model=SkillPage)
async def list_(
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    status: str | None = None,
    category: str | None = None,
    _: AuthContext = Depends(require_action("skill.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    rows = await skill_service.list_skills(conn, limit + 1, decode_cursor(cursor), status, category)
    p = page(rows, limit, lambda r: r["created_at"], lambda r: r["id"])
    p["items"] = [SkillResponse.model_validate(b) for b in await skill_csharp_service.skill_responses(conn, p["items"])]
    return p


@library.get("/{skill_id}", response_model=SkillResponse)
async def get_one(
    skill_id: SkillRef,
    response: Response,
    _: AuthContext = Depends(require_action("skill.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    row = await skill_service.get_skill(conn, skill_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    [body] = await skill_csharp_service.skill_responses(conn, [row])
    return SkillResponse.model_validate(body)


@library.patch("/{skill_id}", response_model=SkillOut)
async def patch(
    skill_id: SkillRef,
    body: SkillPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None),
    ctx: AuthContext = Depends(require_action("skill.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    await skill_service.update_skill(
        conn,
        actor=ctx.principal.user_id,
        skill_id=skill_id,
        expected_version=_expected(if_match),
        changes=body.model_dump(exclude_unset=True),
        request_id=_rid(request),
    )
    row = await skill_service.get_skill(conn, skill_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    return _skill(row)


@library.delete("/{skill_id}", status_code=204)
async def delete(
    skill_id: SkillRef,
    request: Request,
    ctx: AuthContext = Depends(require_action("skill.manage")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await skill_service.delete_skill(conn, actor=ctx.principal.user_id, skill_id=skill_id, request_id=_rid(request))
    return Response(status_code=204)


class DuplicateIn(ApiModel):
    name: str = Field(min_length=1, max_length=120)


@library.post("/{skill_id}/duplicate", status_code=201, response_model=SkillOut)
async def duplicate(
    skill_id: SkillRef,
    body: DuplicateIn,
    request: Request,
    response: Response,
    ctx: AuthContext = Depends(require_action("skill.manage")),
    conn: AsyncConnection = Depends(get_conn),
):
    new_id = await skill_service.duplicate_skill(
        conn, actor=ctx.principal.user_id, skill_id=skill_id, name=body.name, request_id=_rid(request)
    )
    row = await skill_service.get_skill(conn, new_id)
    response.headers["ETag"] = f'"{row["row_version"]}"'
    response.headers["Location"] = f"/api/v1/skills/{new_id}"
    return _skill(row)


@library.post("/{skill_id}/test")
async def check_skill(
    skill_id: SkillRef,
    version: int | None = Query(None, ge=1),
    _: AuthContext = Depends(require_action("skill.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    """Validates stored content without executing anything."""
    return await skill_service.check_skill(conn, skill_id, version)


# -- per-agent (project permissions) -------------------------------------------------------------------------------------
@agent_skills.get("")
async def list_agent(
    agent_id: UUID, ctx: AuthContext = Depends(require_action("agent.read")), conn: AsyncConnection = Depends(get_conn)
):
    rows = await skill_service.list_agent_skills(conn, ctx.project_id, agent_id)
    return {
        "items": [
            {
                "skillId": str(r["skill_id"]),
                "scope": r["scope"],
                "name": r["name"],
                "status": r["status"],
                "position": r["position"],
                "preload": r["preload"],
                "effectiveVersion": r["effective_version"],
                "effectiveReviewed": r["effective_reviewed"],
            }
            for r in rows
        ]
    }


@agent_skills.put("", status_code=204)
async def attach(
    agent_id: UUID,
    body: AttachIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await skill_service.attach_library_skill(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        agent_id=agent_id,
        skill_id=body.skill_id,
        pinned_version=body.pinned_version,
        preload=body.preload,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@agent_skills.post("/copies", status_code=201)
async def copy(
    agent_id: UUID,
    body: AttachIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
):
    cid = await skill_service.copy_to_agent(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        agent_id=agent_id,
        source_skill_id=body.skill_id,
        preload=body.preload,
        request_id=_rid(request),
    )
    return {"skillId": str(cid)}


@agent_skills.patch("/{skill_id}", status_code=204)
async def set_preload(
    agent_id: UUID,
    skill_id: SkillRef,
    body: PreloadIn,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await skill_service.set_skill_preload(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        agent_id=agent_id,
        skill_id=skill_id,  # type: ignore[arg-type]
        preload=body.preload,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@agent_skills.delete("/{skill_id}", status_code=204)
async def detach(
    agent_id: UUID,
    skill_id: SkillRef,
    request: Request,
    ctx: AuthContext = Depends(require_action("agent.update")),
    conn: AsyncConnection = Depends(get_conn),
) -> Response:
    await skill_service.detach_skill(
        conn,
        actor=ctx.principal.user_id,
        project_id=ctx.project_id,
        agent_id=agent_id,
        skill_id=skill_id,
        request_id=_rid(request),
    )
    return Response(status_code=204)


@agent_skills.get("/{skill_id}")
async def agent_skill(
    agent_id: UUID,
    skill_id: SkillRef,
    ctx: AuthContext = Depends(require_action("agent.read")),
    conn: AsyncConnection = Depends(get_conn),
):
    r = await skill_service.agent_skill_detail(conn, ctx.project_id, agent_id, skill_id)  # type: ignore[arg-type]
    return {
        "skillId": str(r["skill_id"]),
        "scope": r["scope"],
        "name": r["name"],
        "status": r["status"],
        "position": r["position"],
        "preload": r["preload"],
        "effectiveVersion": r["effective_version"],
        "effectiveReviewed": r["effective_reviewed"],
        "body": r["body"],
        "bodySha256": r["bodySha256"],
        "frontmatter": r["frontmatter"],
    }
