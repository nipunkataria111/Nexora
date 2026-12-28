"""Project agents and their tool mapping. Every query carries project_id (other projects look like 'not found')."""

import json
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, config_service, integration_service, project_guard
from nexus.core.errors import ConflictError, DomainError, NotFoundError, PreconditionFailedError, ValidationFailedError
from nexus.domain.agent_defaults import default_limits
from nexus.domain.agents import effective_runtime, runtime_warnings, validate_agent
from nexus.domain.config_resolution import ModelInfo

COLS = (
    "id, project_id, name, description, instructions, llm_configuration_id, model_id, status, temperature, "
    "max_output_tokens, max_tokens, max_cost, max_turns, max_tool_calls, context_tokens, "
    "generation_options, row_version, created_at, updated_at, model_context_tokens"
)
EDITABLE = (
    "name",
    "description",
    "instructions",
    "llm_configuration_id",
    "model_id",
    "status",
    "temperature",
    "max_output_tokens",
    "max_tokens",
    "max_cost",
    "max_turns",
    "max_tool_calls",
    "context_tokens",
    "generation_options",
)


async def get_agent(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> dict[str, Any]:
    stmt = text(f"select {COLS} from agents where id = :i and project_id = :p and deleted_at is null")  # noqa: S608
    r = (await conn.execute(stmt, {"i": agent_id, "p": project_id})).mappings().first()
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def list_agents(conn: AsyncConnection, project_id: UUID, limit: int, after, status: str | None):
    stmt = text(f"""select {COLS} from agents where project_id = :p and deleted_at is null
        and (cast(:s as text) is null or status = :s)
        and (cast(:ts as timestamptz) is null or (created_at, id) > (cast(:ts as timestamptz), cast(:id as uuid)))
        order by created_at, id limit :n""")  # noqa: S608
    rows = (
        (
            await conn.execute(
                stmt,
                {"p": project_id, "s": status, "ts": after[0] if after else None, "id": after[1] if after else None, "n": limit},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


# (llm configuration id, model id) -> the model's discovered context capacity
Discover = Callable[[UUID, str], Awaitable[int | None]]


async def _model_info(conn: AsyncConnection, f: dict[str, Any]) -> ModelInfo | None:
    if not (f.get("llm_configuration_id") and f.get("model_id")):
        return None
    return await config_service.load_model_info(conn, str(f["llm_configuration_id"]), f.get("model_context_tokens"))


async def _discover(discover: Discover, f: dict[str, Any]) -> int | None:
    """None when the provider does not report a capacity or cannot be asked. A model it does not offer is refused."""
    try:
        return await discover(f["llm_configuration_id"], f["model_id"])
    except ValidationFailedError:
        raise
    except NotFoundError:
        raise ValidationFailedError("the selected LLM configuration does not exist") from None
    except DomainError:
        return None


def _require_budget(f: dict[str, Any]) -> None:
    if f["status"] == "active" and f["model_context_tokens"] is None and f.get("context_tokens") is None:
        raise ValidationFailedError(
            "contextTokens is required: the model's context capacity could not be discovered from the provider"
        )


async def _validate(conn: AsyncConnection, project_id: UUID, f: dict[str, Any]) -> None:
    ceilings = await config_service.load_ceilings(conn)
    project = await config_service.load_project_layer(conn, project_id)
    validate_agent(f, ceilings=ceilings, project=project, model=await _model_info(conn, f))


async def runtime_view(conn: AsyncConnection, row: dict[str, Any]) -> dict[str, Any]:
    """The agent's effective runtime configuration and non-blocking warnings, for the editor."""
    model = await _model_info(conn, row)
    return {"runtime": effective_runtime(row, model), "warnings": runtime_warnings(row, model)}


async def create_agent(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    fields: dict[str, Any],
    discover: Discover,
    defaults: dict[str, Any],
    request_id: str | None = None,
) -> UUID:
    """Every limit the caller leaves out gets its default (domain/agent_defaults), whichever client creates the agent."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    f = {k: fields.get(k) for k in EDITABLE}
    f["status"] = f["status"] or "active"
    f["generation_options"] = f["generation_options"] or {}
    f["model_context_tokens"] = None
    if f["llm_configuration_id"] and f["model_id"]:
        f["model_context_tokens"] = await _discover(discover, f)
        _require_budget(f)
        if f["context_tokens"] is None:
            f["context_tokens"] = f["model_context_tokens"]
    ceilings = await config_service.load_ceilings(conn)
    project = await config_service.load_project_layer(conn, project_id)
    for k, v in default_limits(defaults, ceilings, project, f["context_tokens"]).items():
        if f[k] is None:
            f[k] = v
    await _validate(conn, project_id, f)
    try:
        agent_id = (
            await conn.execute(
                text("""
            insert into agents (project_id, name, description, instructions, llm_configuration_id, model_id, status, temperature,
                max_output_tokens, max_tokens, max_cost, max_turns, max_tool_calls, context_tokens, generation_options,
                model_context_tokens, created_by, updated_by)
            values (:p, :name, coalesce(:description, ''), coalesce(:instructions, ''), :llm_configuration_id, :model_id, :status,
                :temperature, :max_output_tokens, :max_tokens, :max_cost, :max_turns, :max_tool_calls, :context_tokens,
                cast(:opts as jsonb), :model_context_tokens, :a, :a) returning id"""),
                {
                    **{k: v for k, v in f.items() if k != "generation_options"},
                    "p": project_id,
                    "a": actor,
                    "opts": json.dumps(f["generation_options"]),
                },
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"an agent named '{f['name']}' already exists in this project") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.create",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"name": f["name"]},
    )
    await conn.commit()
    return agent_id


async def update_agent(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    agent_id: UUID,
    expected_version: int,
    changes: dict[str, Any],
    discover: Discover,
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    cur = await get_agent(conn, project_id, agent_id)
    if cur["row_version"] != expected_version:
        raise PreconditionFailedError("agent was modified by someone else")
    if set(changes) - set(EDITABLE):
        raise ValidationFailedError("unsupported fields in update")
    merged = {**cur, **changes}
    model_changed = (str(merged["llm_configuration_id"]), merged["model_id"]) != (
        str(cur["llm_configuration_id"]),
        cur["model_id"],
    )
    if not (merged["llm_configuration_id"] and merged["model_id"]):
        merged["model_context_tokens"] = None
    elif model_changed:
        merged["model_context_tokens"] = await _discover(discover, merged)
        if "context_tokens" not in changes:  # a new model brings its own capacity as the budget
            merged["context_tokens"] = merged["model_context_tokens"]
        _require_budget(merged)
    elif "context_tokens" in changes or cur["model_context_tokens"] is None:
        # Re-check an unchanged model while the budget is edited; an unreachable provider keeps what was known.
        try:
            merged["model_context_tokens"] = await _discover(discover, merged) or cur["model_context_tokens"]
        except ValidationFailedError:  # no longer offered: the agent keeps its model
            pass
    await _validate(conn, project_id, merged)
    try:
        res = await conn.execute(
            text("""
            update agents set name=:name, description=:description, instructions=:instructions,
                llm_configuration_id=:llm_configuration_id, model_id=:model_id, status=:status, temperature=:temperature,
                max_output_tokens=:max_output_tokens, max_tokens=:max_tokens, max_cost=:max_cost, max_turns=:max_turns,
                max_tool_calls=:max_tool_calls, context_tokens=:context_tokens, generation_options=cast(:opts as jsonb),
                model_context_tokens=:model_context_tokens,
                row_version = row_version + 1,
                updated_by=:a
            where id=:i and project_id=:p and row_version=:v and deleted_at is null"""),
            {
                **{k: merged[k] for k in EDITABLE if k != "generation_options"},
                "model_context_tokens": merged["model_context_tokens"],
                "opts": json.dumps(merged["generation_options"] or {}),
                "a": actor,
                "i": agent_id,
                "p": project_id,
                "v": expected_version,
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("an agent with that name already exists in this project") from None
    if res.rowcount != 1:
        raise PreconditionFailedError("agent was modified by someone else")
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.update",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"fields": sorted(changes)},
    )
    await conn.commit()


async def delete_agent(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, agent_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await get_agent(conn, project_id, agent_id)
    used = (
        await conn.execute(
            text(
                "select count(*) from workflow_steps s join workflows w on w.id = s.workflow_id "
                "where s.agent_id = :a and w.deleted_at is null"
            ),
            {"a": agent_id},
        )
    ).scalar_one()
    if used:
        raise ConflictError("agent is used by workflow steps (agent.in_use)")
    await conn.execute(text("delete from agent_tools where agent_id = :a and project_id = :p"), {"a": agent_id, "p": project_id})
    await conn.execute(
        text("update agents set deleted_at = now(), status = 'inactive' where id = :a and project_id = :p"),
        {"a": agent_id, "p": project_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.delete",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()


# -- tool mapping --------------------------------------------------------------------------------------------------------
async def list_agent_tools(conn: AsyncConnection, project_id: UUID, agent_id: UUID) -> list[UUID]:
    await get_agent(conn, project_id, agent_id)
    rows = await conn.execute(
        text(
            "select at.tool_id from agent_tools at join tools t on t.id = at.tool_id "
            "where at.agent_id = :a and at.project_id = :p and t.deleted_at is null order by t.name"
        ),
        {"a": agent_id, "p": project_id},
    )
    return [r[0] for r in rows]


async def add_tool(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, agent_id: UUID, tool_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await get_agent(conn, project_id, agent_id)
    ok = (
        await conn.execute(
            text("select 1 from tools where id = :t and project_id = :p and deleted_at is null"), {"t": tool_id, "p": project_id}
        )
    ).first()
    if ok is None:
        raise NotFoundError("not found")
    if tool_id not in await list_agent_tools(conn, project_id, agent_id):
        await integration_service.require_assignable(conn, project_id, tool_id)
    await conn.execute(
        text("insert into agent_tools (agent_id, tool_id, project_id) values (:a, :t, :p) on conflict do nothing"),
        {"a": agent_id, "t": tool_id, "p": project_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.tool_add",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"tool_id": str(tool_id)},
    )
    await conn.commit()


async def remove_tool(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, agent_id: UUID, tool_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await get_agent(conn, project_id, agent_id)
    res = await conn.execute(
        text("delete from agent_tools where agent_id = :a and tool_id = :t and project_id = :p"),
        {"a": agent_id, "t": tool_id, "p": project_id},
    )
    if res.rowcount == 0:
        raise NotFoundError("not found")
    await audit_service.record(
        conn,
        actor=actor,
        action="agent.tool_remove",
        target_type="agent",
        target_id=str(agent_id),
        project_id=project_id,
        request_id=request_id,
        details={"tool_id": str(tool_id)},
    )
    await conn.commit()
