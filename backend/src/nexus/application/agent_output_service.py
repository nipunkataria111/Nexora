"""Original agent outputs (append-only versions) and their handoff metadata. Every statement is scoped to one run of one
project, so a reference from another execution finds nothing."""

import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def add_version(
    c: AsyncConnection,
    *,
    run_id: UUID,
    project_id: UUID,
    workflow_id: UUID,
    output_id: UUID,
    step_key: str,
    agent_id: UUID,
    run_attempt: int,
    content: str,
    content_hash: str,
) -> UUID:
    """The version holding `content`: the latest one when it is identical (a step replayed from a checkpoint), else a new one."""
    latest = (
        await c.execute(
            text(
                "select id, version, content_hash from agent_output_versions where project_id = :p and run_id = :r "
                "and output_id = :o order by version desc limit 1"
            ),
            {"p": project_id, "r": run_id, "o": output_id},
        )
    ).first()
    if latest is not None and latest.content_hash == content_hash:
        return latest.id
    return (
        await c.execute(
            text(
                "insert into agent_output_versions (project_id, run_id, workflow_id, output_id, version, step_key, agent_id, "
                "run_attempt, content, content_hash) values (:p, :r, :w, :o, :v, :k, :a, :n, :content, :h) returning id"
            ),
            {
                "p": project_id,
                "r": run_id,
                "w": workflow_id,
                "o": output_id,
                "v": 1 if latest is None else latest.version + 1,
                "k": step_key,
                "a": agent_id,
                "n": run_attempt,
                "content": content,
                "h": content_hash,
            },
        )
    ).scalar_one()


async def add_handoff(
    c: AsyncConnection, run_id: UUID, project_id: UUID, output_version_id: UUID, metadata: Mapping[str, Any]
) -> UUID:
    """One handoff per output version and schema version; asking again returns the existing one."""
    key = {"p": project_id, "r": run_id, "v": output_version_id, "s": metadata["schema_version"]}
    await c.execute(
        text(
            "insert into agent_handoffs (project_id, run_id, output_version_id, schema_version, content_type, size_chars, "
            "estimated_tokens, preview, is_truncated) values (:p, :r, :v, :s, :content_type, :size_chars, :estimated_tokens, "
            ":preview, :is_truncated) on conflict (output_version_id, schema_version) do nothing"
        ),
        {**key, **{k: metadata[k] for k in ("content_type", "size_chars", "estimated_tokens", "preview", "is_truncated")}},
    )
    return (
        await c.execute(
            text(
                "select id from agent_handoffs where project_id = :p and run_id = :r and output_version_id = :v "
                "and schema_version = :s"
            ),
            key,
        )
    ).scalar_one()


async def versions_without_handoff(
    c: AsyncConnection, run_id: UUID, project_id: UUID, version_ids: Sequence[UUID], schema_version: int
) -> list[tuple[UUID, str]]:
    rows = await c.execute(
        text(
            "select v.id, v.content from agent_output_versions v where v.project_id = :p and v.run_id = :r and v.id = any(:ids) "
            "and not exists (select 1 from agent_handoffs h where h.output_version_id = v.id and h.schema_version = :s)"
        ),
        {"p": project_id, "r": run_id, "ids": list(version_ids), "s": schema_version},
    )
    return [(r.id, r.content) for r in rows]


async def handoffs(
    c: AsyncConnection, run_id: UUID, project_id: UUID, version_ids: Sequence[UUID], schema_version: int
) -> list[dict[str, Any]]:
    """Envelopes in `version_ids` order. The original is read by `output_version_id`, never from here."""
    rows = await c.execute(
        text(
            "select h.id as handoff_id, h.schema_version, h.content_type, h.size_chars, h.estimated_tokens, h.preview, "
            "h.is_truncated, h.created_at, v.id as version_id, v.output_id, v.version, v.workflow_id, v.run_id, v.step_key, "
            "v.agent_id, v.content_hash from agent_handoffs h join agent_output_versions v on v.id = h.output_version_id "
            "where h.project_id = :p and h.run_id = :r and h.output_version_id = any(:ids) and h.schema_version = :s"
        ),
        {"p": project_id, "r": run_id, "ids": list(version_ids), "s": schema_version},
    )
    by_version = {r.version_id: r for r in rows}
    return [_envelope(by_version[i]) for i in version_ids if i in by_version]


async def original_versions(c: AsyncConnection, run_id: UUID, project_id: UUID, version_ids: Sequence[UUID]) -> list[Any]:
    rows = await c.execute(
        text(
            "select id, output_id, version, step_key, agent_id, content, content_hash from agent_output_versions "
            "where project_id = :p and run_id = :r and id = any(:ids)"
        ),
        {"p": project_id, "r": run_id, "ids": list(version_ids)},
    )
    return list(rows)


async def cached_selection(
    c: AsyncConnection, run_id: UUID, project_id: UUID, output_version_id: UUID, cache_key: str
) -> dict[str, Any] | None:
    row = (
        await c.execute(
            text(
                "select status, selection from agent_context_handoffs where project_id = :p and run_id = :r "
                "and output_version_id = :v and cache_key = :k"
            ),
            {"p": project_id, "r": run_id, "v": output_version_id, "k": cache_key},
        )
    ).first()
    return None if row is None else {"status": row.status, "selection": row.selection}


async def keep_selection(
    c: AsyncConnection,
    run_id: UUID,
    project_id: UUID,
    output_version_id: UUID,
    cache_key: str,
    step_key: str,
    status: str,
    selection: Mapping[str, Any],
    metrics: Mapping[str, Any],
) -> None:
    await c.execute(
        text(
            "insert into agent_context_handoffs (project_id, run_id, output_version_id, cache_key, consumer_step_key, status, "
            "selection, metrics) values (:p, :r, :v, :k, :s, :st, cast(:sel as jsonb), cast(:m as jsonb)) "
            "on conflict (output_version_id, cache_key) do nothing"
        ),
        {
            "p": project_id,
            "r": run_id,
            "v": output_version_id,
            "k": cache_key,
            "s": step_key,
            "st": status,
            "sel": json.dumps(selection),
            "m": json.dumps(metrics),
        },
    )


def _envelope(r: Any) -> dict[str, Any]:
    return {
        "handoff_id": str(r.handoff_id),
        "schema_version": r.schema_version,
        "workflow_id": str(r.workflow_id),
        "workflow_execution_id": str(r.run_id),
        "source_step_id": r.step_key,
        "source_agent_id": str(r.agent_id),
        "output": {
            "output_id": str(r.output_id),
            "output_version_id": str(r.version_id),
            "version": r.version,
            "content_type": r.content_type,
            "content_hash": r.content_hash,
            "original_size_chars": r.size_chars,
            "estimated_tokens": r.estimated_tokens,
            "preview": r.preview,
            "is_truncated": r.is_truncated,
            "original_output_available": True,  # the foreign key: a handoff cannot outlive its original
        },
        "created_at": r.created_at.isoformat(),
    }
