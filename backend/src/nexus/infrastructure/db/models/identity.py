import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk

UUIDT = UUID(as_uuid=True)
CASCADE = "CASCADE"


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(16), server_default="user")
    display_name: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    status_reason: Mapped[str | None] = mapped_column(Text)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    authz_epoch: Mapped[int] = mapped_column(BigInteger, server_default="0")
    legacy_subject: Mapped[str | None] = mapped_column(Text)
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        CheckConstraint("kind in ('user','service')", name="kind"),
        CheckConstraint("status in ('pending','approved','rejected','disabled')", name="status"),
        Index("uq_users_email_lower", text("lower(email)"), unique=True, postgresql_where=text("email is not null")),
        Index("ix_users_status", "status"),
    )


class UserIdentity(Base):
    __tablename__ = "user_identities"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete=CASCADE), index=True)
    issuer: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_user_identities_issuer_subject"),)


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(Text, unique=True)
    scope: Mapped[str] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    # lifecycle (migration 0015): active | reserved | deprecated | retired. A permission that is not `active` carries the reason.
    status: Mapped[str] = mapped_column(Text, server_default="active")
    status_reason: Mapped[str | None] = mapped_column(Text)
    # standard = enforced by an action bound to a route; platform_exception / grant_bypass = enforced by the engine itself
    kind: Mapped[str] = mapped_column(Text, server_default="standard")
    api_key_allowed: Mapped[bool] = mapped_column(Boolean, server_default="true")  # may an API key ever hold it?
    __table_args__ = (
        CheckConstraint("scope in ('system','project')", name="scope"),
        CheckConstraint("status in ('active','reserved','deprecated','retired')", name="status"),
        CheckConstraint("kind in ('standard','platform_exception','grant_bypass')", name="kind"),
        UniqueConstraint("id", "scope", name="uq_permissions_id_scope"),
    )


class AuthzAction(Base):
    """What a caller may attempt (`workflow.delete`) and, in AuthzActionRequirement, what it takes. The runtime source of truth."""

    __tablename__ = "authz_actions"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    scope: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    status_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("scope in ('platform','project')", name="scope"),
        CheckConstraint("status in ('active','reserved')", name="status"),
    )


class AuthzActionRequirement(Base):
    __tablename__ = "authz_action_requirements"
    action_id: Mapped[str] = mapped_column(ForeignKey("authz_actions.id", ondelete=CASCADE), primary_key=True)
    permission_code: Mapped[str] = mapped_column(
        ForeignKey("permissions.code", ondelete="RESTRICT", onupdate=CASCADE), primary_key=True
    )
    mode: Mapped[str] = mapped_column(Text, primary_key=True)
    __table_args__ = (CheckConstraint("mode in ('all','any','foreign_resource')", name="mode"),)


class RoleDesignation(Base):
    """Which role plays a platform-defined part (first administrator, a project's creator): data, never a name lookup."""

    __tablename__ = "role_designations"
    designation: Mapped[str] = mapped_column(Text, primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"))
    __table_args__ = (CheckConstraint("designation in ('platform_bootstrap','project_creator')", name="designation"),)


class Role(TimestampMixin, Base):
    __tablename__ = "roles"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(8))
    description: Mapped[str] = mapped_column(Text, server_default="")
    built_in: Mapped[bool] = mapped_column(Boolean, server_default="false")
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    managed_by: Mapped[str | None] = mapped_column(Text)  # 'api_key' = owned by that subsystem, never edited or listed here
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        CheckConstraint("scope in ('system','project')", name="scope"),
        CheckConstraint("managed_by in ('api_key')", name="managed_by"),
        UniqueConstraint("scope", "normalized_name", name="uq_roles_scope_normalized_name"),
        UniqueConstraint("id", "scope", name="uq_roles_id_scope"),
    )


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    role_scope: Mapped[str] = mapped_column(String(8))
    permission_scope: Mapped[str] = mapped_column(String(8))
    __table_args__ = (
        ForeignKeyConstraint(["role_id", "role_scope"], ["roles.id", "roles.scope"], ondelete=CASCADE),
        ForeignKeyConstraint(["permission_id", "permission_scope"], ["permissions.id", "permissions.scope"], ondelete="RESTRICT"),
        CheckConstraint("role_scope = permission_scope", name="scope_match"),
    )


class SystemRoleAssignment(Base):
    __tablename__ = "system_role_assignments"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete=CASCADE), primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    role_scope: Mapped[str] = mapped_column(String(8), server_default="system")
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    assigned_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(["role_id", "role_scope"], ["roles.id", "roles.scope"], ondelete="RESTRICT"),
        CheckConstraint("role_scope = 'system'", name="system_scope"),
    )


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text, unique=True)


class Domain(Base):
    __tablename__ = "domains"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text, unique=True)


class Project(TimestampMixin, Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    phase: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id"))
    domain_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("domains.id"))
    project_manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    start_date: Mapped[datetime | None]
    config_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    authz_epoch: Mapped[int] = mapped_column(BigInteger, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        CheckConstraint("status in ('active','inactive','archived')", name="status"),
        Index("uq_projects_name_lower", text("lower(name)"), unique=True, postgresql_where=text("deleted_at is null")),
        Index("ix_projects_status", "status"),
    )


class ProjectPhase(Base):
    """One place in a project's plan (migration 0021): a name, an order, roles and workflows; no state (migration 0026)."""

    __tablename__ = "project_phases"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete=CASCADE))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    position: Mapped[int] = mapped_column(Integer)
    follows_previous: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    # true: only the roles in project_phase_roles, the workflow's creator and view-all holders see its workflows (migration 0025)
    role_restricted: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_phases_project_id_id"),
        UniqueConstraint("project_id", "position", name="uq_project_phases_position", deferrable=True, initially="DEFERRED"),
        CheckConstraint("position >= 1", name="position"),
        Index("uq_project_phases_name_lower", "project_id", text("lower(name)"), unique=True),
    )


class ProjectPhaseDependency(Base):
    """`phase_id` waits for `depends_on_phase_id`; both belong to `project_id` (composite foreign keys)."""

    __tablename__ = "project_phase_dependencies"
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    phase_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    depends_on_phase_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_dependencies_phase",
            ondelete=CASCADE,
        ),
        ForeignKeyConstraint(
            ["project_id", "depends_on_phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_dependencies_depends_on",
            ondelete=CASCADE,
        ),
        CheckConstraint("phase_id <> depends_on_phase_id", name="not_self"),
        Index("ix_phase_dependencies_project", "project_id"),
    )


class ProjectPhaseWorkflow(Base):
    """A workflow of a phase (migration 0022): its place in the phase."""

    __tablename__ = "project_phase_workflows"
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    phase_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_workflows_phase",
            ondelete=CASCADE,
        ),
        ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflows.project_id", "workflows.id"],
            name="fk_phase_workflows_workflow",
            ondelete=CASCADE,
        ),
        Index("ix_phase_workflows_workflow", "project_id", "workflow_id"),
        Index("uq_phase_workflows_workflow", "workflow_id", unique=True),  # a workflow lives in one phase (migration 0025)
    )


class ProjectPhaseRole(Base):
    """A project role of a phase (migration 0025): who sees the workflows in it."""

    __tablename__ = "project_phase_roles"
    phase_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    role_scope: Mapped[str] = mapped_column(String(8), server_default="project")
    __table_args__ = (
        CheckConstraint("role_scope = 'project'", name="project_scope"),
        ForeignKeyConstraint(
            ["project_id", "phase_id"],
            ["project_phases.project_id", "project_phases.id"],
            name="fk_phase_roles_phase",
            ondelete=CASCADE,
        ),
        ForeignKeyConstraint(
            ["role_id", "role_scope"], ["roles.id", "roles.scope"], ondelete="RESTRICT", name="fk_phase_roles_role"
        ),
        Index("ix_phase_roles_role_id", "role_id"),
    )


class ProjectMembership(Base):
    __tablename__ = "project_memberships"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    functional_role: Mapped[str | None] = mapped_column(Text)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        CheckConstraint("status in ('active','suspended')", name="status"),
        UniqueConstraint("project_id", "user_id", name="uq_project_memberships_project_user"),
        UniqueConstraint("project_id", "id", name="uq_project_memberships_project_id_id"),
    )


class ProjectMemberRole(Base):
    __tablename__ = "project_member_roles"
    membership_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    role_scope: Mapped[str] = mapped_column(String(8), server_default="project")
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    assigned_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "membership_id"], ["project_memberships.project_id", "project_memberships.id"], ondelete=CASCADE
        ),
        ForeignKeyConstraint(["role_id", "role_scope"], ["roles.id", "roles.scope"], ondelete="RESTRICT"),
        CheckConstraint("role_scope = 'project'", name="project_scope"),
    )


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    prefix: Mapped[str] = mapped_column(Text, unique=True)
    secret_hmac: Mapped[bytes]
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    actor_kind: Mapped[str] = mapped_column(String(16))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    action: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    __table_args__ = (
        Index("ix_audit_logs_project_occurred", "project_id", "occurred_at"),
        Index("ix_audit_logs_actor_occurred", "actor_user_id", "occurred_at"),
        Index("ix_audit_logs_action", "action"),
    )
