import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Integer, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

UUIDT = UUID(as_uuid=True)
PROJ_FK = "projects.id"


def fk_uuid(target: str, *, nullable: bool = False, ondelete: str | None = None, index: bool = False):
    return mapped_column(UUIDT, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)


def row_version() -> Mapped[int]:
    return mapped_column(Integer, server_default="1")


NOW = text("now()")
__all__ = ["UUIDT", "PROJ_FK", "fk_uuid", "row_version", "NOW", "uuid", "datetime", "Decimal"]
