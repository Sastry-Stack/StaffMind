
from __future__ import annotations

from datetime import UTC, datetime

SOURCE_CREATED_HEADERS = (
    "createdon", "created_on", "created on", "created_date", "created date",
    "created", "createdate", "create_date",
)


def source_created_from_row(row: dict) -> datetime | None:
    for key in row:
        if (key or "").strip().lower() in SOURCE_CREATED_HEADERS:
            parsed = parse_source_created(row[key])
            if parsed is not None:
                return parsed
    return None


def parse_source_created(raw: object) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        parsed = raw
    else:
        text = str(raw).strip()
        if not text:
            return None
        text = text.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    parsed = parsed.astimezone(UTC)
    if parsed > datetime.now(UTC):
        return None
    return parsed


def apply_source_created(entity: object, when: datetime | None) -> None:
    if when is not None:
        entity.created_at = when
