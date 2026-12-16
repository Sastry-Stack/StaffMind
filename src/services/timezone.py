"""Timezone — the ONE source of timezone truth (User Timezone Capability).

Architectural law (see docs/transformation/TIMEZONE-FINAL-REVIEW.md):
  * Canonical storage is UTC. Nothing here changes what is stored.
  * Convert ONLY at the edges — display-out and input-in.
  * Three temporal types, three treatments:
      - INSTANT (a moment): store UTC · display in a zone · input local→UTC.
      - CALENDAR DATE (a day): never converted (handled by callers, not here).
      - FISCAL/REVENUE: org fiscal calendar — never user-tz (never touches this).
  * IANA zone NAMES only (e.g. 'America/New_York'), never fixed offsets — so
    DST is applied automatically by the stdlib `zoneinfo` database (`tzdata`).

Pure module: stdlib only (`zoneinfo`), no DB, no service imports. Callers that
have a User/actor pass it to `resolve_tz*`; server-rendered surfaces
(notifications, exports, audit) use `render_instant`; business-day boundaries
use `today_in_tz`; input controls use `to_utc`.
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from src.core.exceptions import Validation

#: Canonical fallback when no valid preference is resolvable. Never guess.
DEFAULT_TZ = "UTC"

# Default display format for a localized instant: "Jul 1, 2026, 2:30 PM".
# NB: %-d / %-I are glibc-only. render_instant renders the default WITHOUT them
# (see _render_default) so output is identical on musl/Windows; the sentinel
# lets a caller still pass a custom strftime string.
_DISPLAY_FMT = "%b %-d, %Y, %-I:%M %p"


def _render_default(local: _dt.datetime) -> str:
    """Portable "Jul 1, 2026, 2:30 PM" — no glibc-only %-d/%-I, so it renders
    identically on any libc (the docstring promise that render never breaks)."""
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
    """Cached ZoneInfo. Raises ZoneInfoNotFoundError for an unknown name."""
    return ZoneInfo(name)


def is_valid_timezone(name: str | None) -> bool:
    """True iff `name` is a resolvable IANA zone (via the tz database)."""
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
    """Validate + return the IANA name, or raise Validation. Use when SETTING a
    preference (fail-closed on junk); use `resolve_tz_name` when READING one."""
    if not is_valid_timezone(name):
        raise Validation(
            f"{name!r} is not a valid IANA timezone (e.g. 'America/New_York', "
            "'Asia/Kolkata', 'UTC')."
        )
    return name.strip()  # type: ignore[union-attr]


def resolve_tz_name(source: Any | None) -> str:
    """Read a timezone NAME from a User/actor (or a bare string), falling back
    to UTC. Tolerant by design — a stored value that later became invalid must
    degrade to UTC, never raise into a read path."""
    name: str | None
    if source is None:
        name = None
    elif isinstance(source, str):
        name = source
    else:
        name = getattr(source, "timezone", None)
    return name.strip() if (name and is_valid_timezone(name)) else DEFAULT_TZ


def resolve_tz(source: Any | None) -> ZoneInfo:
    """As `resolve_tz_name`, but returns the ZoneInfo object."""
    return _zone(resolve_tz_name(source))


def _as_zone(tz: str | ZoneInfo) -> ZoneInfo:
    return tz if isinstance(tz, ZoneInfo) else _zone(resolve_tz_name(tz))


def today_in_tz(tz: str | ZoneInfo, *, now: _dt.datetime | None = None) -> _dt.date:
    """The current CALENDAR DATE in `tz` — the correct basis for 'today' /
    'due today' / 'overdue'. `now` (an aware instant) is injectable so tests can
    freeze the clock; defaults to the real UTC now."""
    moment = now or _dt.datetime.now(_dt.UTC)
    if moment.tzinfo is None:  # treat a naive 'now' as UTC (defensive)
        moment = moment.replace(tzinfo=_dt.UTC)
    return moment.astimezone(_as_zone(tz)).date()


def to_utc(local: _dt.datetime, tz: str | ZoneInfo) -> _dt.datetime:
    """Interpret a NAIVE local wall-clock `local` as being in `tz` and return
    the equivalent tz-aware UTC instant. This is the input-in edge: a datetime
    the user TYPED in their own zone → the UTC we store.

    (If `local` is already tz-aware it is simply converted to UTC — never
    double-shifted.)"""
    zone = _as_zone(tz)
    aware = local.replace(tzinfo=zone) if local.tzinfo is None else local
    return aware.astimezone(_dt.UTC)


def parse_utc_bound(value: str | None, *, end_of_day: bool) -> _dt.datetime | None:
    """Parse a date-range filter bound on an INSTANT column into a UTC instant.

    The client sends bounds it has ALREADY converted to UTC from the user's
    local day (see the frontend `instantRangeToUtc`), so the common path is a
    full ISO-8601 datetime. A bare 'YYYY-MM-DD' is tolerated (legacy / manual
    API use) and treated as a UTC day edge — start-of-day for the lower bound,
    end-of-day for the upper. Returns None for empty. Naive datetimes are
    assumed UTC (canonical). This is for INSTANT columns only — calendar-date
    columns (close_date, due_date) are compared as-is and must NOT use this."""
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
    """Format an aware (UTC) INSTANT for display in `tz` — the display-out edge
    used by server-rendered surfaces (notifications, exports, audit) that have
    no browser. Appends the DST-correct zone abbreviation (EST/EDT/IST) when
    `with_zone`. Returns '—' for None. Never raises into a render path."""
    if instant is None:
        return "—"
    if instant.tzinfo is None:  # a naive value is assumed UTC (canonical)
        instant = instant.replace(tzinfo=_dt.UTC)
    zone = _as_zone(tz)
    local = instant.astimezone(zone)
    text = _render_default(local) if fmt == _DISPLAY_FMT else local.strftime(fmt)
    if with_zone:
        text = f"{text} {local.tzname()}"
    return text


def zone_abbrev(tz: str | ZoneInfo, at: _dt.datetime | None = None) -> str:
    """The DST-correct abbreviation for `tz` at instant `at` (e.g. EST vs EDT).
    Defaults to now."""
    moment = at or _dt.datetime.now(_dt.UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.UTC)
    return moment.astimezone(_as_zone(tz)).tzname() or ""
