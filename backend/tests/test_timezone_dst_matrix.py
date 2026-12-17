
from __future__ import annotations

import datetime as dt

import pytest

from src.services.action_item_service import _due_day_offset
from src.services.timezone import render_instant, to_utc, today_in_tz

UTC = dt.UTC
NY = "America/New_York"
IST = "Asia/Kolkata"

SPRING = dt.date(2026, 3, 8)
FALL = dt.date(2026, 11, 1)


def test_to_utc_across_spring_forward():
    assert to_utc(dt.datetime(2026, 3, 8, 1, 30), NY) == dt.datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    assert to_utc(dt.datetime(2026, 3, 8, 3, 30), NY) == dt.datetime(2026, 3, 8, 7, 30, tzinfo=UTC)


def test_to_utc_across_fall_back():
    edt = to_utc(dt.datetime(2026, 11, 1, 0, 30), NY)
    est = to_utc(dt.datetime(2026, 11, 1, 3, 30), NY)
    assert edt == dt.datetime(2026, 11, 1, 4, 30, tzinfo=UTC)
    assert est == dt.datetime(2026, 11, 1, 8, 30, tzinfo=UTC)


def test_to_utc_ist_has_no_dst():
    jul = to_utc(dt.datetime(2026, 3, 8, 14, 30), IST)
    nov = to_utc(dt.datetime(2026, 11, 1, 14, 30), IST)
    assert jul == dt.datetime(2026, 3, 8, 9, 0, tzinfo=UTC)
    assert nov == dt.datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


def test_render_instant_label_flips_on_transition():
    before = dt.datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    after = dt.datetime(2026, 3, 8, 8, 0, tzinfo=UTC)
    assert "EST" in render_instant(before, NY, with_zone=True)
    assert "EDT" in render_instant(after, NY, with_zone=True)


def test_today_in_tz_on_transition_days():
    assert today_in_tz(NY, now=dt.datetime(2026, 3, 8, 10, 0, tzinfo=UTC)) == SPRING
    assert today_in_tz(NY, now=dt.datetime(2026, 11, 1, 10, 0, tzinfo=UTC)) == FALL


@pytest.mark.parametrize("zone,now,due,expected", [
    (NY, dt.datetime(2026, 11, 1, 12, 0, tzinfo=UTC), FALL, 0),
    (NY, dt.datetime(2026, 3, 8, 12, 0, tzinfo=UTC), SPRING, 0),
    (IST, dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC), dt.date(2026, 7, 18), -1),
    ("UTC", dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC), dt.date(2026, 7, 18), 0),
])
def test_due_offset_matrix(zone, now, due, expected):
    assert _due_day_offset(due, zone, now=now) == expected
