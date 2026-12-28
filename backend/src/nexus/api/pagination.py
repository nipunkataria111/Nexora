import base64
from datetime import datetime
from typing import Any
from uuid import UUID

from nexus.core.errors import ValidationFailedError


def encode_cursor(ts: datetime, id_: UUID) -> str:
    return base64.urlsafe_b64encode(f"{ts.isoformat()}|{id_}".encode()).decode()


def decode_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if not cursor:
        return None
    try:
        ts, id_ = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(ts), UUID(id_)
    except (ValueError, UnicodeError):
        raise ValidationFailedError("invalid cursor") from None


def page(items: list[Any], limit: int, ts_of, id_of) -> dict[str, Any]:
    more = len(items) > limit
    items = items[:limit]
    nxt = encode_cursor(ts_of(items[-1]), id_of(items[-1])) if more and items else None
    return {"items": items, "page": {"limit": limit, "nextCursor": nxt}}
