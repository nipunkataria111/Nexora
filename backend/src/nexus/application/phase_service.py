"""Project phases: list, create, update, delete, reorder and which workflows each holds. A phase has no state.

Every write works the same way, in one transaction: lock the project's plan, read it, build the plan the change would produce,
let the domain rules (nexus.domain.phases) judge it, store the difference and write the audit row. All statements are keyed by
project_id, so a phase of another project is simply not found. An inactive or archived project is read-only, like its
details (N-27).
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, workflow_access
from nexus.core.errors import ConflictError, NotFoundError, PreconditionFailedError, ValidationFailedError
from nexus.domain import phases as rules

MAX_NAME, MAX_DESC = 120, 2000
EDITABLE_PROJECT_STATUS = "active"

_ROWS = text(
    "select id, name, description, position, follows_previous, updated_at, row_version, role_restricted "
    "from project_phases where project_id = :p order by position"
)
_EDGES = text("select phase_id, depends_on_phase_id from project_phase_dependencies where project_id = :p")
_PROJECT = "select status from projects where id = :p and deleted_at is null"


def _clean_name(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= MAX_NAME:
        raise ValidationFailedError(f"name is required (1-{MAX_NAME} characters)")
    return value.strip()


def _clean_description(value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_DESC:
        raise ValidationFailedError(f"description must be a string of at most {MAX_DESC} characters")
    return value


async def read_plan(conn: AsyncConnection, project_id: UUID) -> tuple[list[rules.Phase], dict[str, dict[str, Any]]]:
    rows = (await conn.execute(_ROWS, {"p": project_id})).mappings().all()
    edges: dict[str, set[str]] = {}
    for phase_id, depends_on in (await conn.execute(_EDGES, {"p": project_id})).all():
        edges.setdefault(str(phase_id), set()).add(str(depends_on))
    plan = [rules.Phase(str(r["id"]), r["name"], r["follows_previous"], frozenset(edges.get(str(r["id"]), ()))) for r in rows]
    return plan, {str(r["id"]): dict(r) for r in rows}


# The workflows of each phase, in order, with whether the caller may see each one.
_WORKFLOWS = f"""
    select pw.phase_id, pw.workflow_id, w.name, w.status, {workflow_access.visible_sql("w")} as visible
    from project_phase_workflows pw
    join workflows w on w.id = pw.workflow_id and w.deleted_at is null
    where pw.project_id = :p
    order by pw.position, pw.workflow_id"""  # noqa: S608 - a module constant and the visibility condition


async def workflows_by_phase(conn: AsyncConnection, project_id: UUID, viewer: UUID | None) -> dict[str, list[dict[str, Any]]]:
    """Every phase's workflows, including ones `viewer` may not see (marked `visible: False`; never sent to them)."""
    out: dict[str, list[dict[str, Any]]] = {}
    rows = (await conn.execute(text(_WORKFLOWS), {"p": project_id, "viewer": viewer})).mappings().all()
    for r in rows:
        out.setdefault(str(r["phase_id"]), []).append(
            {"workflowId": str(r["workflow_id"]), "name": r["name"], "status": r["status"], "visible": r["visible"]}
        )
    return out


def _view(
    plan: list[rules.Phase],
    rows: dict[str, dict[str, Any]],
    editable: bool,
    workflows: dict[str, list[dict[str, Any]]] | None = None,
    roles: dict[str, list[dict[str, str]]] | None = None,
    accessible: set[str] | None = None,
) -> dict[str, Any]:
    """What the screens are told. A phase is only a place to organise work: no state, nothing it decides."""
    order = [p.id for p in plan]
    out = []
    for p in plan:
        r = rows[p.id]
        bound = (workflows or {}).get(p.id, [])
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "description": r["description"],
                "position": r["position"],
                "followsPrevious": p.follows_previous,
                "roles": (roles or {}).get(p.id, []),
                "roleRestricted": r["role_restricted"],
                # whether the caller is let into this phase's workflows (None: sees every workflow of the project)
                "canAccess": accessible is None or p.id in accessible,
                "dependsOn": [i for i in order if i in p.depends_on],
                "workflows": [{k: v for k, v in w.items() if k != "visible"} for w in bound if w["visible"]],
                "hiddenWorkflowCount": sum(1 for w in bound if not w["visible"]),
                "canDelete": editable,
                "updatedAt": r["updated_at"].isoformat(),
                "rowVersion": r["row_version"],
            }
        )
    return {"editable": editable, "phases": out}


async def list_phases(conn: AsyncConnection, project_id: UUID, viewer: UUID | None = None) -> dict[str, Any]:
    """`viewer`: leave out workflows of phases for other roles; None sees them all."""
    status = (await conn.execute(text(_PROJECT), {"p": project_id})).scalar_one_or_none()
    if status is None:
        raise NotFoundError("not found")
    plan, rows = await read_plan(conn, project_id)
    workflows = await workflows_by_phase(conn, project_id, viewer)
    roles = await workflow_access.phase_roles(conn, [p.id for p in plan])
    accessible = await workflow_access.accessible_phases(conn, project_id, viewer)
    return _view(plan, rows, status == EDITABLE_PROJECT_STATUS, workflows, roles, accessible)


async def lock_plan(conn: AsyncConnection, project_id: UUID) -> None:
    """One writer per project's plan, until the transaction ends."""
    await conn.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"phases:{project_id}"})


async def lock_editable_project(conn: AsyncConnection, project_id: UUID) -> None:
    """Locks the plan and share-locks the project row, so it cannot be archived or deleted underneath us; refuses a project
    that is not active."""
    await lock_plan(conn, project_id)
    status = (await conn.execute(text(f"{_PROJECT} for share"), {"p": project_id})).scalar_one_or_none()
    if status is None:
        raise NotFoundError("not found")
    if status != EDITABLE_PROJECT_STATUS:
        raise ConflictError(f"the project is {status}: its phases are read-only (project.{status})")


async def _holds_any(conn: AsyncConnection, project_id: UUID, user_id: UUID, role_ids: Sequence[UUID]) -> bool:
    """Whether the user is an active member of the project holding any of these roles."""
    return (
        await conn.execute(
            text(
                """select 1 from project_memberships pm join project_member_roles mr on mr.membership_id = pm.id
                   where pm.project_id = :p and pm.user_id = :u and pm.status = 'active' and mr.role_id = any(:r) limit 1"""
            ),
            {"p": project_id, "u": user_id, "r": list(role_ids)},
        )
    ).first() is not None


async def _close_workflows_of(conn: AsyncConnection, project_id: UUID, phase_id: str, restricted: bool) -> None:
    """Workflows leaving a role-restricted phase (it is deleted) must not become visible to everyone: they stay closed, seen by
    their creator and by people who see every workflow, until they are put into another phase."""
    if restricted:
        await conn.execute(
            text(
                "update workflows set role_restricted = true where project_id = :p and id in "
                "(select workflow_id from project_phase_workflows where phase_id = :i)"
            ),
            {"p": project_id, "i": phase_id},
        )


async def _locked(conn: AsyncConnection, project_id: UUID) -> tuple[list[rules.Phase], dict[str, dict[str, Any]]]:
    await lock_editable_project(conn, project_id)
    return await read_plan(conn, project_id)


def _find(plan: list[rules.Phase], rows: dict[str, dict[str, Any]], phase_id: UUID, expected_version: int) -> rules.Phase:
    phase = next((p for p in plan if p.id == str(phase_id)), None)
    if phase is None:
        raise NotFoundError("not found")
    if rows[phase.id]["row_version"] != expected_version:
        raise PreconditionFailedError("the phase changed since you read it (If-Match mismatch)")
    return phase


async def _store_structure(
    conn: AsyncConnection,
    project_id: UUID,
    actor: UUID,
    before: Sequence[rules.Phase],
    rows: dict[str, dict[str, Any]],
    after: Sequence[rules.Phase],
) -> None:
    """Write order and dependencies for every phase whose place or waiting list changed (a new phase has no `before`)."""
    old = {p.id: p for p in before}
    for position, p in enumerate(after, start=1):
        was = old.get(p.id)
        moved = was is not None and rows[p.id]["position"] != position
        rewired = was is None or was.depends_on != p.depends_on or was.follows_previous != p.follows_previous
        if was is not None and (moved or rewired):
            await conn.execute(
                text(
                    "update project_phases set position = :n, follows_previous = :f, updated_by = :a, updated_at = now(), "
                    "row_version = row_version + 1 where project_id = :p and id = :i"
                ),
                {"n": position, "f": p.follows_previous, "a": actor, "p": project_id, "i": p.id},
            )
        if rewired:
            await conn.execute(
                text("delete from project_phase_dependencies where project_id = :p and phase_id = :i"),
                {"p": project_id, "i": p.id},
            )
            for depends_on in sorted(p.depends_on):
                await conn.execute(
                    text(
                        "insert into project_phase_dependencies (project_id, phase_id, depends_on_phase_id) values (:p, :i, :d)"
                    ),
                    {"p": project_id, "i": p.id, "d": depends_on},
                )


async def _finish(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    action: str,
    target_id: str | None,
    details: dict[str, Any],
    request_id: str | None,
) -> dict[str, Any]:
    await audit_service.record(
        conn,
        actor=actor,
        action=action,
        target_type="project_phase",
        target_id=target_id,
        project_id=project_id,
        request_id=request_id,
        details=details,
    )
    plan, rows = await read_plan(conn, project_id)
    roles = await workflow_access.phase_roles(conn, [p.id for p in plan])
    await conn.commit()
    return _view(plan, rows, True, roles=roles)


def _required_roles(value: Any) -> list[UUID]:
    """A phase is always created with at least one role: the roles decide who sees the workflows in it."""
    ids = [UUID(str(i)) for i in value or ()]
    if not ids:
        raise ValidationFailedError("roleIds: choose at least one role for the phase")
    return ids


def clean_initial(items: Sequence[dict[str, Any]]) -> list[tuple[str, str, list[UUID]]]:
    """The (name, description, role ids) of each phase a new project is created with, checked before anything is written."""
    cleaned = [
        (_clean_name(i.get("name")), _clean_description(i.get("description") or ""), _required_roles(i.get("role_ids")))
        for i in items
    ]
    if len({name.lower() for name, _, _ in cleaned}) != len(cleaned):
        raise ValidationFailedError("two phases cannot have the same name")
    return cleaned


async def create_initial(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    phases: Sequence[tuple[str, str, Sequence[UUID]]],
    request_id: str | None = None,
) -> None:
    """The phases of a project being created, in order, each following the one before it. Part of the caller's transaction (no
    commit, and no lock: nobody else can see the project yet)."""
    plan = rules.checked([rules.Phase(str(uuid4()), name) for name, _, _ in phases])
    for position, (phase, (name, description, role_ids)) in enumerate(zip(plan, phases, strict=True), start=1):
        await conn.execute(
            text(
                "insert into project_phases (id, project_id, name, description, position, created_by, updated_by) "
                "values (:i, :p, :n, :d, :pos, :a, :a)"
            ),
            {"i": phase.id, "p": project_id, "n": name, "d": description, "pos": position, "a": actor},
        )
        await workflow_access.assign_phase_roles(conn, project_id, phase.id, role_ids)
        await audit_service.record(
            conn,
            actor=actor,
            action="phase.create",
            target_type="project_phase",
            target_id=phase.id,
            project_id=project_id,
            request_id=request_id,
            details={"name": name, "position": position, "role_ids": sorted(map(str, role_ids))},
        )
    await _store_structure(conn, project_id, actor, [], {}, plan)


def _dependencies(value: Sequence[UUID] | None) -> frozenset[str]:
    return frozenset(str(i) for i in value or ())


async def create(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, fields: dict[str, Any], request_id: str | None = None
) -> tuple[str, dict[str, Any]]:
    """Adds a phase at `position` (default: the end). It follows the previous phase unless it is given its own list."""
    name, description = _clean_name(fields.get("name")), _clean_description(fields.get("description") or "")
    role_ids = _required_roles(fields.get("role_ids"))
    plan, rows = await _locked(conn, project_id)
    position = len(plan) + 1 if fields.get("position") is None else fields["position"]
    if not 1 <= position <= len(plan) + 1:
        raise ValidationFailedError(f"position must be between 1 and {len(plan) + 1}")
    follows = fields.get("follows_previous")
    if follows is None:
        follows = fields.get("depends_on") is None
    new = rules.Phase(str(uuid4()), name, follows, _dependencies(fields.get("depends_on")))
    after = rules.checked([*plan[: position - 1], new, *plan[position - 1 :]])
    try:
        await conn.execute(
            text(
                "insert into project_phases "
                "(id, project_id, name, description, position, follows_previous, created_by, updated_by) "
                "values (:i, :p, :n, :d, :pos, :f, :a, :a)"
            ),
            {"i": new.id, "p": project_id, "n": name, "d": description, "pos": position, "f": follows, "a": actor},
        )
    except IntegrityError:
        raise ConflictError("this project already has a phase with this name (phase.name_taken)") from None
    await workflow_access.assign_phase_roles(conn, project_id, new.id, role_ids)
    # the new row exists with its place already: only its dependencies and the phases around it need writing
    await _store_structure(conn, project_id, actor, plan, rows, after)
    view = await _finish(
        conn,
        actor=actor,
        project_id=project_id,
        action="phase.create",
        target_id=new.id,
        details={"name": name, "position": position, "role_ids": sorted(map(str, role_ids))},
        request_id=request_id,
    )
    return new.id, view


async def update(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    phase_id: UUID,
    expected_version: int,
    fields: dict[str, Any],
    viewer: UUID | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Name, description, roles and dependencies. `dependsOn` alone means "its own list"; `followsPrevious: true` drops the list.
    `viewer` is None for someone who sees every workflow; anyone else must keep one of their own roles on the phase."""
    changes: dict[str, str] = {}
    if fields.get("name") is not None:
        changes["name"] = _clean_name(fields["name"])
    if fields.get("description") is not None:
        changes["description"] = _clean_description(fields["description"])
    follows, depends_on = fields.get("follows_previous"), fields.get("depends_on")
    if follows is None and depends_on is not None:
        follows = False
    if follows and depends_on is not None:
        raise ValidationFailedError("dependsOn cannot be given together with followsPrevious")
    role_ids = None if fields.get("role_ids") is None else _required_roles(fields["role_ids"])
    if not changes and follows is None and role_ids is None:
        raise ValidationFailedError("nothing to update")
    plan, rows = await _locked(conn, project_id)
    phase = _find(plan, rows, phase_id, expected_version)
    changed = replace(phase, name=changes.get("name", phase.name))
    if follows is not None:
        own = phase.depends_on if depends_on is None else _dependencies(depends_on)
        changed = replace(changed, follows_previous=follows, depends_on=own)
    after = rules.checked([changed if p.id == phase.id else p for p in plan])
    await _store_structure(conn, project_id, actor, plan, rows, after)
    if changes:
        sets = ", ".join(f"{k} = :{k}" for k in changes)  # keys are the two literals above, never client input
        # the structure write above may already have bumped the version; a second bump is harmless (versions only need to differ)
        try:
            await conn.execute(
                text(
                    f"update project_phases set {sets}, updated_by = :a, updated_at = now(), "  # noqa: S608
                    "row_version = row_version + 1 where project_id = :p and id = :i"
                ),
                {**changes, "a": actor, "p": project_id, "i": phase.id},
            )
        except IntegrityError:
            raise ConflictError("this project already has a phase with this name (phase.name_taken)") from None
    details: dict[str, Any] = {"fields": sorted(changes)}
    if role_ids is not None:
        before = [r["id"] for r in (await workflow_access.phase_roles(conn, [phase.id])).get(phase.id, [])]
        await workflow_access.assign_phase_roles(conn, project_id, phase.id, role_ids)
        if viewer is not None and not await _holds_any(conn, project_id, viewer, role_ids):
            await conn.rollback()
            raise ValidationFailedError("roleIds: keep one of your own roles, or you would lose access to this phase's workflows")
        await conn.execute(
            text(
                "update project_phases set updated_by = :a, updated_at = now(), row_version = row_version + 1 "
                "where project_id = :p and id = :i"
            ),
            {"a": actor, "p": project_id, "i": phase.id},
        )
        details["roleIds"] = {"from": sorted(before), "to": sorted(map(str, role_ids))}
    if follows is not None:
        resolved = next(p for p in after if p.id == phase.id)
        details["followsPrevious"] = follows
        details["dependsOn"] = {"from": sorted(phase.depends_on), "to": sorted(resolved.depends_on)}
    return await _finish(
        conn,
        actor=actor,
        project_id=project_id,
        action="phase.update",
        target_id=phase.id,
        details=details,
        request_id=request_id,
    )


async def delete(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    phase_id: UUID,
    expected_version: int,
    request_id: str | None = None,
) -> dict[str, Any]:
    plan, rows = await _locked(conn, project_id)
    phase = _find(plan, rows, phase_id, expected_version)
    after = rules.without(plan, phase.id)
    await _close_workflows_of(conn, project_id, phase.id, rows[phase.id]["role_restricted"])
    await conn.execute(text("delete from project_phases where project_id = :p and id = :i"), {"p": project_id, "i": phase.id})
    # the cascade removed the rows naming the deleted phase; rewrite the lists that held it
    remaining, _ = await read_plan(conn, project_id)
    await _store_structure(conn, project_id, actor, remaining, rows, after)
    return await _finish(
        conn,
        actor=actor,
        project_id=project_id,
        action="phase.delete",
        target_id=phase.id,
        # the row is gone, so the audit trail keeps what it was
        details={"name": phase.name, "position": rows[phase.id]["position"]},
        request_id=request_id,
    )


async def reorder(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, order: Sequence[UUID], request_id: str | None = None
) -> dict[str, Any]:
    """`order` is every phase of the project, first to last; anything else means the caller's copy is out of date."""
    plan, rows = await _locked(conn, project_id)
    wanted = [str(i) for i in order]
    by_id = {p.id: p for p in plan}
    if len(wanted) != len(by_id) or set(wanted) != by_id.keys():
        raise PreconditionFailedError("the order must list each of the project's phases once: reload and try again")
    after = rules.checked([by_id[i] for i in wanted])
    await _store_structure(conn, project_id, actor, plan, rows, after)
    return await _finish(
        conn,
        actor=actor,
        project_id=project_id,
        action="phase.reorder",
        target_id=None,
        details={"from": [p.id for p in plan], "to": wanted},
        request_id=request_id,
    )


async def set_workflows(
    conn: AsyncConnection,
    *,
    actor: UUID,
    viewer: UUID | None,
    project_id: UUID,
    phase_id: UUID,
    expected_version: int,
    workflows: Sequence[UUID],
    request_id: str | None = None,
) -> None:
    """Replaces the phase's workflows with `workflows` (ids, in order). The caller can only name workflows they can see; ones of
    other roles stay where they are, after the listed ones."""
    wanted = [str(i) for i in workflows]
    if len(set(wanted)) != len(wanted):
        raise ValidationFailedError("a workflow can only be listed once in a phase")
    plan, rows = await _locked(conn, project_id)
    phase = _find(plan, rows, phase_id, expected_version)
    visible = workflow_access.visible_sql("w")
    mine = text(f"select w.id from workflows w where w.project_id = :p and w.deleted_at is null and {visible}")  # noqa: S608
    usable = {str(r[0]) for r in (await conn.execute(mine, {"p": project_id, "viewer": viewer})).all()}
    if any(i not in usable for i in wanted):
        raise ValidationFailedError("that workflow is not one of this project's workflows (phase.unknown_workflow)")
    current = (await workflows_by_phase(conn, project_id, viewer)).get(phase.id, [])
    kept = {w["workflowId"] for w in current}
    added = [i for i in wanted if i not in kept]
    if added:
        elsewhere = (
            await conn.execute(
                text(
                    """select w.name from project_phase_workflows pw join workflows w on w.id = pw.workflow_id
                       where pw.workflow_id = any(cast(:w as uuid[])) and pw.phase_id <> :i order by w.name"""
                ),
                {"w": added, "i": phase.id},
            )
        ).all()
        if elsewhere:
            names = ", ".join(f"'{r[0]}'" for r in elsewhere)
            raise ValidationFailedError(
                f"{names} already belong to another phase: a workflow lives in one phase, make a copy of it for this one "
                "(phase.workflow_in_other_phase)"
            )
        if not rows[phase.id]["role_restricted"]:
            gated = (
                await conn.execute(
                    text("select name from workflows where id = any(cast(:w as uuid[])) and role_restricted order by name"),
                    {"w": added},
                )
            ).all()
            if gated:
                names = ", ".join(f"'{r[0]}'" for r in gated)
                raise ValidationFailedError(
                    f"{names} can only be seen by some roles; give this phase its roles first, or it would open them to everyone "
                    "(phase.roles_required)"
                )
    wanted += [w["workflowId"] for w in current if not w["visible"]]
    leaving = kept - set(wanted)
    if leaving and rows[phase.id]["role_restricted"]:
        await conn.execute(
            text("update workflows set role_restricted = true where project_id = :p and id = any(cast(:w as uuid[]))"),
            {"p": project_id, "w": list(leaving)},
        )
    await conn.execute(
        text("delete from project_phase_workflows where project_id = :p and phase_id = :i"), {"p": project_id, "i": phase.id}
    )
    for position, workflow_id in enumerate(wanted, start=1):
        await conn.execute(
            text(
                "insert into project_phase_workflows (project_id, phase_id, workflow_id, position, created_by) "
                "values (:p, :i, :w, :n, :a)"
            ),
            {"p": project_id, "i": phase.id, "w": workflow_id, "n": position, "a": actor},
        )
    await conn.execute(
        text(
            "update project_phases set updated_by = :a, updated_at = now(), row_version = row_version + 1 "
            "where project_id = :p and id = :i"
        ),
        {"a": actor, "p": project_id, "i": phase.id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="phase.workflows",
        target_type="project_phase",
        target_id=phase.id,
        project_id=project_id,
        request_id=request_id,
        details={"from": [w["workflowId"] for w in current], "to": wanted},
    )
    await conn.commit()
