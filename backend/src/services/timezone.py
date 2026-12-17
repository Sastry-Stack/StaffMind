
from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from src.core.exceptions import Validation

DEFAULT_TZ = "UTC"

_DISPLAY_FMT = "%b %-d, %Y, %-I:%M %p"


def _render_default(local: _dt.datetime) -> str:
    hour12 = local.hour % 12 or 12
    ampm = "AM" if local.hour < 12 else "PM"
    return (
        f"{local.strftime('%b')} {local.day}, {local.year}, "
        f"{hour12}:{local.minute:02d} {ampm}"
    )


@lru_cache(maxsize=1)
def _known_zones() -> frozenset[str]:
    return frozenset(available_timezones())


@lru_cache(maxsize=512)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def is_valid_timezone(name: str | None) -> bool:
    if not name or not name.strip():
        return False
    candidate = name.strip()
    if candidate not in _known_zones():
        return False
    try:
        _zone(candidate)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def normalize_timezone(name: str | None) -> str:
    if not is_valid_timezone(name):
        raise Validation(
            f"{name!r} is not a valid IANA timezone (e.g. 'America/New_York', "
            "'Asia/Kolkata', 'UTC')."
        )
    return name.strip()  # type: ignore[union-attr]


def resolve_tz_name(source: Any | None) -> str:
    name: str | None
    if source is None:
        name = None
    elif isinstance(source, str):
        name = source
    else:
        name = getattr(source, "timezone", None)
    return name.strip() if (name and is_valid_timezone(name)) else DEFAULT_TZ


def resolve_tz(source: Any | None) -> ZoneInfo:
    return _zone(resolve_tz_name(source))


def _as_zone(tz: str | ZoneInfo) -> ZoneInfo:
    return tz if isinstance(tz, ZoneInfo) else _zone(resolve_tz_name(tz))


def today_in_tz(tz: str | ZoneInfo, *, now: _dt.datetime | None = None) -> _dt.date:
    moment = now or _dt.datetime.now(_dt.UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.UTC)
    return moment.astimezone(_as_zone(tz)).date()


def to_utc(local: _dt.datetime, tz: str | ZoneInfo) -> _dt.datetime:
    zone = _as_zone(tz)
    aware = local.replace(tzinfo=zone) if local.tzinfo is None else local
    return aware.astimezone(_dt.UTC)


def parse_utc_bound(value: str | None, *, end_of_day: bool) -> _dt.datetime | None:
    if not value or not value.strip():
        return None
    raw = value.strip()
    if "T" in raw or " " in raw:
        dt = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.replace(tzinfo=_dt.UTC) if dt.tzinfo is None else dt.astimezone(_dt.UTC)
    day = _dt.date.fromisoformat(raw)
    edge = _dt.time.max if end_of_day else _dt.time.min
    return _dt.datetime.combine(day, edge, tzinfo=_dt.UTC)


def render_instant(
    instant: _dt.datetime | None,
    tz: str | ZoneInfo,
    *,
    with_zone: bool = True,
    fmt: str = _DISPLAY_FMT,
) -> str:
    if instant is None:
        return "—"
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=_dt.UTC)
    zone = _as_zone(tz)
    local = instant.astimezone(zone)
    text = _render_default(local) if fmt == _DISPLAY_FMT else local.strftime(fmt)
    if with_zone:
        text = f"{text} {local.tzname()}"
    return text


def zone_abbrev(tz: str | ZoneInfo, at: _dt.datetime | None = None) -> str:
    moment = at or _dt.datetime.now(_dt.UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.UTC)
    return moment.astimezone(_as_zone(tz)).tzname() or ""
