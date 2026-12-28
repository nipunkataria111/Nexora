"""C#-parity skill creation (POST /api/v1/skills).

Source of truth: C# SkillController.Create + FileConfigCatalog.CreateAsync.

Storage mapping (no schema change, by decision):
* skills: id (UUID; C# id = "skill-" + hex, also kept in legacy_id), name, description, category, status (lower-case), has_code.
* skill_versions v1: normalised body + SHA-256, provenance. There is no manual review step: v1 is always written reviewed
  (reviewed_by = creator) and becomes the current version. The C# `Reviewed` form field is accepted but ignored.
* C#-only values with no Python column (semver version, free-form conflicts, ordered blob names, file names) live in the version's
  frontmatter under metadata.csharp. Frontmatter is never given to agents (see maf/skills.py).
* skill_files: one row per uploaded document (file_name = blob leaf, which is unique per version even for duplicate uploads).
"""

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service
from nexus.core.errors import ConflictError
from nexus.domain.skill_contract import body_hash, normalize_body, to_csharp_id, to_csharp_status


@dataclass(frozen=True)
class CreateSkillCommand:
    """Bound C# CreateSkillRequest (defaults already applied)."""

    body: str | None
    name: str
    conflicts: list[str | None] | None = None
    provenance: str | None = None
    version: str = "1.0.0"
    description: str = ""
    category: str = "General"
    status: str = "Draft"
    has_code: bool = False


@dataclass(frozen=True)
class StoredDocument:
    blob_name: str
    file_name: str
    content_type: str
    length: int
    sha256: str


async def create_skill(
    conn: AsyncConnection,
    *,
    actor: UUID,
    skill_id: UUID,
    cmd: CreateSkillCommand,
    documents: list[StoredDocument],
    request_id: str | None = None,
) -> dict[str, Any]:
    body = normalize_body(cmd.body or "")  # Body is optional: an absent body is stored as "" (column is NOT NULL)
    sha = body_hash(body)
    provenance = cmd.provenance if cmd.provenance is not None else "unspecified"
    conflicts = list(cmd.conflicts or [])
    blob_names = [d.blob_name for d in documents]
    meta = {
        "csharp": {
            "version": cmd.version,
            "conflicts": conflicts,
            "document": blob_names,
            "files": [d.file_name for d in documents],
        }
    }
    try:
        await conn.execute(
            text(
                "insert into skills (id, scope, name, description, category, status, has_code, created_by, updated_by, "
                "legacy_id) "
                "values (:i, 'library', :n, :d, :c, :s, :h, :a, :a, :l)"
            ),
            {
                "i": skill_id,
                "n": cmd.name.strip(),
                "d": cmd.description,
                "c": cmd.category,
                "s": cmd.status.lower(),
                "h": cmd.has_code,
                "a": actor,
                "l": to_csharp_id(skill_id),
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a library skill named '{cmd.name.strip()}' already exists") from None
    vid = (
        await conn.execute(
            text("""
        insert into skill_versions (skill_id, version, body, body_sha256, frontmatter, provenance, created_by, reviewed,
                                    reviewed_by, reviewed_at)
        values (:s, 1, :b, :h, cast(:f as jsonb), :pv, :a, true, :a, now()) returning id"""),
            {
                "s": skill_id,
                "b": body,
                "h": sha,
                "f": json.dumps({"metadata": meta}),
                "pv": provenance,
                "a": actor,
            },
        )
    ).scalar_one()
    for d in documents:
        await conn.execute(
            text(
                "insert into skill_files (skill_id, version_id, file_name, content_type, size_bytes, sha256, storage_uri) "
                "values (:s, :v, :n, :t, :z, :h, :u)"
            ),
            {
                "s": skill_id,
                "v": vid,
                "n": d.blob_name.rsplit("/", 1)[-1],
                "t": d.content_type,
                "z": d.length,
                "h": d.sha256,
                "u": d.blob_name,
            },
        )
    await conn.execute(text("update skills set current_version_id = :v where id = :s"), {"v": vid, "s": skill_id})
    await audit_service.record(
        conn,
        actor=actor,
        action="skill.create",
        target_type="skill",
        target_id=str(skill_id),
        request_id=request_id,
        details={"name": cmd.name.strip(), "documents": len(documents)},
    )
    updated_at = (await conn.execute(text("select updated_at from skills where id = :s"), {"s": skill_id})).scalar_one()
    await conn.commit()
    return {
        "id": to_csharp_id(skill_id),
        "version": cmd.version,
        "hash": sha,
        "body": body or None,
        "reviewed": True,
        "conflicts": conflicts,
        "provenance": provenance,
        "document": blob_names,
        "description": cmd.description,
        "category": cmd.category,
        "status": to_csharp_status(cmd.status.lower()),
        "updatedAt": updated_at,
        "hasCode": cmd.has_code,
        "name": cmd.name.strip(),
    }


# -- read model (GET /skills, GET /skills/{id}) ---------------------------------------------------------------------------
async def skill_responses(conn: AsyncConnection, skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """C# SkillResponse dicts for skill rows from skill_service.get_skill/list_skills (order kept).

    Like C#, which keeps one mutable skill, each skill is shown at its LATEST version (the last content written), so
    `reviewed` says whether that content has been reviewed. `body` is the stored skill.md content, or None when empty.
    """
    if not skills:
        return []
    versions = (
        (
            await conn.execute(
                text("""
        select distinct on (skill_id) id, skill_id, version, body, body_sha256, frontmatter, reviewed, provenance, conflicts
        from skill_versions where skill_id = any(:ids) order by skill_id, version desc"""),
                {"ids": [s["id"] for s in skills]},
            )
        )
        .mappings()
        .all()
    )
    latest = {v["skill_id"]: v for v in versions}
    files: dict[UUID, list[str]] = {}
    if versions:
        rows = await conn.execute(
            text("select version_id, storage_uri from skill_files where version_id = any(:v) order by version_id, file_name"),
            {"v": [v["id"] for v in versions]},
        )
        for r in rows:
            files.setdefault(r.version_id, []).append(r.storage_uri)
    return [_response(s, latest.get(s["id"]), files) for s in skills]


def _csharp_meta(frontmatter: Any) -> dict[str, Any]:
    meta = frontmatter.get("metadata") if isinstance(frontmatter, dict) else None
    cs = meta.get("csharp") if isinstance(meta, dict) else None
    return cs if isinstance(cs, dict) else {}


def _response(s: dict[str, Any], v: Any, files: dict[UUID, list[str]]) -> dict[str, Any]:
    meta = _csharp_meta(v["frontmatter"]) if v else {}
    if "conflicts" in meta:
        conflicts = meta["conflicts"]
    else:
        conflicts = [to_csharp_id(c) for c in (v["conflicts"] or [])] if v else []
    return {
        "id": to_csharp_id(s["id"]),
        "version": meta.get("version") or (f"{v['version']}.0.0" if v else "1.0.0"),
        "hash": v["body_sha256"] if v else "",
        "body": (v["body"] or None) if v else None,
        "reviewed": bool(v and v["reviewed"]),
        "conflicts": conflicts,
        "provenance": v["provenance"] if v else None,
        "document": meta["document"] if "document" in meta else (files.get(v["id"], []) if v else []),
        "description": s["description"] or "",
        "category": s["category"] or "General",
        "status": to_csharp_status(s["status"]),
        "updatedAt": s["updated_at"],
        "hasCode": s["has_code"],
        "name": s["name"],
    }
