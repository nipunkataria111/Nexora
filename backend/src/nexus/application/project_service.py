"""Projects: create (creator becomes project_admin, atomically), list (membership-filtered), update (If-Match), soft delete.

Decisions (see DECISION_REGISTER N-26..N-28): the creator is made the first project administrator in the SAME transaction
(there is no administrator bypass, so a project nobody can administer would be unrecoverable); delete is a soft delete
refused while runs are in flight; `status` is stored but does not (yet) gate run submission. Tenant, domain and project
manager are optional; the manager is an approved person and naming one grants no access to the project.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application import audit_service, phase_service
from nexus.application.reference_data_service import TABLES, ReferenceKind
from nexus.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionRequiredError,
    PreconditionFailedError,
    ValidationFailedError,
)
from nexus.domain.runs import TERMINAL_STATUSES

STATUSES = ("active", "inactive", "archived")
MAX_NAME, MAX_DESC, MAX_PHASE = 120, 2000, 64

_STORED_COLUMNS = (
    "id",
    "name",
    "description",
    "phase",
    "status",
    "tenant_id",
    "domain_id",
    "project_manager_id",
    "start_date",
    "row_version",
    "created_at",
    "updated_at",
)
# (output column, referenced table, its label column, projects column): names are returned with the ids so that a reader who
# may not list users can still show them.
_REFERENCE_LABELS = (
    ("tenant_name", TABLES[ReferenceKind.TENANT], "name", "tenant_id"),
    ("domain_name", TABLES[ReferenceKind.DOMAIN], "name", "domain_id"),
    ("project_manager_name", "users", "display_name", "project_manager_id"),
)
# request field -> (its name in API messages, the table it must be a row of)
_REFERENCE_DATA_FIELDS = {
    "tenant_id": ("tenantId", TABLES[ReferenceKind.TENANT]),
    "domain_id": ("domainId", TABLES[ReferenceKind.DOMAIN]),
}
_MANAGER_FIELD = "project_manager_id"


def columns(row: str) -> str:
    """The select / returning list of a project; `row` is the name or alias of the projects row in the statement."""
    stored = [f"{row}.{c}" for c in _STORED_COLUMNS]
    labels = [
        f"(select r.{label} from {table} r where r.id = {row}.{key}) as {out}"  # noqa: S608 - module constants only
        for out, table, label, key in _REFERENCE_LABELS
    ]
    return ", ".join(stored + labels)


def like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def validate_fields(f: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    """Pure. Returns the cleaned fields; raises ValidationFailedError."""
    out: dict[str, Any] = {}
    if "name" in f or creating:
        n = f.get("name")
        if not isinstance(n, str) or not 1 <= len(n.strip()) <= MAX_NAME:
            raise ValidationFailedError(f"name is required (1-{MAX_NAME} characters)")
        out["name"] = n.strip()
    if "description" in f:
        d = f["description"]
        if not isinstance(d, str) or len(d) > MAX_DESC:
            raise ValidationFailedError(f"description must be a string of at most {MAX_DESC} characters")
        out["description"] = d
    if "phase" in f:
        ph = f["phase"]
        if ph is not None and (not isinstance(ph, str) or not 1 <= len(ph) <= MAX_PHASE):
            raise ValidationFailedError(f"phase must be null or 1-{MAX_PHASE} characters")
        out["phase"] = ph
    if "status" in f:
        if f["status"] not in STATUSES:
            raise ValidationFailedError(f"status must be one of {list(STATUSES)}")
        out["status"] = f["status"]
    if "start_date" in f:
        out["start_date"] = f["start_date"]
    for key in (*_REFERENCE_DATA_FIELDS, _MANAGER_FIELD):
        if key in f:
            out[key] = f[key]  # a UUID or null (typed by the request model); existence is checked against the database
    if not creating and not out:
        raise ValidationFailedError("nothing to update")
    return out


async def _check_references(conn: AsyncConnection, f: dict[str, Any]) -> None:
    """Every tenant, domain and manager being set must exist. Checked before writing, so that the caller is told which field is
    wrong (the foreign key would only raise a generic integrity error). The key-share lock holds each tenant and domain until
    this transaction ends, so it cannot be deleted between the check and the write."""
    for key, (api_name, table) in _REFERENCE_DATA_FIELDS.items():
        if f.get(key) is None:
            continue
        found = await conn.execute(text(f"select 1 from {table} where id = :i for key share"), {"i": f[key]})  # noqa: S608
        if found.first() is None:
            raise ValidationFailedError(f"{api_name} does not match an existing entry")
    if f.get(_MANAGER_FIELD) is not None:
        found = await conn.execute(
            text("select 1 from users where id = :i and kind = 'user' and status = 'approved'"), {"i": f[_MANAGER_FIELD]}
        )
        if found.first() is None:
            raise ValidationFailedError("projectManagerId must be an approved user")


async def create(conn: AsyncConnection, *, actor: UUID, fields: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
    """Project row + creator's membership + project_admin role + the phases it starts with (if any) + audit rows: ONE transaction.
    Any failure (including a failure of the membership or audit insert) rolls ALL of it back, so there is never a project that
    nobody can administer (N-29), nor one with half of its phases."""
    f = validate_fields(fields, creating=True)
    phases = phase_service.clean_initial(fields.get("phases") or [])
    try:
        return await _create(conn, actor, f, phases, request_id)
    except BaseException:
        await conn.rollback()
        raise


async def _create(
    conn: AsyncConnection, actor: UUID, f: dict[str, Any], phases: list[tuple[str, str, list[UUID]]], request_id: str | None
) -> dict[str, Any]:
    role = (await conn.execute(text("select role_id from role_designations where designation = 'project_creator'"))).scalar()
    if role is None:
        raise ConflictError("the project-creator role designation is missing (platform not initialised)")
    await _check_references(conn, f)
    try:
        row = (
            (
                await conn.execute(
                    text(
                        f"insert into projects (name, description, phase, status, tenant_id, domain_id, project_manager_id, "  # noqa: S608
                        f"start_date, created_by, updated_by) "
                        f"values (:n, :d, :ph, :st, :ten, :dom, :pm, :sd, :u, :u) returning {columns('projects')}"
                    ),
                    {
                        "n": f["name"],
                        "d": f.get("description", ""),
                        "ph": f.get("phase"),
                        "st": f.get("status", "active"),
                        "ten": f.get("tenant_id"),
                        "dom": f.get("domain_id"),
                        "pm": f.get(_MANAGER_FIELD),
                        "sd": f.get("start_date"),
                        "u": actor,
                    },
                )
            )
            .mappings()
            .one()
        )
    except IntegrityError:
        raise ConflictError("a project with this name already exists (project.name_taken)") from None
    mid = (
        await conn.execute(
            text("insert into project_memberships (project_id, user_id, added_by) values (:p, :u, :u) returning id"),
            {"p": row["id"], "u": actor},
        )
    ).scalar_one()
    await conn.execute(
        text("insert into project_member_roles (membership_id, role_id, project_id, assigned_by) values (:m, :r, :p, :u)"),
        {"m": mid, "r": role, "p": row["id"], "u": actor},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="project.create",
        target_type="project",
        target_id=str(row["id"]),
        project_id=row["id"],
        request_id=request_id,
        details={"name": row["name"]},
    )
    await phase_service.create_initial(conn, actor=actor, project_id=row["id"], phases=phases, request_id=request_id)
    await conn.commit()
    return dict(row)


async def list_mine(
    conn: AsyncConnection,
    *,
    user: UUID,
    limit: int,
    after: tuple[Any, UUID] | None,
    status: str | None,
    search: str | None,
    include_all: bool = False,
) -> list[dict[str, Any]]:
    """The projects the user is an ACTIVE member of; `include_all` (a system administrator, N-58) lists every live project."""
    if status is not None and status not in STATUSES:
        raise ValidationFailedError(f"status must be one of {list(STATUSES)}")
    rows = (
        (
            await conn.execute(
                text(
                    f"""select {columns("p")} from projects p
                left join project_memberships m on m.project_id = p.id and m.user_id = :u and m.status = 'active'
                where p.deleted_at is null and (cast(:all as boolean) or m.id is not null)
                and ((cast(:st as text) is null and p.status <> 'archived') or p.status = :st)
                and (cast(:q as text) is null or p.name ilike :q escape '\\')
                and (cast(:ts as timestamptz) is null or (p.created_at, p.id) > (cast(:ts as timestamptz), cast(:id as uuid)))
                order by p.created_at, p.id limit :n"""  # noqa: S608
                ),
                {
                    "u": user,
                    "all": include_all,
                    "st": status,
                    "q": f"%{like_escape(search)}%" if search else None,
                    "ts": after[0] if after else None,
                    "id": after[1] if after else None,
                    "n": limit + 1,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


async def get(conn: AsyncConnection, project_id: UUID) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                text(f"select {columns('projects')} from projects where id = :p and deleted_at is null"),  # noqa: S608
                {"p": project_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("not found")
    return dict(row)


PROJECT_ADMIN_TRANSITIONS = frozenset({("active", "inactive"), ("active", "archived"), ("inactive", "archived")})


async def _lock_for_change(conn: AsyncConnection, project_id: UUID) -> tuple[str, int]:
    """Same order as run submission: per-project run lock first, then the project row. Returns (status, row_version)."""
    await conn.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"runs:{project_id}"})
    cur = (
        await conn.execute(
            text("select status, row_version from projects where id = :p and deleted_at is null for update"), {"p": project_id}
        )
    ).first()
    if cur is None:
        await conn.rollback()
        raise NotFoundError("not found")
    return cur[0], cur[1]


async def _active_runs(conn: AsyncConnection, project_id: UUID) -> int:
    return (
        await conn.execute(
            text("select count(*) from runs where project_id = :p and status <> all(:t)"),
            {"p": project_id, "t": list(TERMINAL_STATUSES)},
        )
    ).scalar_one()


async def update(
    conn: AsyncConnection,
    *,
    actor: UUID,
    project_id: UUID,
    expected_version: int,
    fields: dict[str, Any],
    request_id: str | None = None,
) -> dict[str, Any]:
    """PATCH by a project administrator (project:update). Status rules (N-27):
    * archived: nothing may change (409 project.archived);
    * inactive: metadata is frozen; the only change allowed is archiving it;
    * a project administrator may only RESTRICT a project (active->inactive, active->archived, inactive->archived);
      making a project active again is a system-administrator operation (`change_status`);
    * archiving needs every run to be finished."""
    f = validate_fields(fields, creating=False)
    cur_status, cur_version = await _lock_for_change(conn, project_id)
    if cur_version != expected_version:
        await conn.rollback()
        raise PreconditionFailedError("the project changed since you read it (If-Match mismatch)")
    if cur_status == "archived":
        await conn.rollback()
        raise ConflictError("the project is archived and read-only (project.archived)")
    new_status = f.pop("status", None)
    if cur_status == "inactive" and f:
        await conn.rollback()
        raise ConflictError("the project is inactive: its details are read-only until it is reactivated (project.inactive)")
    changes_status = new_status is not None and new_status != cur_status
    if changes_status:
        if (cur_status, new_status) not in PROJECT_ADMIN_TRANSITIONS:
            await conn.rollback()
            raise PermissionRequiredError(
                "reactivating or restoring a project is a system administrator operation (project.restore_requires_system_admin)"
            )
        if new_status == "archived" and await _active_runs(conn, project_id):
            await conn.rollback()
            raise ConflictError("archive refused: the project has runs in progress (project.has_active_runs)")
        f["status"] = new_status
    if not f:
        row = await get(conn, project_id)
        await conn.rollback()
        return row
    current = await get(conn, project_id)
    try:
        # Only what changes is checked: a client resending a manager who has since been disabled can still edit other details.
        await _check_references(conn, {k: v for k, v in f.items() if current.get(k) != v})
    except ValidationFailedError:
        await conn.rollback()
        raise
    sets = ", ".join(f"{k} = :{k}" for k in f)  # keys come from validate_fields (closed set), never from the client
    try:
        row = (
            (
                await conn.execute(
                    text(
                        f"update projects set {sets}, updated_by = :actor, row_version = row_version + 1, updated_at = now() "  # noqa: S608
                        f"where id = :p returning {columns('projects')}"
                    ),
                    {**f, "actor": actor, "p": project_id},
                )
            )
            .mappings()
            .one()
        )
    except IntegrityError:
        await conn.rollback()
        raise ConflictError("a project with this name already exists (project.name_taken)") from None
    await audit_service.record(
        conn,
        actor=actor,
        action="project.update",
        target_type="project",
        target_id=str(project_id),
        project_id=project_id,
        request_id=request_id,
        details={"fields": sorted(f)},
    )
    if changes_status:
        await audit_service.record(
            conn,
            actor=actor,
            action="project.status_change",
            target_type="project",
            target_id=str(project_id),
            project_id=project_id,
            request_id=request_id,
            details={"from": cur_status, "to": new_status, "by": "project_admin"},
        )
    await conn.commit()
    return dict(row)


async def change_status(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, new_status: str, request_id: str | None = None
) -> dict[str, Any]:
    """System-administrator lifecycle operation: any of active / inactive / archived, including reactivation and restoration.
    The caller (router dependency) has already established that the actor is a system administrator."""
    if new_status not in STATUSES:
        raise ValidationFailedError(f"status must be one of {list(STATUSES)}")
    cur_status, _ = await _lock_for_change(conn, project_id)
    if new_status == cur_status:
        row = await get(conn, project_id)
        await conn.rollback()
        return row
    if new_status == "archived" and await _active_runs(conn, project_id):
        await conn.rollback()
        raise ConflictError("archive refused: the project has runs in progress (project.has_active_runs)")
    row = (
        (
            await conn.execute(
                text(
                    f"update projects set status = :s, updated_by = :a, row_version = row_version + 1, updated_at = now() "  # noqa: S608
                    f"where id = :p returning {columns('projects')}"
                ),
                {"s": new_status, "a": actor, "p": project_id},
            )
        )
        .mappings()
        .one()
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="project.status_change",
        target_type="project",
        target_id=str(project_id),
        project_id=project_id,
        request_id=request_id,
        details={"from": cur_status, "to": new_status, "by": "system_admin"},
    )
    await conn.commit()
    return dict(row)


async def delete(
    conn: AsyncConnection, *, actor: UUID, project_id: UUID, expected_version: int, request_id: str | None = None
) -> None:
    """Soft delete (data is never physically removed). Takes the same advisory lock as run submission, so a run cannot slip in
    between the check and the delete. An ARCHIVED project is a read-only historical record and cannot be deleted (N-27)."""
    cur_status, cur_version = await _lock_for_change(conn, project_id)
    if cur_version != expected_version:
        await conn.rollback()
        raise PreconditionFailedError("the project changed since you read it (If-Match mismatch)")
    if cur_status == "archived":
        await conn.rollback()
        raise ConflictError("the project is archived and read-only (project.archived)")
    busy = await _active_runs(conn, project_id)
    if busy:
        await conn.rollback()
        raise ConflictError(f"the project has {busy} run(s) in progress; cancel or wait for them (project.has_active_runs)")
    await conn.execute(
        text(
            "update projects set deleted_at = now(), updated_by = :a, row_version = row_version + 1, "
            "authz_epoch = authz_epoch + 1 where id = :p"
        ),
        {"a": actor, "p": project_id},
    )
    await audit_service.record(
        conn,
        actor=actor,
        action="project.delete",
        target_type="project",
        target_id=str(project_id),
        project_id=project_id,
        request_id=request_id,
    )
    await conn.commit()
