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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.infrastructure.db.base import Base, TimestampMixin, uuid_pk
from nexus.infrastructure.db.models._common import UUIDT


class Skill(TimestampMixin, Base):
    __tablename__ = "skills"
    id: Mapped[uuid.UUID] = uuid_pk()
    scope: Mapped[str] = mapped_column(String(16))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    owner_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUIDT)
    source_skill_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("skills.id"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    category: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("skill_versions.id", use_alter=True, name="fk_skills_current_version", deferrable=True, initially="DEFERRED")
    )
    has_code: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]
    row_version: Mapped[int] = mapped_column(Integer, server_default="1")
    legacy_id: Mapped[str | None] = mapped_column(Text)
    __mapper_args__ = {"version_id_col": row_version}
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "owner_agent_id"], ["agents.project_id", "agents.id"], ondelete="CASCADE"),
        CheckConstraint("status in ('draft','active','inactive')", name="status"),
        CheckConstraint(
            "(scope='library' and project_id is null and owner_agent_id is null) or "
            "(scope='agent_copy' and project_id is not null and owner_agent_id is not null "
            "and source_skill_id is not null)",
            name="scope_shape",
        ),
        Index(
            "uq_skills_library_name",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("scope='library' and deleted_at is null"),
        ),
        Index("ix_skills_owner", "owner_agent_id"),
    )


class SkillVersion(Base):
    """Immutable content version; only the review fields may change (trigger in migration)."""

    __tablename__ = "skill_versions"
    id: Mapped[uuid.UUID] = uuid_pk()
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    body_sha256: Mapped[str] = mapped_column(String(64))
    frontmatter: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    reviewed: Mapped[bool] = mapped_column(Boolean, server_default="false")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None]
    provenance: Mapped[str | None] = mapped_column(Text)
    conflicts: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUIDT), server_default=text("'{}'"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    __table_args__ = (
        UniqueConstraint("skill_id", "version", name="uq_skill_versions_skill_version"),
        CheckConstraint("not reviewed or (reviewed_by is not null and reviewed_at is not null)", name="review_complete"),
    )


class SkillFile(Base):
    __tablename__ = "skill_files"
    id: Mapped[uuid.UUID] = uuid_pk()
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skill_versions.id", ondelete="CASCADE"))
    file_name: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_uri: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("version_id", "file_name", name="uq_skill_files_version_name"),
        CheckConstraint("size_bytes >= 0", name="size"),
    )


class AgentSkill(Base):
    __tablename__ = "agent_skills"
    agent_id: Mapped[uuid.UUID] = mapped_column(UUIDT, primary_key=True)
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id", ondelete="RESTRICT"), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUIDT)
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    pinned_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("skill_versions.id"))
    preload: Mapped[bool] = mapped_column(Boolean, server_default="false")
    __table_args__ = (ForeignKeyConstraint(["project_id", "agent_id"], ["agents.project_id", "agents.id"], ondelete="CASCADE"),)
