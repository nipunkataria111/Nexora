"""Workflow drafts, validation, immutable published versions, lifecycle.

The draft graph lives in workflow_steps / workflow_step_agents / workflow_edges and is replaced as a whole (PUT) under optimistic
concurrency. Publishing snapshots the validated draft into an immutable workflow_versions row.
Runs execute versions, never drafts.
"""

import json
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, config_service, phase_service, project_guard, workflow_access
from nexus.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionRequiredError,
    PreconditionFailedError,
    ValidationFailedError,
)
from nexus.domain.config_resolution import ConfigResolutionError
from nexus.domain.runs import TERMINAL_STATUSES
from nexus.domain.workflow_types import LOOP_CEILING, ORCHESTRATION_CEILING, ORCHESTRATION_TYPES, role_agent_ids
from nexus.domain.workflows import (
    AgentRef,
    Issue,
    ToolRef,
    WorkflowInvalidError,
    definition_sha256,
    validate_definition,
)

ACTIVE_RUN_STATUSES = ("pending", "queued", "running", "awaiting_approval", "awaiting_input", "cancelling")
COLS = (
    "id, project_id, workflow_type_id, name, description, status, entry_step_key, budget, input_definitions, draft_revision, "
    "published_version_id, row_version, created_at, updated_at, role_restricted"
)


async def lookups(conn: AsyncConnection, project_id: UUID) -> tuple[dict[str, AgentRef], dict[str, ToolRef]]:
    agents = {
        str(r[0]): AgentRef(r[1] == "active")
        for r in (
            await conn.execute(
                text("select id, status from agents where project_id = :p and deleted_at is null"), {"p": project_id}
            )
        ).all()
    }
    tools = {
        str(r[0]): ToolRef(r[1], r[2] == "rest")  # workflow tool STEPS run REST tools only
        for r in (
            await conn.execute(
                text("select id, enabled, kind from tools where project_id = :p and deleted_at is null"), {"p": project_id}
            )
        ).all()
    }
    return agents, tools


async def _ceilings(conn: AsyncConnection) -> dict[str, Any]:
    c = await config_service.load_ceilings(conn)
    return {
        "maxTokens": c.max_run_tokens,
        "maxCost": c.max_run_cost,
        "maxTurns": c.max_turns,
        "maxToolCalls": c.max_tool_calls,
        ORCHESTRATION_CEILING: c.max_orchestration_rounds,
        LOOP_CEILING: c.max_loop_iterations,
    }


async def _with_model_resolution(
    conn: AsyncConnection, project_id: UUID, agents: dict[str, AgentRef], definition: dict[str, Any]
) -> dict[str, AgentRef]:
    """Marks the orchestration agents whose model configuration does not resolve (resolved like a run resolves it)."""
    steps = definition.get("steps") if isinstance(definition.get("steps"), list) else []
    for aid in {a for s in steps if isinstance(s, dict) for a in role_agent_ids(s)}:
        ref = agents.get(aid)
        if ref is None or not ref.active:
            continue
        try:
            await config_service.resolve_agent_config(conn, project_id, UUID(aid))
        except ConfigResolutionError as e:  # say why: e.g. a missing system ceiling or context budget
            codes = sorted({i.code for i in e.issues})
            agents[aid] = replace(ref, resolves=False, config_error=", ".join(codes))
        except (NotFoundError, ValueError):
            agents[aid] = replace(ref, resolves=False)
    return agents


async def check(conn: AsyncConnection, project_id: UUID, definition: dict[str, Any]) -> list[Issue]:
    """What refuses saving or publishing."""
    agents, tools = await lookups(conn, project_id)
    agents = await _with_model_resolution(conn, project_id, agents, definition)
    return validate_definition(definition, agents=agents, tools=tools, ceilings=await _ceilings(conn))


async def get_workflow(conn: AsyncConnection, project_id: UUID, workflow_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    stmt = text(
        f"select {COLS} from workflows where id = :i and project_id = :p and deleted_at is null"  # noqa: S608
        + (" for update" if lock else "")
    )
    r = (await conn.execute(stmt, {"i": workflow_id, "p": project_id})).mappings().first()
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def load_definition(conn: AsyncConnection, wf: dict[str, Any]) -> dict[str, Any]:
    """Reassemble the draft graph into the camelCase definition shape."""
    wid = wf["id"]
    steps = (
        await conn.execute(
            text(
                "select id, step_key, type, agent_id, tool_id, reads, writes, question, options, config from workflow_steps "
                "where workflow_id = :w order by position"
            ),
            {"w": wid},
        )
    ).all()
    par: dict[UUID, list[str]] = {}
    for sid, aid in (
        await conn.execute(
            text(
                "select step_id, agent_id from workflow_step_agents where step_id in "
                "(select id from workflow_steps where workflow_id = :w) order by position"
            ),
            {"w": wid},
        )
    ).all():
        par.setdefault(sid, []).append(str(aid))
    key_of = {s[0]: s[1] for s in steps}
    edges = (
        await conn.execute(
            text(
                "select from_step_id, to_step_id, label, is_default, max_iterations from workflow_edges where workflow_id = :w "
                "order by position"
            ),
            {"w": wid},
        )
    ).all()
    out_steps = []
    for sid, key, typ, aid, tid, reads, writes, question, options, config in steps:
        s: dict[str, Any] = {"key": key, "type": typ, "reads": list(reads), "writes": list(writes)}
        if aid:
            s["agentId"] = str(aid)
        if tid:
            s["toolId"] = str(tid)
        if typ in ORCHESTRATION_TYPES:
            s.update(_orchestration_from_storage(par.get(sid) or [], config or {}))
        elif par.get(sid):
            s["parallelAgentIds"] = par[sid]
        if question is not None:
            s["question"] = question
        if options is not None:
            s["options"] = options
        out_steps.append(s)
    out_edges = []
    for f, t, label, default, max_iterations in edges:
        e: dict[str, Any] = {"from": key_of[f], "to": key_of[t]}
        if label:
            e["when"] = label
        if default:
            e["default"] = True
        if max_iterations is not None:
            e["maxIterations"] = max_iterations
        out_edges.append(e)
    d: dict[str, Any] = {
        "entryStepKey": wf["entry_step_key"],
        "inputDefinitions": wf["input_definitions"] or {},
        "steps": out_steps,
        "edges": out_edges,
    }
    if wf["budget"]:
        d["budget"] = wf["budget"]
    return d


_RESPONSIBILITIES = "responsibilities"


def _orchestration_to_storage(s: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """An orchestration step's participants (kept in workflow_step_agents, with their foreign keys) and the rest of its
    settings (workflow_steps.config). Responsibilities are keyed by agent id so the participant rows stay plain."""
    parts = [p for p in s.get("participants") or [] if isinstance(p, dict)]
    config = {k: v for k, v in s.items() if k not in _STEP_COLUMNS and k != "participants"}
    resp = {str(p["agentId"]): p["responsibility"] for p in parts if p.get("responsibility")}
    if resp:
        config[_RESPONSIBILITIES] = resp
    return [str(p["agentId"]) for p in parts], config


def _orchestration_from_storage(agent_ids: list[str], config: dict[str, Any]) -> dict[str, Any]:
    resp = config.get(_RESPONSIBILITIES) or {}
    out = {k: v for k, v in config.items() if k != _RESPONSIBILITIES}
    out["participants"] = [{"agentId": a, **({"responsibility": resp[a]} if resp.get(a) else {})} for a in agent_ids]
    return out


_STEP_COLUMNS = frozenset({"key", "type", "agentId", "toolId", "parallelAgentIds", "reads", "writes", "question", "options"})


async def _write_graph(conn: AsyncConnection, project_id: UUID, workflow_id: UUID, d: dict[str, Any]) -> None:
    await conn.execute(text("delete from workflow_edges where workflow_id = :w"), {"w": workflow_id})
    await conn.execute(
        text("delete from workflow_step_agents where step_id in (select id from workflow_steps where workflow_id = :w)"),
        {"w": workflow_id},
    )
    await conn.execute(text("delete from workflow_steps where workflow_id = :w"), {"w": workflow_id})
    ids: dict[str, UUID] = {}
    for pos, s in enumerate(d["steps"]):
        orchestrated = s["type"] in ORCHESTRATION_TYPES
        agent_rows, config = _orchestration_to_storage(s) if orchestrated else (s.get("parallelAgentIds") or [], None)
        sid = (
            await conn.execute(
                text("""
            insert into workflow_steps (workflow_id, project_id, step_key, type, agent_id, tool_id, reads, writes, position,
                question, options, config)
            values (:w, :p, :k, :t, :a, :tl, :r, :wr, :pos, :q, cast(:o as jsonb), cast(:c as jsonb)) returning id"""),
                {
                    "w": workflow_id,
                    "p": project_id,
                    "k": s["key"],
                    "t": s["type"],
                    "a": s.get("agentId"),
                    "tl": s.get("toolId"),
                    "r": s.get("reads") or [],
                    "wr": s.get("writes") or [],
                    "pos": pos,
                    "q": s.get("question"),
                    "o": json.dumps(s["options"]) if s.get("options") is not None else None,
                    "c": json.dumps(config) if config is not None else None,
                },
            )
        ).scalar_one()
        ids[s["key"]] = sid
        for j, aid in enumerate(agent_rows):
            await conn.execute(
                text("insert into workflow_step_agents (step_id, agent_id, project_id, position) values (:s, :a, :p, :j)"),
                {"s": sid, "a": aid, "p": project_id, "j": j},
            )
    for pos, e in enumerate(d["edges"]):
        await conn.execute(
            text(
                "insert into workflow_edges (workflow_id, from_step_id, to_step_id, label, is_default, max_iterations, position) "
                "values (:w, :f, :t, :l, :d, :mi, :pos)"
            ),
            {
                "w": workflow_id,
                "f": ids[e["from"]],
                "t": ids[e["to"]],
                "l": e.get("when"),
                "d": bool(e.get("default")),
                "mi": e.get("maxIterations"),
                "pos": pos,
            },
        )


async def _check_type(conn: AsyncConnection, type_id: UUID | None) -> None:
    if type_id is None:
        return
    known = (await conn.execute(text("select 1 from workflow_types where id = :i"), {"i": type_id})).first()
    if known is None:
        raise ValidationFailedError("workflowTypeId does not reference a known workflow type")


async def _open_phase(conn: AsyncConnection, project_id: UUID, phase_id: UUID, actor: UUID, viewer: UUID | None) -> bool:
    """Checks `phase_id` is a phase of this project the actor may put a workflow into; returns whether it is role-restricted."""
    row = (
        await conn.execute(
            text("select role_restricted from project_phases where id = :i and project_id = :p"), {"i": phase_id, "p": project_id}
        )
    ).first()
    if row is None:
        raise ValidationFailedError("phaseId: choose one of this project's phases")
    restricted = bool(row[0])
    if restricted and viewer is not None:
        holds = (
            await conn.execute(
                text(
                    """select 1 from project_phase_roles pr join project_member_roles mr on mr.role_id = pr.role_id
                       join project_memberships pm on pm.id = mr.membership_id
                       where pr.phase_id = :i and pm.project_id = :p and pm.user_id = :u and pm.status = 'active' limit 1"""
                ),
                {"i": phase_id, "p": project_id, "u": actor},
            )
        ).first()
        if holds is None:
            raise ValidationFailedError("phaseId: you do not hold a role of this phase, so you cannot add workflows to it")
    return restricted


async def _bind_to_phase(conn: AsyncConnection, project_id: UUID, phase_id: UUID, workflow_id: UUID, actor: UUID) -> None:
    """Puts the workflow last in the phase."""
    await conn.execute(
        text(
            """insert into project_phase_workflows (project_id, phase_id, workflow_id, position, created_by)
               values (:p, :i, :w,
                       coalesce((select max(position) from project_phase_workflows where phase_id = :i), 0) + 1, :a)"""
        ),
        {"p": project_id, "i": phase_id, "w": workflow_id, "a": actor},
    )
    await conn.execute(
        text(
            "update project_phases set updated_by = :a, updated_at = now(), row_version = row_version + 1 "
            "where project_id = :p and id = :i"
        ),
        {"a": actor, "p": project_id, "i": phase_id},
    )


async def create_workflow(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    name: str,
    description: str,
    workflow_type_id: UUID | None,
    definition: dict[str, Any],
    phase_id: UUID,
    viewer: UUID | None,  # None: the actor sees every workflow of the project
    request_id: str | None = None,
) -> UUID:
    """Creates the workflow inside `phase_id`: it is seen by the roles of that phase."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await _check_type(conn, workflow_type_id)
    issues = await check(conn, project_id, definition)
    if issues:
        raise WorkflowInvalidError(issues)
    await phase_service.lock_plan(conn, project_id)
    restricted = await _open_phase(conn, project_id, phase_id, actor, viewer)
    try:
        wid = (
            await conn.execute(
                text("""
            insert into workflows (project_id, workflow_type_id, name, description, entry_step_key, budget, input_definitions,
                                   role_restricted, created_by, updated_by)
            values (:p, :t, :n, :d, :e, cast(:b as jsonb), cast(:i as jsonb), :r, :a, :a) returning id"""),
                {
                    "p": project_id,
                    "t": workflow_type_id,
                    "n": name.strip(),
                    "d": description,
                    "e": definition["entryStepKey"],
                    "b": json.dumps(definition["budget"]) if definition.get("budget") else None,
                    "i": json.dumps(definition.get("inputDefinitions") or {}),
                    "r": restricted,  # a workflow that ever leaves its phase stays closed, never open to everyone
                    "a": actor,
                },
            )
        ).scalar_one()
    except IntegrityError:
        await conn.rollback()
        raise ConflictError(f"a workflow named '{name}' already exists in this project") from None
    await _write_graph(conn, project_id, wid, definition)
    await _bind_to_phase(conn, project_id, phase_id, wid, actor)
    await audit_service.record(
        conn,
        actor=actor,
        action="workflow.create",
        target_type="workflow",
        target_id=str(wid),
        project_id=project_id,
        request_id=request_id,
        details={"name": name, "phase_id": str(phase_id)},
    )
    await conn.commit()
    return wid


async def replace_workflow(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    workflow_id: UUID,
    expected_version: int,
    name: str,
    description: str,
    workflow_type_id: UUID | None,
    definition: dict[str, Any],
    role_ids: list[UUID] | None,  # None: leave the assignment as it is
    viewer: UUID | None,  # None: the actor sees every workflow of the project
    request_id: str | None = None,
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    cur = await get_workflow(conn, project_id, workflow_id, lock=True)
    if cur["row_version"] != expected_version:
        raise PreconditionFailedError("workflow was modified by someone else")
    if role_ids is not None and (await workflow_access.phase_of(conn, [workflow_id])).get(workflow_id):
        raise ValidationFailedError("assignedRoleIds: a workflow in a phase takes the phase's roles, change them there")
    if role_ids is not None and not role_ids and cur["role_restricted"] and viewer is not None:
        raise PermissionRequiredError("only someone who sees every workflow can open an assigned workflow to everyone")
    await _check_type(conn, workflow_type_id)
    issues = await check(conn, project_id, definition)
    if issues:
        raise WorkflowInvalidError(issues)
    try:
        res = await conn.execute(
            text("""
            update workflows set workflow_type_id=:t, name=:n, description=:d, entry_step_key=:e, budget=cast(:b as jsonb),
                input_definitions=cast(:i as jsonb), draft_revision = draft_revision + 1, row_version = row_version + 1,
                updated_by=:a where id=:w and project_id=:p and row_version=:v"""),
            {
                "t": workflow_type_id,
                "n": name.strip(),
                "d": description,
                "e": definition["entryStepKey"],
                "b": json.dumps(definition["budget"]) if definition.get("budget") else None,
                "i": json.dumps(definition.get("inputDefinitions") or {}),
                "a": actor,
                "w": workflow_id,
                "p": project_id,
                "v": expected_version,
            },
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("a workflow with that name already exists in this project") from None
    if res.rowcount != 1:
        await conn.rollback()
        raise PreconditionFailedError("workflow was modified by someone else")
    await _write_graph(conn, project_id, workflow_id, definition)
    details: dict[str, Any] = {"draft_revision": cur["draft_revision"] + 1}
    if role_ids is not None:
        await workflow_access.assign(conn, project_id, workflow_id, role_ids, restricted=bool(role_ids))
        try:
            await workflow_access.require_workflow(conn, project_id, workflow_id, viewer)
        except NotFoundError:
            await conn.rollback()
            raise ValidationFailedError(
                "assignedRoleIds: keep one of your own roles, or you would lose access to this workflow"
            ) from None
        details["assigned_role_ids"] = sorted(map(str, role_ids))
    await audit_service.record(
        conn,
        actor=actor,
        action="workflow.update",
        target_type="workflow",
        target_id=str(workflow_id),
        project_id=project_id,
        request_id=request_id,
        details=details,
    )
    await conn.commit()


async def list_workflows(
    conn: AsyncConnection,
    project_id: UUID,
    limit: int,
    after,
    status: str | None,
    type_id: UUID | None,
    search: str | None,
    viewer: UUID | None,
):
    stmt = text(f"""select {COLS} from workflows where project_id = :p and deleted_at is null
        and {workflow_access.visible_sql("workflows")}
        and (cast(:s as text) is null or status = :s) and (cast(:t as uuid) is null or workflow_type_id = :t)
        and (cast(:q as text) is null or name ilike '%' || :q || '%')
        and (cast(:ts as timestamptz) is null or (created_at, id) > (cast(:ts as timestamptz), cast(:id as uuid)))
        order by created_at, id limit :n""")  # noqa: S608
    q = None if not search else search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = (
        (
            await conn.execute(
                stmt,
                {
                    "p": project_id,
                    "s": status,
                    "t": type_id,
                    "q": q,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit,
                    "viewer": viewer,
                },
            )
        )
        .mappings()
        .all()
    )
    roles = await workflow_access.assigned_roles(conn, [r["id"] for r in rows])
    phases = await workflow_access.phase_of(conn, [r["id"] for r in rows])
    return [{**r, "assigned_roles": roles.get(r["id"], []), "phase": phases.get(r["id"])} for r in rows]


async def delete_workflow(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, workflow_id: UUID, request_id: str | None = None
) -> None:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    await get_workflow(conn, project_id, workflow_id, lock=True)
    active = (
        await conn.execute(
            text("select count(*) from runs where workflow_id = :w and status = any(:s)"),
            {"w": workflow_id, "s": list(ACTIVE_RUN_STATUSES)},
        )
    ).scalar_one()
    if active:
        raise ConflictError("workflow has active runs (workflow.has_active_runs)")
    await conn.execute(
        text("update workflows set deleted_at = now(), status = 'paused' where id = :w and project_id = :p"),
        {"w": workflow_id, "p": project_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="workflow.delete",
        target_type="workflow",
        target_id=str(workflow_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()


async def validate_stored(conn: AsyncConnection, project_id: UUID, workflow_id: UUID) -> list[Issue]:
    """The issues of the saved draft."""
    wf = await get_workflow(conn, project_id, workflow_id)
    return await check(conn, project_id, await load_definition(conn, wf))


async def publish(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, workflow_id: UUID, notes: str | None, request_id: str | None = None
) -> tuple[int, str]:
    """(version, sha256)."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    wf = await get_workflow(conn, project_id, workflow_id, lock=True)
    d = await load_definition(conn, wf)
    issues = await check(conn, project_id, d)
    if issues:
        raise WorkflowInvalidError(issues)
    sha = definition_sha256(d)
    last = (
        await conn.execute(
            text("select version, definition_sha256 from workflow_versions where workflow_id = :w order by version desc limit 1"),
            {"w": workflow_id},
        )
    ).first()
    if last is not None and last[1] == sha:
        raise ConflictError("the draft is identical to the latest published version (workflow.no_changes)")
    version = (last[0] if last else 0) + 1
    vid = (
        await conn.execute(
            text("""
        insert into workflow_versions (workflow_id, project_id, version, definition, definition_sha256, published_by, notes)
        values (:w, :p, :v, cast(:d as jsonb), :h, :a, :n) returning id"""),
            {"w": workflow_id, "p": project_id, "v": version, "d": json.dumps(d), "h": sha, "a": actor, "n": notes},
        )
    ).scalar_one()
    await conn.execute(
        text("update workflows set published_version_id = :v, row_version = row_version + 1 where id = :w"),
        {"v": vid, "w": workflow_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="workflow.publish",
        target_type="workflow",
        target_id=str(workflow_id),
        project_id=project_id,
        request_id=request_id,
        details={"version": version, "sha256": sha},
    )
    await conn.commit()
    return version, sha


async def _published_definition(conn: AsyncConnection, wf: dict[str, Any]) -> dict[str, Any]:
    r = (
        await conn.execute(text("select definition from workflow_versions where id = :v"), {"v": wf["published_version_id"]})
    ).first()
    return r[0]


async def set_status(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, workflow_id: UUID, action: str, request_id: str | None = None
) -> str:
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    wf = await get_workflow(conn, project_id, workflow_id, lock=True)
    if action == "activate":
        if wf["published_version_id"] is None:
            raise ConflictError("workflow has no published version (workflow.not_published)")
        if wf["status"] == "active":
            raise ConflictError("workflow is already active")
        issues = await check(conn, project_id, await _published_definition(conn, wf))  # live references must still be usable
        if issues:
            raise WorkflowInvalidError(issues)
        new = "active"
    elif action == "pause":
        if wf["status"] != "active":
            raise ConflictError("only an active workflow can be paused")
        new = "paused"
    else:
        raise ValidationFailedError("unknown action")
    await conn.execute(
        text("update workflows set status = :s, row_version = row_version + 1, updated_by = :a where id = :w"),
        {"s": new, "a": actor, "w": workflow_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action=f"workflow.{action}",
        target_type="workflow",
        target_id=str(workflow_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()
    return new


async def list_versions(conn: AsyncConnection, project_id: UUID, workflow_id: UUID, limit: int, before: int | None):
    await get_workflow(conn, project_id, workflow_id)
    rows = (
        (
            await conn.execute(
                text("""select version, definition_sha256, published_by, published_at, notes from workflow_versions
        where workflow_id = :w and project_id = :p and (cast(:b as int) is null or version < :b)
        order by version desc limit :n"""),
                {"w": workflow_id, "p": project_id, "b": before, "n": limit},
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def get_version(conn: AsyncConnection, project_id: UUID, workflow_id: UUID, version: int) -> dict[str, Any]:
    await get_workflow(conn, project_id, workflow_id)
    r = (
        (
            await conn.execute(
                text("""select version, definition_sha256, published_by, published_at, notes, definition
        from workflow_versions where workflow_id = :w and project_id = :p and version = :v"""),
                {"w": workflow_id, "p": project_id, "v": version},
            )
        )
        .mappings()
        .first()
    )
    if r is None:
        raise NotFoundError("not found")
    return dict(r)


async def duplicate(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    workflow_id: UUID,
    name: str,
    phase_id: UUID,
    viewer: UUID | None,
    request_id: str | None = None,
) -> UUID:
    """A copy of the workflow in `phase_id`: the copy is seen by the roles of ITS phase, not by the source's."""
    await project_guard.assert_writable(conn, project_id, project_guard.CONTENT)
    wf = await get_workflow(conn, project_id, workflow_id)
    d = await load_definition(conn, wf)
    return await create_workflow(
        conn,
        actor=actor,
        project_id=project_id,
        name=name,
        description=wf["description"],
        workflow_type_id=wf["workflow_type_id"],
        definition=d,
        phase_id=phase_id,
        viewer=viewer,
        request_id=request_id,
    )


async def detail(conn: AsyncConnection, project_id: UUID, workflow_id: UUID) -> dict[str, Any]:
    wf = await get_workflow(conn, project_id, workflow_id)
    wf["definition"] = await load_definition(conn, wf)
    pv = None
    if wf["published_version_id"]:
        pv = (
            await conn.execute(text("select version from workflow_versions where id = :v"), {"v": wf["published_version_id"]})
        ).scalar_one()
    wf["published_version"] = pv
    wf["assigned_roles"] = (await workflow_access.assigned_roles(conn, [workflow_id])).get(workflow_id, [])
    wf["phase"] = (await workflow_access.phase_of(conn, [workflow_id])).get(workflow_id)
    return wf


async def stats(
    conn: AsyncConnection, project_id: UUID, workflow_id: UUID, frm: datetime | None, to: datetime | None
) -> dict[str, Any]:
    """SQL aggregates over this workflow's runs created in [frm, to). Nothing is loaded into memory per run. Durations are
    started_at -> finished_at of runs that have both; cost/tokens are the recorded run usage (runs with incomplete usage are
    counted separately because their totals are lower bounds)."""
    await get_workflow(conn, project_id, workflow_id)  # 404 for other projects' workflows
    if frm is not None and to is not None and frm >= to:
        raise ValidationFailedError("'from' must be earlier than 'to'")
    params = {"p": project_id, "w": workflow_id, "f": frm, "t": to}
    where = (
        "r.project_id = :p and r.workflow_id = :w and (cast(:f as timestamptz) is null or r.created_at >= :f) "
        "and (cast(:t as timestamptz) is null or r.created_at < :t)"
    )
    by = {
        r[0]: r[1]
        for r in (
            await conn.execute(text(f"select r.status, count(*) from runs r where {where} group by r.status"), params)  # noqa: S608
        ).all()
    }
    agg = (
        await conn.execute(
            text(f"""select percentile_cont(0.5) within group (order by extract(epoch from r.finished_at - r.started_at))
                         filter (where r.finished_at is not null and r.started_at is not null),
                       percentile_cont(0.95) within group (order by extract(epoch from r.finished_at - r.started_at))
                         filter (where r.finished_at is not null and r.started_at is not null),
                       count(*) filter (where r.finished_at is not null and r.started_at is not null),
                       coalesce(sum(b.tokens), 0), coalesce(sum(b.cost), 0), count(*) filter (where b.usage_incomplete)
                from runs r left join budget_usage b on b.run_id = r.id and b.scope_key = 'run' where {where}"""),  # noqa: S608
            params,
        )
    ).one()
    total = sum(by.values())
    terminal = sum(n for s, n in by.items() if s in TERMINAL_STATUSES)
    return {
        "from": frm.isoformat() if frm else None,
        "to": to.isoformat() if to else None,
        "totalRuns": total,
        "byStatus": by,
        "successRate": (by.get("completed", 0) / terminal) if terminal else None,
        "durationSeconds": {"p50": agg[0], "p95": agg[1], "runsMeasured": agg[2]},
        "tokens": int(agg[3]),
        "cost": str(agg[4]),
        "runsWithIncompleteUsage": agg[5],
    }
