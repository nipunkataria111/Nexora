"""Which workflows of a project a person may see, by the roles assigned to each workflow.

A role permission says WHAT a member may do with workflows; the assignment says WHICH workflows. A workflow that is not
`role_restricted` is open to everyone whose permissions allow it. A restricted one is seen by members holding an assigned role, by its
creator and by holders of the `workflow.view_all` action. Everyone else gets 404 for it and for everything it produced (runs,
approvals, documents): for them it does not exist.

`viewer` is the user to filter for; None means no filtering (the caller holds `workflow.view_all`).
"""

from collections.abc import Collection
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.core.errors import NotFoundError, ValidationFailedError


def visible_sql(alias: str = "w") -> str:
    """SQL condition on a `workflows` row; binds `:viewer`. `alias` is a table name or alias written by the caller, never input.

    A workflow in a phase follows the roles of THAT phase (a phase that is not `role_restricted` is open). A workflow in no phase
    keeps the assignment it was given before phases had roles (`role_restricted` and `workflow_roles`)."""
    return f"""(cast(:viewer as uuid) is null or {alias}.created_by = cast(:viewer as uuid)
        or exists (select 1 from project_phase_workflows pw join project_phases ph on ph.id = pw.phase_id
            where pw.workflow_id = {alias}.id
              and (not ph.role_restricted or exists (select 1 from project_phase_roles pr
                    join project_member_roles mr on mr.role_id = pr.role_id
                    join project_memberships pm on pm.id = mr.membership_id
                    where pr.phase_id = ph.id and pm.project_id = ph.project_id
                      and pm.user_id = cast(:viewer as uuid) and pm.status = 'active')))
        or (not exists (select 1 from project_phase_workflows pw0 where pw0.workflow_id = {alias}.id)
            and (not {alias}.role_restricted or exists (select 1 from workflow_roles wr
                join project_member_roles mr on mr.role_id = wr.role_id
                join project_memberships pm on pm.id = mr.membership_id
                where wr.workflow_id = {alias}.id and pm.project_id = {alias}.project_id
                  and pm.user_id = cast(:viewer as uuid) and pm.status = 'active'))))"""  # noqa: S608


async def require_workflow(conn: AsyncConnection, project_id: UUID, workflow_id: UUID, viewer: UUID | None) -> None:
    """404 when the workflow exists but is not this viewer's. An unknown id is left to the caller, which answers 404 itself."""
    if viewer is None:
        return
    hidden = (
        await conn.execute(
            text(f"select 1 from workflows w where w.id = :w and w.project_id = :p and not {visible_sql()}"),  # noqa: S608
            {"w": workflow_id, "p": project_id, "viewer": viewer},
        )
    ).first()
    if hidden:
        raise NotFoundError("not found")


async def require_run(conn: AsyncConnection, project_id: UUID, run_id: UUID, viewer: UUID | None) -> None:
    """The same rule for a run, through its workflow: losing a workflow also hides what one ran on it before."""
    if viewer is None:
        return
    hidden = (
        await conn.execute(
            text(
                f"""select 1 from runs r join workflows w on w.id = r.workflow_id
                    where r.id = :r and r.project_id = :p and not {visible_sql()}"""  # noqa: S608
            ),
            {"r": run_id, "p": project_id, "viewer": viewer},
        )
    ).first()
    if hidden:
        raise NotFoundError("not found")


async def hidden_workflows(conn: AsyncConnection, project_id: UUID, viewer: UUID | None) -> set[str]:
    """Ids to leave out of a breakdown that was built by workflow id."""
    if viewer is None:
        return set()
    rows = await conn.execute(
        text(f"select w.id from workflows w where w.project_id = :p and not {visible_sql()}"),  # noqa: S608
        {"p": project_id, "viewer": viewer},
    )
    return {str(r[0]) for r in rows.all()}


async def role_options(conn: AsyncConnection) -> list[dict[str, Any]]:
    """The roles a workflow can be assigned to: every project role people can be given."""
    rows = await conn.execute(
        text("select id, name, description from roles where scope = 'project' and managed_by is null order by lower(name)")
    )
    return [{"id": str(r[0]), "name": r[1], "description": r[2]} for r in rows.all()]


async def assigned_roles(conn: AsyncConnection, workflow_ids: Collection[UUID]) -> dict[UUID, list[dict[str, str]]]:
    if not workflow_ids:
        return {}
    rows = await conn.execute(
        text(
            """select wr.workflow_id, r.id, r.name from workflow_roles wr join roles r on r.id = wr.role_id
               where wr.workflow_id = any(:w) order by lower(r.name)"""
        ),
        {"w": list(workflow_ids)},
    )
    out: dict[UUID, list[dict[str, str]]] = {}
    for workflow_id, role_id, name in rows.all():
        out.setdefault(workflow_id, []).append({"id": str(role_id), "name": name})
    return out


async def accessible_phases(conn: AsyncConnection, project_id: UUID, viewer: UUID | None) -> set[str] | None:
    """The phases whose workflows `viewer` is let into: open phases and phases holding one of the viewer's roles in this project.
    None: no filtering (the caller sees every workflow of the project)."""
    if viewer is None:
        return None
    rows = await conn.execute(
        text(
            """select ph.id from project_phases ph where ph.project_id = :p
               and (not ph.role_restricted or exists (select 1 from project_phase_roles pr
                    join project_member_roles mr on mr.role_id = pr.role_id
                    join project_memberships pm on pm.id = mr.membership_id
                    where pr.phase_id = ph.id and pm.project_id = ph.project_id
                      and pm.user_id = :viewer and pm.status = 'active'))"""
        ),
        {"p": project_id, "viewer": viewer},
    )
    return {str(r[0]) for r in rows.all()}


async def phase_roles(conn: AsyncConnection, phase_ids: Collection[UUID | str]) -> dict[str, list[dict[str, str]]]:
    """The roles of each phase, by phase id."""
    if not phase_ids:
        return {}
    rows = await conn.execute(
        text(
            """select pr.phase_id, r.id, r.name from project_phase_roles pr join roles r on r.id = pr.role_id
               where pr.phase_id = any(cast(:ph as uuid[])) order by lower(r.name)"""
        ),
        {"ph": [str(i) for i in phase_ids]},
    )
    out: dict[str, list[dict[str, str]]] = {}
    for phase_id, role_id, name in rows.all():
        out.setdefault(str(phase_id), []).append({"id": str(role_id), "name": name})
    return out


async def phase_of(conn: AsyncConnection, workflow_ids: Collection[UUID]) -> dict[UUID, dict[str, Any]]:
    """The one phase each workflow is in (workflows in no phase are left out)."""
    if not workflow_ids:
        return {}
    rows = await conn.execute(
        text(
            """select pw.workflow_id, ph.id, ph.name, ph.role_restricted from project_phase_workflows pw
               join project_phases ph on ph.id = pw.phase_id where pw.workflow_id = any(:w)"""
        ),
        {"w": list(workflow_ids)},
    )
    found = {r[0]: {"id": str(r[1]), "name": r[2], "role_restricted": r[3]} for r in rows.all()}
    roles = await phase_roles(conn, [p["id"] for p in found.values()])
    return {w: {**p, "roles": roles.get(p["id"], [])} for w, p in found.items()}


async def check_project_roles(conn: AsyncConnection, role_ids: Collection[UUID]) -> list[UUID]:
    """The distinct ids, after checking that each is a project role people can be given."""
    wanted = sorted(set(role_ids), key=str)
    if wanted:
        known = (
            await conn.execute(
                text("select count(*) from roles where id = any(:r) and scope = 'project' and managed_by is null"), {"r": wanted}
            )
        ).scalar_one()
        if known != len(wanted):
            raise ValidationFailedError("roleIds must name project roles")
    return wanted


async def assign_phase_roles(conn: AsyncConnection, project_id: UUID, phase_id: UUID | str, role_ids: Collection[UUID]) -> None:
    """Replaces the phase's roles; a phase that has roles is restricted (the flag stays set, so it can never be emptied open).
    The caller owns the transaction and has already judged whether this change is allowed."""
    wanted = await check_project_roles(conn, role_ids)
    await conn.execute(text("delete from project_phase_roles where phase_id = :i"), {"i": phase_id})
    for role_id in wanted:
        await conn.execute(
            text("insert into project_phase_roles (phase_id, project_id, role_id) values (:i, :p, :r)"),
            {"i": phase_id, "p": project_id, "r": role_id},
        )
    if wanted:
        await conn.execute(text("update project_phases set role_restricted = true where id = :i"), {"i": phase_id})


async def assign(
    conn: AsyncConnection, project_id: UUID, workflow_id: UUID, role_ids: Collection[UUID], *, restricted: bool
) -> None:
    """Replaces the assignment. The caller owns the transaction."""
    wanted = sorted(set(role_ids), key=str)
    if wanted:
        known = (
            await conn.execute(
                text("select count(*) from roles where id = any(:r) and scope = 'project' and managed_by is null"), {"r": wanted}
            )
        ).scalar_one()
        if known != len(wanted):
            raise ValidationFailedError("assignedRoleIds must name project roles")
    await conn.execute(text("delete from workflow_roles where workflow_id = :w"), {"w": workflow_id})
    for role_id in wanted:
        await conn.execute(
            text("insert into workflow_roles (workflow_id, project_id, role_id) values (:w, :p, :r)"),
            {"w": workflow_id, "p": project_id, "r": role_id},
        )
    await conn.execute(text("update workflows set role_restricted = :x where id = :w"), {"x": restricted, "w": workflow_id})
