"""Knowledge documents: the approved copy of a completed run's final output.

The document is always read from the backend's own record of THAT run (its `run.completed` journal entry, or, when the journal
kept only a preview of a very large output, the final agent's complete original reply), never from what the browser sends.
Every statement is scoped by project and run id, so two runs of one workflow can never read or overwrite each other's
document. The run's output is not changed; approving writes one row, once per run, in one transaction.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, project_guard, workflow_access
from nexus.core.errors import ConflictError, DuplicateTitleError, NotFoundError, ValidationFailedError
from nexus.domain import knowledge as rules

_COLS = (
    "d.id, d.project_id, p.name as project_name, d.workflow_id, w.name as workflow_name, d.run_id, d.title, d.document_type, "
    "d.approval_status, d.approved_by, d.approved_at, d.created_by, d.created_at, d.updated_at, d.content_hash"
)
_FROM = (
    "from knowledge_documents d join projects p on p.id = d.project_id "
    "join workflows w on w.project_id = d.project_id and w.id = d.workflow_id"
)


_DUPLICATE_TITLE = "A document with this name already exists in this project. Choose a different name."
_ATTEMPTS = 5


async def _title_taken(conn: AsyncConnection, project_id: UUID, title: str) -> bool:
    return (
        await conn.execute(
            text("select 1 from knowledge_documents where project_id = :p and lower(title) = lower(:t)"),
            {"p": project_id, "t": title},
        )
    ).first() is not None


async def _free_title(conn: AsyncConnection, project_id: UUID, title: str) -> str:
    candidate, number = title, 2
    while await _title_taken(conn, project_id, candidate):
        candidate, number = rules.numbered_title(title, number), number + 1
    return candidate


async def check_title(conn: AsyncConnection, project_id: UUID, title: str | None) -> dict[str, Any]:
    """Whether `title` is free in the project, and the next default name. It looks at every document of the project, including
    those of workflows hidden from the caller, because a title is unique across the project."""
    title = " ".join((title or "").split())
    untitled = (
        await conn.execute(
            text("select title from knowledge_documents where project_id = :p and lower(title) like 'untitled-%'"),
            {"p": project_id},
        )
    ).scalars()
    return {
        "available": not (title and await _title_taken(conn, project_id, title)),
        "suggestion": rules.next_untitled(list(untitled)),
    }


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def _final_agent_output(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> str | None:
    """The complete original reply of the run's last agent step: used only when the journal kept a preview."""
    return (
        await conn.execute(
            text(
                "select content from agent_output_versions where project_id = :p and run_id = :r "
                "order by created_at desc, version desc limit 1"
            ),
            {"p": project_id, "r": run_id},
        )
    ).scalar()


async def final_document(conn: AsyncConnection, project_id: UUID, run: dict[str, Any]) -> rules.ExtractedDocument:
    """The suitable final document of a COMPLETED run, or a refusal saying why there is none."""
    if run["status"] != "completed":
        raise ConflictError(f"only a completed run can be approved (run.not_completed: the run is {run['status']})")
    row = (
        await conn.execute(
            text(
                "select data from run_events where run_id = :r and project_id = :p and type = 'run.completed' "
                "order by seq desc limit 1"
            ),
            {"r": run["id"], "p": project_id},
        )
    ).first()
    output = (row[0] or {}).get("output") if row else None
    doc = rules.extract_document(output)
    if doc is None and isinstance(output, dict) and output.get("truncated") is True:
        original = await _final_agent_output(conn, project_id, run["id"])
        doc = rules.extract_document(original)
    if doc is None:
        raise ValidationFailedError("the run produced no document that can be saved")
    rules.validate_content(doc)
    return doc


def _summary(r: Any) -> dict[str, Any]:
    return {
        "id": str(r["id"]),
        "projectId": str(r["project_id"]),
        "projectName": r["project_name"],
        "workflowId": str(r["workflow_id"]),
        "workflowName": r["workflow_name"],
        "workflowRunId": str(r["run_id"]),
        "title": r["title"],
        "documentType": r["document_type"],
        "approvalStatus": r["approval_status"],
        "approvedBy": str(r["approved_by"]),
        "approvedAt": r["approved_at"].isoformat(),
        "createdBy": str(r["created_by"]),
        "createdAt": r["created_at"].isoformat(),
        "updatedAt": r["updated_at"].isoformat(),
        "contentHash": r["content_hash"],
    }


def _row_out(r: Any, *, with_content: bool) -> dict[str, Any]:
    out = _summary(r)
    if with_content:
        out["content"] = r["content"]
    else:
        out["preview"] = rules.preview(r["preview_source"])
    return out


async def approve(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, run_id: UUID, title: str | None, request_id: str | None
) -> tuple[dict[str, Any], bool]:
    """Saves the final document of run `run_id`. Returns (document, created); approving a run that is already saved returns its
    document unchanged (created=False), so a retry or a double click can never make a second one.

    A `title` that another document of the project has is refused. Without one, the title taken from the document is numbered
    until it is free."""
    title = rules.clean_title(title)
    for _ in range(_ATTEMPTS):
        result = await _approve_once(conn, actor=actor, project_id=project_id, run_id=run_id, title=title, request_id=request_id)
        if result is not None:
            return result
    raise ConflictError("the document could not be saved; try again")


async def _approve_once(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, run_id: UUID, title: str | None, request_id: str | None
) -> tuple[dict[str, Any], bool] | None:
    """One attempt. None when a concurrent save took the generated title first, so another attempt is needed."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    run = (
        (
            await conn.execute(
                text("select id, workflow_id, status, initiated_by from runs where id = :r and project_id = :p for share"),
                {"r": run_id, "p": project_id},
            )
        )
        .mappings()
        .first()
    )
    if run is None:
        raise NotFoundError("not found")
    existing = await _by_run(conn, project_id, run_id)
    if existing is not None:
        return existing, False
    doc = await final_document(conn, project_id, dict(run))
    workflow_name = (
        await conn.execute(
            text("select name from workflows where project_id = :p and id = :w"), {"p": project_id, "w": run["workflow_id"]}
        )
    ).scalar() or ""
    if title is None:
        name = await _free_title(conn, project_id, rules.derive_title(doc, workflow_name))
    elif await _title_taken(conn, project_id, title):
        raise DuplicateTitleError(_DUPLICATE_TITLE)
    else:
        name = title
    inserted = (
        await conn.execute(
            text(
                "insert into knowledge_documents (project_id, workflow_id, run_id, title, content, content_hash, document_type, "
                "approved_by, created_by) values (:p, :w, :r, :t, :c, :h, :ty, :a, :cb) "
                "on conflict do nothing returning id"
            ),
            {
                "p": project_id,
                "w": run["workflow_id"],
                "r": run_id,
                "t": name,
                "c": doc.content,
                "h": doc.content_hash,
                "ty": doc.document_type,
                "a": actor,
                "cb": run["initiated_by"],
            },
        )
    ).scalar()
    if inserted is None:  # a concurrent save won the race: of this same run, or of another one under this title
        await conn.rollback()
        winner = await _by_run(conn, project_id, run_id)
        if winner is not None:
            return winner, False
        if title is not None:
            raise DuplicateTitleError(_DUPLICATE_TITLE)
        return None
    await audit_service.record(
        conn,
        actor=actor,
        action="knowledge.approve",
        target_type="knowledge_document",
        target_id=str(inserted),
        project_id=project_id,
        request_id=request_id,
        details={"run_id": str(run_id), "workflow_id": str(run["workflow_id"])},
    )
    await conn.commit()
    return await get(conn, inserted, with_content=True), True


async def _by_run(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> dict[str, Any] | None:
    row = (
        (
            await conn.execute(
                text(f"select {_COLS}, d.content, d.content as preview_source {_FROM} where d.project_id = :p and d.run_id = :r"),  # noqa: S608
                {"p": project_id, "r": run_id},
            )
        )
        .mappings()
        .first()
    )
    return None if row is None else _row_out(row, with_content=True)


async def project_of_document(conn: AsyncConnection, document_id: UUID) -> UUID:
    pid = (await conn.execute(text("select project_id from knowledge_documents where id = :i"), {"i": document_id})).scalar()
    if pid is None:
        raise NotFoundError("not found")
    return pid


async def project_of_run(conn: AsyncConnection, run_id: UUID) -> UUID:
    pid = (await conn.execute(text("select project_id from runs where id = :i"), {"i": run_id})).scalar()
    if pid is None:
        raise NotFoundError("not found")
    return pid


async def get(conn: AsyncConnection, document_id: UUID, *, with_content: bool = True) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                text(f"select {_COLS}, d.content, d.content as preview_source {_FROM} where d.id = :i"),  # noqa: S608
                {"i": document_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("not found")
    return _row_out(row, with_content=with_content)


async def for_run(conn: AsyncConnection, project_id: UUID, run_id: UUID) -> list[dict[str, Any]]:
    doc = await _by_run(conn, project_id, run_id)
    return [] if doc is None else [{k: v for k, v in doc.items() if k != "content"}]


async def list_documents(
    conn: AsyncConnection,
    *,
    project_id: UUID,
    workflow_id: UUID | None,
    q: str | None,
    limit: int,
    cursor: tuple[datetime, UUID] | None,
    viewer: UUID | None,
) -> list[dict[str, Any]]:
    """One project's documents, newest first (the caller has checked access to it). Only approved documents exist in the
    table, so nothing else can be listed. `viewer` leaves out documents of workflows assigned to other roles."""
    where = ["p.deleted_at is null", "d.project_id = :project", workflow_access.visible_sql("w")]
    args: dict[str, Any] = {"project": project_id, "n": limit, "viewer": viewer}
    if workflow_id is not None:
        where.append("d.workflow_id = :workflow")
        args["workflow"] = workflow_id
    if q and q.strip():
        where.append("(d.title ilike :q escape '\\' or w.name ilike :q escape '\\')")
        args["q"] = _like(q.strip())
    if cursor is not None:
        where.append("(d.approved_at, d.id) < (:ts, :cid)")
        args["ts"], args["cid"] = cursor
    rows = (
        (
            await conn.execute(
                text(  # noqa: S608
                    f"select {_COLS}, substr(d.content, 1, 1200) as preview_source {_FROM} where {' and '.join(where)} "
                    "order by d.approved_at desc, d.id desc limit :n"
                ),
                args,
            )
        )
        .mappings()
        .all()
    )
    return [_row_out(r, with_content=False) for r in rows]


async def rename(conn: AsyncConnection, *, actor: UUID, document_id: UUID, title: str, request_id: str | None) -> dict[str, Any]:
    """Gives a document another title. Refused when another document of the project has it; the content is not changed."""
    name = rules.clean_title(title)
    doc = (
        await conn.execute(text("select project_id, title from knowledge_documents where id = :i for update"), {"i": document_id})
    ).first()
    if doc is None:
        raise NotFoundError("not found")
    await project_guard.assert_writable(conn, doc.project_id, project_guard.CONTENT)
    if name == doc.title:
        return await get(conn, document_id)
    taken = (
        await conn.execute(
            text("select 1 from knowledge_documents where project_id = :p and lower(title) = lower(:t) and id <> :i"),
            {"p": doc.project_id, "t": name, "i": document_id},
        )
    ).first()
    if taken is not None:
        raise DuplicateTitleError(_DUPLICATE_TITLE)
    try:
        await conn.execute(
            text("update knowledge_documents set title = :t, updated_at = now() where id = :i"), {"t": name, "i": document_id}
        )
    except IntegrityError as exc:  # another save or rename took the title first: the unique index refused this one
        await conn.rollback()
        raise DuplicateTitleError(_DUPLICATE_TITLE) from exc
    await audit_service.record(
        conn,
        actor=actor,
        action="knowledge.rename",
        target_type="knowledge_document",
        target_id=str(document_id),
        project_id=doc.project_id,
        request_id=request_id,
    )
    await conn.commit()
    return await get(conn, document_id)


async def delete(conn: AsyncConnection, *, actor: UUID, document_id: UUID, request_id: str | None) -> None:
    doc = (
        await conn.execute(
            text("select project_id, run_id from knowledge_documents where id = :i for update"), {"i": document_id}
        )
    ).first()
    if doc is None:
        raise NotFoundError("not found")
    await project_guard.assert_writable(conn, doc.project_id, project_guard.CONTENT)
    await conn.execute(text("delete from knowledge_documents where id = :i"), {"i": document_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="knowledge.delete",
        target_type="knowledge_document",
        target_id=str(document_id),
        project_id=doc.project_id,
        request_id=request_id,
        details={"run_id": str(doc.run_id)},
    )
    await conn.commit()


async def workflow_of_document(conn: AsyncConnection, document_id: UUID) -> UUID:
    return (
        await conn.execute(text("select workflow_id from knowledge_documents where id = :i"), {"i": document_id})
    ).scalar_one()


async def approved_by(conn: AsyncConnection, document_id: UUID) -> UUID | None:
    return (await conn.execute(text("select approved_by from knowledge_documents where id = :i"), {"i": document_id})).scalar()
