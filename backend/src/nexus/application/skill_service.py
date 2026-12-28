"""Global skill library, internally managed immutable versions, and per-agent attachment / copies.

Versioning is internal (no public version API): creating a skill writes v1, and every content change (PATCH with `body` /
`frontmatter`, copy, duplicate) appends a new immutable version. Every version is written reviewed (reviewed_by = its author;
there is no manual review step) and becomes the skill's current version. History stays readable via list_versions/get_version.
Content is instructions only (no scripts, no tools).
"""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import agent_service, audit_service, project_guard
from nexus.core.errors import ConflictError, NotFoundError, PreconditionFailedError, ValidationFailedError
from nexus.domain.skills import STATUSES, body_sha256, validate_content, validate_metadata

SKILL_COLS = (
    "s.id, s.scope, s.project_id, s.owner_agent_id, s.source_skill_id, s.name, s.description, s.category, s.status, "
    "s.has_code, s.row_version, s.created_at, s.updated_at, cv.version as current_version"
)
_FROM = "from skills s left join skill_versions cv on cv.id = s.current_version_id"


async def get_skill(
    conn: AsyncConnection, skill_id: UUID, *, project_id: UUID | None = None, agent_id: UUID | None = None, lock: bool = False
) -> dict[str, Any]:
    """project_id None = library scope. Copies are visible only through their owning project + agent."""
    if project_id is None:
        scope_sql, params = "s.scope = 'library'", {}
    else:
        scope_sql = "s.scope = 'agent_copy' and s.project_id = :p and s.owner_agent_id = :a"
        params = {"p": project_id, "a": agent_id}
    stmt = text(
        f"select {SKILL_COLS} {_FROM} where s.id = :i and s.deleted_at is null and {scope_sql}"  # noqa: S608
        + (" for update of s" if lock else "")
    )
    r = (await conn.execute(stmt, {"i": skill_id, **params})).mappings().first()
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def list_skills(conn: AsyncConnection, limit: int, after, status: str | None, category: str | None):
    stmt = text(f"""select {SKILL_COLS} {_FROM} where s.scope = 'library' and s.deleted_at is null
        and (cast(:st as text) is null or s.status = :st) and (cast(:c as text) is null or s.category = :c)
        and (cast(:ts as timestamptz) is null or (s.created_at, s.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
        order by s.created_at, s.id limit :n""")  # noqa: S608
    rows = (
        (
            await conn.execute(
                stmt,
                {"st": status, "c": category, "ts": after[0] if after else None, "id": after[1] if after else None, "n": limit},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def _insert_version(
    conn: AsyncConnection,
    skill_id: UUID,
    actor: UUID,
    body: str,
    fm: dict[str, Any],
    *,
    provenance: str | None = None,
) -> tuple[UUID, int]:
    """Appends the next version, reviewed automatically (by its author) and made current. Callers hold the skill row lock
    (or created the skill in this transaction), which serialises version numbers."""
    version = (
        await conn.execute(text("select coalesce(max(version), 0) + 1 from skill_versions where skill_id = :s"), {"s": skill_id})
    ).scalar_one()
    vid = (
        await conn.execute(
            text("""
        insert into skill_versions (skill_id, version, body, body_sha256, frontmatter, provenance, created_by, reviewed,
                                    reviewed_by, reviewed_at)
        values (:s, :v, :b, :h, cast(:f as jsonb), :pv, :a, true, :a, now()) returning id"""),
            {
                "s": skill_id,
                "v": version,
                "b": body,
                "h": body_sha256(body),
                "f": json.dumps(fm),
                "pv": provenance,
                "a": actor,
            },
        )
    ).scalar_one()
    await conn.execute(text("update skills set current_version_id = :v where id = :s"), {"v": vid, "s": skill_id})
    return vid, version


async def create_skill(
    conn: AsyncConnection,
    *,
    actor: UUID,
    name: str,
    description: str,
    category: str | None,
    body: str,
    frontmatter: dict[str, Any] | None,
    request_id: str | None = None,
) -> UUID:
    validate_metadata(name, description, category)
    fm = validate_content(body, frontmatter)
    try:
        sid = (
            await conn.execute(
                text(
                    "insert into skills (scope, name, description, category, created_by, updated_by) "
                    "values ('library', :n, :d, :c, :a, :a) returning id"
                ),
                {"n": name.strip(), "d": description, "c": category, "a": actor},
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a library skill named '{name}' already exists") from None
    await _insert_version(conn, sid, actor, body, fm)
    await audit_service.record(
        conn,
        actor=actor,
        action="skill.create",
        target_type="skill",
        target_id=str(sid),
        request_id=request_id,
        details={"name": name},
    )
    await conn.commit()
    return sid


async def update_skill(
    conn: AsyncConnection,
    *,
    actor: UUID,
    skill_id: UUID,
    expected_version: int,
    changes: dict[str, Any],
    request_id: str | None = None,
) -> None:
    cur = await get_skill(conn, skill_id, lock=True)
    if cur["row_version"] != expected_version:
        raise PreconditionFailedError("skill was modified by someone else")
    if set(changes) - {"name", "description", "category", "status", "body", "frontmatter"}:
        raise ValidationFailedError("unsupported fields in update")
    content: dict[str, Any] = {k: changes.pop(k) for k in ("body", "frontmatter") if k in changes}
    merged = {**cur, **changes}
    validate_metadata(merged["name"], merged["description"], merged["category"])
    if merged["status"] not in STATUSES or (merged["status"] == "draft" and cur["status"] != "draft"):
        raise ValidationFailedError("status must be 'active' or 'inactive' (a skill cannot return to draft)")
    if merged["status"] == "active" and cur["current_version"] is None and not content:
        raise ConflictError("skill has no content version; it cannot be activated (skill.no_version)")
    try:
        await conn.execute(
            text(
                "update skills set name=:n, description=:d, category=:c, status=:s, updated_by=:a, "
                "row_version = row_version + 1 where id = :i"
            ),
            {
                "n": merged["name"].strip(),
                "d": merged["description"],
                "c": merged["category"],
                "s": merged["status"],
                "a": actor,
                "i": skill_id,
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("a library skill with that name already exists") from None
    version = await _new_content_version(conn, actor, skill_id, content, request_id=request_id) if content else None
    await audit_service.record(
        conn,
        actor=actor,
        action="skill.update",
        target_type="skill",
        target_id=str(skill_id),
        request_id=request_id,
        details={"fields": sorted([*changes, *content]), "version": version},
    )
    await conn.commit()


async def _new_content_version(
    conn: AsyncConnection, actor: UUID, skill_id: UUID, content: dict[str, Any], *, request_id: str | None = None
) -> int | None:
    """Appends a version for a content change; unchanged content creates none (returns None). An omitted body or frontmatter
    is carried over from the latest version. Carried-over C# metadata drops its semver string, so GET reports the new number."""
    latest = (
        await conn.execute(
            text("select body, frontmatter from skill_versions where skill_id = :s order by version desc limit 1"),
            {"s": skill_id},
        )
    ).first()
    new_body, new_fm = content.get("body"), content.get("frontmatter")
    if latest is not None and new_body in (None, latest[0]) and new_fm in (None, latest[1]):
        return None
    body = new_body if new_body is not None else (latest[0] if latest else "")
    fm = validate_content(body, new_fm if new_fm is not None else _without_csharp_version(latest[1] if latest else {}))
    _, version = await _insert_version(conn, skill_id, actor, body, fm)
    await audit_service.record(
        conn,
        actor=actor,
        action="skill.version_create",
        target_type="skill",
        target_id=str(skill_id),
        request_id=request_id,
        details={"version": version},
    )
    return version


def _without_csharp_version(frontmatter: Any) -> dict[str, Any]:
    fm = dict(frontmatter) if isinstance(frontmatter, dict) else {}
    meta = fm.get("metadata")
    cs = meta.get("csharp") if isinstance(meta, dict) else None
    if isinstance(meta, dict) and isinstance(cs, dict) and "version" in cs:
        fm["metadata"] = {**meta, "csharp": {k: v for k, v in cs.items() if k != "version"}}
    return fm


async def delete_skill(conn: AsyncConnection, *, actor: UUID, skill_id: UUID, request_id: str | None = None) -> None:
    await get_skill(conn, skill_id, lock=True)
    used = (
        await conn.execute(
            text("""select count(*) from agent_skills a join agents g on g.id = a.agent_id
        where a.skill_id = :s and g.deleted_at is null"""),
            {"s": skill_id},
        )
    ).scalar_one()
    copies = (
        await conn.execute(text("select count(*) from skills where source_skill_id = :s and deleted_at is null"), {"s": skill_id})
    ).scalar_one()
    if used or copies:
        raise ConflictError("skill is attached to agents or copied (skill.in_use); set it inactive instead")
    await conn.execute(text("update skills set deleted_at = now(), status = 'inactive' where id = :s"), {"s": skill_id})
    await audit_service.record(
        conn, actor=actor, action="skill.delete", target_type="skill", target_id=str(skill_id), request_id=request_id
    )
    await conn.commit()


# -- version history (internal: no public API) -----------------------------------------------------------------------------------
_VCOLS = "id, version, body_sha256, frontmatter, reviewed, reviewed_by, reviewed_at, provenance, created_by, created_at"


async def list_versions(
    conn: AsyncConnection, skill_id: UUID, *, project_id: UUID | None = None, agent_id: UUID | None = None
) -> list[dict[str, Any]]:
    await get_skill(conn, skill_id, project_id=project_id, agent_id=agent_id)
    rows = (
        (
            await conn.execute(
                text(f"select {_VCOLS} from skill_versions where skill_id = :s order by version desc"),  # noqa: S608
                {"s": skill_id},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def get_version(
    conn: AsyncConnection, skill_id: UUID, version: int, *, project_id: UUID | None = None, agent_id: UUID | None = None
) -> dict[str, Any]:
    await get_skill(conn, skill_id, project_id=project_id, agent_id=agent_id)
    r = (
        (
            await conn.execute(
                text(f"select {_VCOLS}, body from skill_versions where skill_id = :s and version = :v"),  # noqa: S608
                {"s": skill_id, "v": version},
            )
        )
        .mappings()
        .first()
    )
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


# -- agent attachment and copies ---------------------------------------------------------------------------------------
async def preload_snapshot(conn: AsyncConnection, agent_id: UUID) -> list[dict[str, str]]:
    """The agent's preload configuration as a run snapshot records it: each preloaded, currently eligible skill with the
    effective version. No content: versions are immutable, so the id is enough to read the same text again."""
    rows = (
        await conn.execute(
            text("""
        select s.id, s.name, s.description, v.id
        from agent_skills a
        join skills s on s.id = a.skill_id
        join skill_versions v on v.id = coalesce(a.pinned_version_id, s.current_version_id)
        where a.agent_id = :a and a.preload and s.status = 'active' and s.deleted_at is null
        order by a.position, s.name"""),
            {"a": agent_id},
        )
    ).all()
    return [{"skillId": str(r[0]), "name": r[1], "description": r[2], "versionId": str(r[3])} for r in rows]


async def list_agent_skills(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> list[dict[str, Any]]:
    await agent_service.get_agent(conn, project_id, agent_id)
    rows = (
        (
            await conn.execute(
                text("""
        select s.id as skill_id, s.scope, s.name, s.status, a.position, a.preload, a.pinned_version_id,
               v.version as effective_version,
               coalesce(v.reviewed, false) as effective_reviewed
        from agent_skills a join skills s on s.id = a.skill_id
        left join skill_versions v on v.id = coalesce(a.pinned_version_id, s.current_version_id)
        where a.agent_id = :a and a.project_id = :p and s.deleted_at is null order by a.position, s.name"""),
                {"a": agent_id, "p": project_id},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def attach_library_skill(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    agent_id: UUID,
    skill_id: UUID,
    pinned_version: int | None,
    preload: bool | None = None,  # None: keep the mapping's current setting (a new mapping is on demand)
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await agent_service.get_agent(conn, project_id, agent_id)
    skill = await get_skill(conn, skill_id)
    if skill["status"] != "active" or skill["current_version"] is None:
        raise NotFoundError("not found")  # inactive library skills (or ones without any version) are not attachable
    pinned = None
    if pinned_version is not None:
        pinned = (
            await conn.execute(
                text("select id from skill_versions where skill_id = :s and version = :v"),
                {"s": skill_id, "v": pinned_version},
            )
        ).scalar()
        if pinned is None:
            raise ValidationFailedError("pinnedVersion must be an existing version of this skill")
    await _upsert_mapping(conn, project_id, agent_id, skill_id, pinned, preload)
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.skill_attach",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"skill_id": str(skill_id), "pinned_version": pinned_version, "preload": preload},
    )
    await conn.commit()


async def set_skill_preload(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    agent_id: UUID,
    skill_id: UUID,
    preload: bool,
    request_id: str | None = None,
) -> None:
    """Changes only the preload flag of an existing attachment (library skill or the agent's own copy); the pin is kept."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await agent_service.get_agent(conn, project_id, agent_id)
    res = await conn.execute(
        text("update agent_skills set preload = :pl where agent_id = :a and skill_id = :s and project_id = :p"),
        {"pl": preload, "a": agent_id, "s": skill_id, "p": project_id},
    )
    if res.rowcount == 0:
        raise NotFoundError("not found")
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.skill_preload",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"skill_id": str(skill_id), "preload": preload},
    )
    await conn.commit()


async def _upsert_mapping(conn, project_id: UUID, agent_id: UUID, skill_id: UUID, pinned, preload: bool | None) -> None:
    await conn.execute(
        text("""
        insert into agent_skills (agent_id, skill_id, project_id, position, pinned_version_id, preload)
        values (:a, :s, :p, (select coalesce(max(position), -1) + 1 from agent_skills where agent_id = :a), :pv,
                coalesce(cast(:pl as boolean), false))
        on conflict (agent_id, skill_id) do update set pinned_version_id = excluded.pinned_version_id,
            preload = coalesce(cast(:pl as boolean), agent_skills.preload)"""),
        {"a": agent_id, "s": skill_id, "p": project_id, "pv": pinned, "pl": preload},
    )


async def detach_skill(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, agent_id: UUID, skill_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await agent_service.get_agent(conn, project_id, agent_id)
    res = await conn.execute(
        text("delete from agent_skills where agent_id = :a and skill_id = :s and project_id = :p"),
        {"a": agent_id, "s": skill_id, "p": project_id},
    )
    if res.rowcount == 0:
        raise NotFoundError("not found")
    await conn.execute(
        text(
            "update skills set deleted_at = now(), status = 'inactive' "
            "where id = :s and scope = 'agent_copy' and owner_agent_id = :a"
        ),
        {"s": skill_id, "a": agent_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.skill_detach",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"skill_id": str(skill_id)},
    )
    await conn.commit()


async def copy_to_agent(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    agent_id: UUID,
    source_skill_id: UUID,
    preload: bool | None = None,
    request_id: str | None = None,
) -> UUID:
    """Project-owned copy of the source's current version (same text, provenance recorded). Like every version, the copy's
    first version is reviewed automatically and is current immediately."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await agent_service.get_agent(conn, project_id, agent_id)
    await conn.execute(text("select 1 from agents where id = :a for update"), {"a": agent_id})  # serialises copies per agent
    src = await get_skill(conn, source_skill_id)
    if src["status"] != "active" or src["current_version"] is None:
        raise NotFoundError("not found")
    dup = (
        await conn.execute(
            text("select 1 from skills where owner_agent_id = :a and source_skill_id = :s and deleted_at is null"),
            {"a": agent_id, "s": source_skill_id},
        )
    ).first()
    if dup is not None:
        raise ConflictError("this skill is already copied to the agent")
    v = (
        await conn.execute(
            text("select body, frontmatter, version from skill_versions where skill_id = :s and version = :v"),
            {"s": source_skill_id, "v": src["current_version"]},
        )
    ).first()
    try:
        cid = (
            await conn.execute(
                text("""
            insert into skills (scope, project_id, owner_agent_id, source_skill_id, name, description, category, status,
                                created_by, updated_by)
            values ('agent_copy', :p, :a, :src, :n, :d, :c, 'active', :u, :u) returning id"""),
                {
                    "p": project_id,
                    "a": agent_id,
                    "src": source_skill_id,
                    "n": src["name"],
                    "d": src["description"],
                    "c": src["category"],
                    "u": actor,
                },
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("this skill is already copied to the agent") from None
    await _insert_version(conn, cid, actor, v[0], v[1], provenance=f"copied from skill {source_skill_id} v{v[2]}")
    await _upsert_mapping(conn, project_id, agent_id, cid, None, preload)
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.skill_copy",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"source_skill_id": str(source_skill_id), "copy_id": str(cid), "preload": preload},
    )
    await conn.commit()
    return cid


# -- duplicate / test / agent detail -------------------------------------------------------------------------------------
async def duplicate_skill(
    conn: AsyncConnection, *, actor: UUID, skill_id: UUID, name: str, request_id: str | None = None
) -> UUID:
    """New LIBRARY skill (draft) from the source's current version, else its latest. Its v1 is reviewed automatically (by the
    duplicating user) and current, like every other version."""
    validate_metadata(name, None, None)
    src = await get_skill(conn, skill_id)
    row = (
        await conn.execute(
            text("""select v.body, v.frontmatter, v.version from skill_versions v where v.skill_id = :s
                order by (v.version = :cur) desc, v.version desc limit 1"""),
            {"s": skill_id, "cur": src["current_version"] or -1},
        )
    ).first()
    if row is None:
        raise NotFoundError("not found")
    new_id = await create_skill(
        conn,
        actor=actor,
        name=name,
        description=src["description"],
        category=src["category"],
        body=row[0],
        frontmatter=row[1],
        request_id=request_id,
    )
    await conn.execute(
        text("update skill_versions set provenance = :p where skill_id = :s"),
        {"p": f"duplicated from skill {skill_id} v{row[2]}", "s": new_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="skill.duplicate",
        target_type="skill",
        target_id=str(new_id),
        request_id=request_id,
        details={"source_skill_id": str(skill_id), "source_version": row[2]},
    )
    await conn.commit()
    return new_id


def _issues(fn, *args) -> list[str]:
    try:
        fn(*args)
        return []
    except ValidationFailedError as e:
        return [p for p in e.detail.split("; ") if p]


async def check_skill(conn: AsyncConnection, skill_id: UUID, version: int | None = None) -> dict[str, Any]:
    """NON-executing validation of a stored version: metadata + content rules, and integrity (stored hash == recomputed)."""
    sk = await get_skill(conn, skill_id)
    v = version if version is not None else (sk["current_version"] or None)
    cols = "select version, body, body_sha256, frontmatter from skill_versions where skill_id = :s"
    stmt = text(cols + " and version = :v") if v is not None else text(cols + " order by version desc limit 1")
    row = (await conn.execute(stmt, {"s": skill_id, "v": v} if v is not None else {"s": skill_id})).first()
    if row is None:
        raise NotFoundError("not found")
    issues = _issues(validate_metadata, sk["name"], sk["description"], sk["category"]) + _issues(validate_content, row[1], row[3])
    intact = body_sha256(row[1]) == row[2]
    if not intact:
        issues.append("stored content hash does not match the content (integrity failure)")
    return {
        "valid": not issues,
        "issues": issues,
        "version": row[0],
        "bodySha256": row[2],
        "hashMatches": intact,
        "chars": len(row[1]),
    }


async def agent_skill_detail(conn: AsyncConnection, project_id: UUID, agent_id: UUID, skill_id: UUID) -> dict[str, Any]:
    """One skill as one agent sees it (copy or attached library skill), with the EFFECTIVE version's content."""
    mapped = next((r for r in await list_agent_skills(conn, project_id, agent_id) if r["skill_id"] == skill_id), None)
    if mapped is None:
        raise NotFoundError("not found")
    v = (
        await conn.execute(
            text(
                "select version, body, body_sha256, frontmatter, reviewed "
                "from skill_versions where skill_id = :s and version = :v"
            ),
            {"s": skill_id, "v": mapped["effective_version"]},
        )
    ).first()
    return {
        **mapped,
        "version": v[0] if v else None,
        "body": v[1] if v else None,
        "bodySha256": v[2] if v else None,
        "frontmatter": v[3] if v else None,
        "reviewed": bool(v[4]) if v else False,
    }
