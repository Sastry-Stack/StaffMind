"""DST regression matrix — the boundary cases the whole capability rests on.

Explicitly exercises US spring-forward (2026-03-08, 02:00 EST→03:00 EDT) and
fall-back (2026-11-01, 02:00 EDT→01:00 EST), plus IST (Asia/Kolkata, +5:30, NO
DST — the half-hour control) across every tz primitive: to_utc, today_in_tz,
render_instant, and the owner-tz due/overdue offset. IANA zone names make DST
automatic; these lock it in so a tz-database or refactor regression is caught.
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.services.action_item_service import _due_day_offset
from src.services.timezone import render_instant, to_utc, today_in_tz

UTC = dt.UTC
NY = "America/New_York"
IST = "Asia/Kolkata"

# 2026 US transitions (verifiable against tzdata):
SPRING = dt.date(2026, 3, 8)   # 02:00 EST -> 03:00 EDT (a 23-hour day)
FALL = dt.date(2026, 11, 1)    # 02:00 EDT -> 01:00 EST (a 25-hour day)


# ── to_utc: the local→UTC offset changes across the transition ──────────────

def test_to_utc_across_spring_forward():
    # Before the jump: 01:30 is EST (-5) → 06:30 UTC.
    assert to_utc(dt.datetime(2026, 3, 8, 1, 30), NY) == dt.datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    # After the jump: 03:30 is EDT (-4) -> 07:30 UTC (the wall-clock skipped
    # 02:00-02:59).
    assert to_utc(dt.datetime(2026, 3, 8, 3, 30), NY) == dt.datetime(2026, 3, 8, 7, 30, tzinfo=UTC)


def test_to_utc_across_fall_back():
    # 00:30 is still EDT (-4) -> 04:30 UTC; 03:30 is EST (-5) -> 08:30 UTC.
    edt = to_utc(dt.datetime(2026, 11, 1, 0, 30), NY)
    est = to_utc(dt.datetime(2026, 11, 1, 3, 30), NY)
    assert edt == dt.datetime(2026, 11, 1, 4, 30, tzinfo=UTC)
    assert est == dt.datetime(2026, 11, 1, 8, 30, tzinfo=UTC)


def test_to_utc_ist_has_no_dst():
    # +5:30 in both US-summer and US-winter - IST never shifts.
    jul = to_utc(dt.datetime(2026, 3, 8, 14, 30), IST)
    nov = to_utc(dt.datetime(2026, 11, 1, 14, 30), IST)
    assert jul == dt.datetime(2026, 3, 8, 9, 0, tzinfo=UTC)
    assert nov == dt.datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


# ── render_instant: the zone abbrev flips EST↔EDT on the right side ─────────

def test_render_instant_label_flips_on_transition():
    before = dt.datetime(2026, 3, 8, 5, 0, tzinfo=UTC)   # 00:00 EST (pre-jump)
    after = dt.datetime(2026, 3, 8, 8, 0, tzinfo=UTC)    # 04:00 EDT (post-jump)
    assert "EST" in render_instant(before, NY, with_zone=True)
    assert "EDT" in render_instant(after, NY, with_zone=True)


# ── today_in_tz: the DST day is still one calendar date, resolved correctly ─

def test_today_in_tz_on_transition_days():
    assert today_in_tz(NY, now=dt.datetime(2026, 3, 8, 10, 0, tzinfo=UTC)) == SPRING
    assert today_in_tz(NY, now=dt.datetime(2026, 11, 1, 10, 0, tzinfo=UTC)) == FALL


# ── owner-tz due/overdue holds across the transition + at the IST boundary ──

@pytest.mark.parametrize("zone,now,due,expected", [
    # Fall-back day (25h): a task due that day is still "due today" for a NY owner.
    (NY, dt.datetime(2026, 11, 1, 12, 0, tzinfo=UTC), FALL, 0),
    # Spring-forward day: same.
    (NY, dt.datetime(2026, 3, 8, 12, 0, tzinfo=UTC), SPRING, 0),
    # IST midnight boundary: 2026-07-18 20:00Z is Jul 19 in IST → a Jul-18 due is overdue.
    (IST, dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC), dt.date(2026, 7, 18), -1),
    # …but for the UTC owner at the same instant it is still due today.
    ("UTC", dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC), dt.date(2026, 7, 18), 0),
])
def test_due_offset_matrix(zone, now, due, expected):
    assert _due_day_offset(due, zone, now=now) == expected
