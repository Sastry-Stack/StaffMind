
from __future__ import annotations

import datetime as dt

import pytest

from src.core.exceptions import Validation
from src.services import timezone as tz

UTC = dt.UTC
NY = "America/New_York"
CH = "America/Chicago"
IST = "Asia/Kolkata"


@pytest.mark.parametrize("name", ["UTC", NY, CH, IST, "Europe/London", "Australia/Sydney"])
def test_valid_iana_zones_accepted(name: str) -> None:
    assert tz.is_valid_timezone(name) is True
    assert tz.normalize_timezone(name) == name


@pytest.mark.parametrize("name", ["", "   ", "Mars/Phobos", "America/Nowhere", "GMT+5", "xyz"])
def test_invalid_zones_rejected(name: str) -> None:
    assert tz.is_valid_timezone(name) is False
    with pytest.raises(Validation):
        tz.normalize_timezone(name)


def test_resolve_falls_back_to_utc() -> None:
    assert tz.resolve_tz_name(None) == "UTC"
    assert tz.resolve_tz_name(_User(None)) == "UTC"
    assert tz.resolve_tz_name(_User("Asia/Kolkata")) == "Asia/Kolkata"
    assert tz.resolve_tz_name(_User("Bad/Zone")) == "UTC"


def test_today_in_tz_differs_by_zone_at_same_instant() -> None:
    now = dt.datetime(2026, 1, 1, 2, 0, tzinfo=UTC)
    assert tz.today_in_tz(NY, now=now) == dt.date(2025, 12, 31)
    assert tz.today_in_tz(IST, now=now) == dt.date(2026, 1, 1)
    assert tz.today_in_tz("UTC", now=now) == dt.date(2026, 1, 1)


def test_today_in_tz_late_evening_ist_still_same_day() -> None:
    now = dt.datetime(2026, 7, 18, 18, 0, tzinfo=UTC)
    assert tz.today_in_tz(IST, now=now) == dt.date(2026, 7, 18)


def test_to_utc_dst_aware_new_york() -> None:
    summer = tz.to_utc(dt.datetime(2026, 7, 1, 14, 30), NY)
    assert summer == dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    winter = tz.to_utc(dt.datetime(2026, 1, 1, 14, 30), NY)
    assert winter == dt.datetime(2026, 1, 1, 19, 30, tzinfo=UTC)


def test_to_utc_half_hour_offset_ist() -> None:
    jul = tz.to_utc(dt.datetime(2026, 7, 1, 14, 30), IST)
    jan = tz.to_utc(dt.datetime(2026, 1, 1, 14, 30), IST)
    assert jul == dt.datetime(2026, 7, 1, 9, 0, tzinfo=UTC)
    assert jan == dt.datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


def test_to_utc_returns_utc_aware() -> None:
    out = tz.to_utc(dt.datetime(2026, 7, 1, 9, 0), IST)
    assert out.tzinfo is not None
    assert out.utcoffset() == dt.timedelta(0)


def test_render_instant_localizes_and_labels_zone() -> None:
    instant = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    ny = tz.render_instant(instant, NY, with_zone=True)
    assert "2:30" in ny and "PM" in ny and "EDT" in ny
    ist = tz.render_instant(instant, IST, with_zone=True)
    assert "IST" in ist


def test_render_instant_zone_abbrev_follows_dst() -> None:
    jan = dt.datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    jul = dt.datetime(2026, 7, 15, 12, 0, tzinfo=UTC)
    assert "EST" in tz.render_instant(jan, NY, with_zone=True)
    assert "EDT" in tz.render_instant(jul, NY, with_zone=True)


def test_render_instant_default_format_is_exact_and_portable() -> None:
    inst = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    assert tz.render_instant(inst, NY, with_zone=False) == "Jul 1, 2026, 2:30 PM"
    midnight = dt.datetime(2026, 7, 1, 4, 0, tzinfo=UTC)
    assert tz.render_instant(midnight, NY, with_zone=False) == "Jul 1, 2026, 12:00 AM"


def test_render_instant_without_zone_has_no_label() -> None:
    instant = dt.datetime(2026, 7, 1, 18, 30, tzinfo=UTC)
    out = tz.render_instant(instant, NY, with_zone=False)
    assert "EDT" not in out and "EST" not in out


def test_render_instant_none_is_dash() -> None:
    assert tz.render_instant(None, NY) == "—"


@pytest.mark.parametrize("zone", [NY, CH, IST, "UTC"])
@pytest.mark.parametrize("local", [
    dt.datetime(2026, 7, 1, 9, 0),
    dt.datetime(2026, 1, 1, 23, 45),
    dt.datetime(2026, 11, 15, 0, 15),
])
def test_local_utc_roundtrip_is_identity(zone: str, local: dt.datetime) -> None:
    import zoneinfo
    as_utc = tz.to_utc(local, zone)
    back = as_utc.astimezone(zoneinfo.ZoneInfo(zone)).replace(tzinfo=None)
    assert back == local


def test_parse_utc_bound_iso_datetime() -> None:
    lo = tz.parse_utc_bound("2026-07-17T18:30:00Z", end_of_day=False)
    assert lo == dt.datetime(2026, 7, 17, 18, 30, tzinfo=UTC)
    hi = tz.parse_utc_bound("2026-07-18T18:29:59.999999+00:00", end_of_day=True)
    assert hi == dt.datetime(2026, 7, 18, 18, 29, 59, 999999, tzinfo=UTC)


def test_parse_utc_bound_bare_date_is_utc_day_edge() -> None:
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


def test_due_day_offset_is_owner_tz_relative_at_the_boundary() -> None:
    from src.services.action_item_service import _due_day_offset

    due = dt.date(2026, 7, 18)
    now = dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC)
    assert _due_day_offset(due, "UTC", now=now) == 0
    assert _due_day_offset(due, "Asia/Kolkata", now=now) == -1


def test_due_day_offset_future() -> None:
    from src.services.action_item_service import _due_day_offset

    now = dt.datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
    assert _due_day_offset(dt.date(2026, 7, 20), "UTC", now=now) == 2


class _User:

    def __init__(self, timezone: str | None) -> None:
        self.timezone = timezone
