"""Timezone utility — pure unit tests (User Timezone Capability, Core commit 1).

The single source of timezone truth for the platform. Canonical storage is
UTC; this module converts ONLY at the edges (display-out, input-in) and
computes business-day boundaries in a given IANA zone. No DB, no service imports.

Coverage:
  * IANA validation (accept real zones incl. the +5:30 IST half-offset; reject junk)
  * today_in_tz — the calendar day differs by zone at the same instant
  * to_utc — a naive local wall-clock → the correct UTC instant (DST-aware)
  * render_instant — an aware instant shown in a zone, with a DST-correct label
  * round-trip stability — local → UTC → local is identity (no double-conversion)
  * DST transitions (US spring-forward / fall-back) and IST (no DST) correctness
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.core.exceptions import Validation
from src.services import timezone as tz

UTC = dt.UTC
NY = "America/New_York"      # EST (-5) / EDT (-4), observes DST
CH = "America/Chicago"       # CST (-6) / CDT (-5), observes DST
IST = "Asia/Kolkata"         # IST (+5:30), NO DST — the half-hour offset case


# ── IANA validation ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["UTC", NY, CH, IST, "Europe/London", "Australia/Sydney"])
def test_valid_iana_zones_accepted(name: str) -> None:
    assert tz.is_valid_timezone(name) is True
    assert tz.normalize_timezone(name) == name


# NB: bare "EST"/"UTC" ARE in the tz database (legacy fixed-offset zones), so
# they are intentionally NOT in this reject list — the picker offers region
# zones, but validation only needs to reject names the tz db cannot resolve.
@pytest.mark.parametrize("name", ["", "   ", "Mars/Phobos", "America/Nowhere", "GMT+5", "xyz"])
def test_invalid_zones_rejected(name: str) -> None:
    assert tz.is_valid_timezone(name) is False
    with pytest.raises(Validation):
        tz.normalize_timezone(name)


def test_resolve_falls_back_to_utc() -> None:
    # No preference set anywhere → UTC (never crash, never guess).
    assert tz.resolve_tz_name(None) == "UTC"
    assert tz.resolve_tz_name(_User(None)) == "UTC"
    assert tz.resolve_tz_name(_User("Asia/Kolkata")) == "Asia/Kolkata"
    # A stored-but-now-invalid zone degrades to UTC rather than exploding.
    assert tz.resolve_tz_name(_User("Bad/Zone")) == "UTC"


# ── today_in_tz — the calendar day is zone-relative at one instant ──────────

def test_today_in_tz_differs_by_zone_at_same_instant() -> None:
    # 2026-01-01 02:00 UTC:
    #   New York  = 2025-12-31 21:00 EST  → "today" is DEC 31
    #   Kolkata   = 2026-01-01 07:30 IST  → "today" is JAN 1
    now = dt.datetime(2026, 1, 1, 2, 0, tzinfo=UTC)
    assert tz.today_in_tz(NY, now=now) == dt.date(2025, 12, 31)
    assert tz.today_in_tz(IST, now=now) == dt.date(2026, 1, 1)
    assert tz.today_in_tz("UTC", now=now) == dt.date(2026, 1, 1)


def test_today_in_tz_late_evening_ist_still_same_day() -> None:
    # 23:30 IST on Jul 18 == 18:00 UTC Jul 18 — an IST user's "today" is the 18th,
    # even though it will be the 19th in later zones. (The Due-Today case.)
    now = dt.datetime(2026, 7, 18, 18, 0, tzinfo=UTC)
    assert tz.today_in_tz(IST, now=now) == dt.date(2026, 7, 18)


# ── to_utc — naive local wall-clock → correct UTC instant (DST-aware) ───────

def test_to_utc_dst_aware_new_york() -> None:
    # Summer (EDT, -4): 14:30 local → 18:30 UTC
    summer = tz.to_utc(dt.datetime(2026, 7, 1, 14, 30), NY)
    assert summer == dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    # Winter (EST, -5): 14:30 local → 19:30 UTC
    winter = tz.to_utc(dt.datetime(2026, 1, 1, 14, 30), NY)
    assert winter == dt.datetime(2026, 1, 1, 19, 30, tzinfo=UTC)


def test_to_utc_half_hour_offset_ist() -> None:
    # IST is +5:30 and has no DST: 14:30 local → 09:00 UTC year-round.
    jul = tz.to_utc(dt.datetime(2026, 7, 1, 14, 30), IST)
    jan = tz.to_utc(dt.datetime(2026, 1, 1, 14, 30), IST)
    assert jul == dt.datetime(2026, 7, 1, 9, 0, tzinfo=UTC)
    assert jan == dt.datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


def test_to_utc_returns_utc_aware() -> None:
    out = tz.to_utc(dt.datetime(2026, 7, 1, 9, 0), IST)
    assert out.tzinfo is not None
    assert out.utcoffset() == dt.timedelta(0)


# ── render_instant — display an aware instant in a zone, DST-correct label ──

def test_render_instant_localizes_and_labels_zone() -> None:
    instant = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)  # a fixed moment
    # New York in July = EDT (-4) → 14:30 (2:30 PM)
    ny = tz.render_instant(instant, NY, with_zone=True)
    assert "2:30" in ny and "PM" in ny and "EDT" in ny
    # Kolkata = +5:30 → 00:00 next day, IST label
    ist = tz.render_instant(instant, IST, with_zone=True)
    assert "IST" in ist


def test_render_instant_zone_abbrev_follows_dst() -> None:
    jan = dt.datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    jul = dt.datetime(2026, 7, 15, 12, 0, tzinfo=UTC)
    assert "EST" in tz.render_instant(jan, NY, with_zone=True)   # winter
    assert "EDT" in tz.render_instant(jul, NY, with_zone=True)   # summer


def test_render_instant_default_format_is_exact_and_portable() -> None:
    # Locks the default "%b -d, %Y, -I:%M %p" output built WITHOUT glibc-only
    # %-d/%-I (so it renders identically on musl/Windows). Single-digit day and
    # 12h hour must have NO leading zero; midnight is 12 AM, not 00.
    inst = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)  # 14:30 EDT
    assert tz.render_instant(inst, NY, with_zone=False) == "Jul 1, 2026, 2:30 PM"
    midnight = dt.datetime(2026, 7, 1, 4, 0, tzinfo=UTC)  # 00:00 EDT
    assert tz.render_instant(midnight, NY, with_zone=False) == "Jul 1, 2026, 12:00 AM"


def test_render_instant_without_zone_has_no_label() -> None:
    instant = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    out = tz.render_instant(instant, NY, with_zone=False)
    assert "EDT" not in out and "EST" not in out


def test_render_instant_none_is_dash() -> None:
    assert tz.render_instant(None, NY) == "—"


# ── round-trip stability (no double-conversion) ─────────────────────────────

@pytest.mark.parametrize("zone", [NY, CH, IST, "UTC"])
@pytest.mark.parametrize("local", [
    dt.datetime(2026, 7, 1, 9, 0),
    dt.datetime(2026, 1, 1, 23, 45),
    dt.datetime(2026, 11, 15, 0, 15),
])
def test_local_utc_roundtrip_is_identity(zone: str, local: dt.datetime) -> None:
    # local wall-clock → UTC → back to the same wall-clock in that zone.
    import zoneinfo
    as_utc = tz.to_utc(local, zone)
    back = as_utc.astimezone(zoneinfo.ZoneInfo(zone)).replace(tzinfo=None)
    assert back == local


# ── parse_utc_bound — instant-column date-range filter bounds (commit 3) ────

def test_parse_utc_bound_iso_datetime() -> None:
    # The frontend sends UTC instant bounds it computed from the user's local
    # day; they parse straight through.
    lo = tz.parse_utc_bound("2026-07-17T18:30:00Z", end_of_day=False)
    assert lo == dt.datetime(2026, 7, 17, 18, 30, tzinfo=UTC)
    hi = tz.parse_utc_bound("2026-07-18T18:29:59.999999+00:00", end_of_day=True)
    assert hi == dt.datetime(2026, 7, 18, 18, 29, 59, 999999, tzinfo=UTC)


def test_parse_utc_bound_bare_date_is_utc_day_edge() -> None:
    # Legacy / manual: a bare date → UTC day edges (start vs end).
    lo = tz.parse_utc_bound("2026-07-18", end_of_day=False)
    assert lo == dt.datetime(2026, 7, 18, 0, 0, tzinfo=UTC)
    hi = tz.parse_utc_bound("2026-07-18", end_of_day=True)
    assert hi.date() == dt.date(2026, 7, 18) and hi.hour == 23 and hi.minute == 59


def test_parse_utc_bound_empty_is_none() -> None:
    assert tz.parse_utc_bound(None, end_of_day=False) is None
    assert tz.parse_utc_bound("", end_of_day=True) is None
    assert tz.parse_utc_bound("   ", end_of_day=False) is None


def test_parse_utc_bound_naive_datetime_assumed_utc() -> None:
    out = tz.parse_utc_bound("2026-07-18T09:00:00", end_of_day=False)
    assert out == dt.datetime(2026, 7, 18, 9, 0, tzinfo=UTC)


# ── owner-tz Due-Today / Overdue offset (commit 5) ──────────────────────────

def test_due_day_offset_is_owner_tz_relative_at_the_boundary() -> None:
    """The SAME due date + SAME instant yields a DIFFERENT due/overdue bucket
    depending on the OWNER's timezone — the whole point of owner-tz boundaries.
    now = 2026-07-18 20:00 UTC  ==  Jul 18 in UTC, but already Jul 19 in IST."""
    from src.services.action_item_service import _due_day_offset

    due = dt.date(2026, 7, 18)
    now = dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC)
    # UTC owner: today is Jul 18 → due TODAY (offset 0).
    assert _due_day_offset(due, "UTC", now=now) == 0
    # IST owner: today is Jul 19 → due YESTERDAY / overdue (offset -1).
    assert _due_day_offset(due, "Asia/Kolkata", now=now) == -1


def test_due_day_offset_future() -> None:
    from src.services.action_item_service import _due_day_offset

    now = dt.datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
    assert _due_day_offset(dt.date(2026, 7, 20), "UTC", now=now) == 2  # due in 2 days


class _User:
    """Minimal stand-in carrying only a `.timezone` attribute."""

    def __init__(self, timezone: str | None) -> None:
        self.timezone = timezone
