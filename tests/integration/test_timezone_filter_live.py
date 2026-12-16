"""Date-range filter on an INSTANT column uses UTC-instant bounds (Core commit 3).

Guardrail: a filter on created_at (an INSTANT) must compare the raw timestamptz
against UTC-instant bounds the client derived from the user's LOCAL day — NOT a
UTC-day cast, which would put a late-evening record on the wrong day. Calendar-
date columns (close_date, due_date) and fiscal-period filters are unaffected
(they are not routed through this path).
"""

from __future__ import annotations

import datetime as dt

import pytest

from src.services.account_service import AccountService

pytestmark = pytest.mark.integration
UTC = dt.UTC


@pytest.mark.asyncio
async def test_created_at_filter_uses_instant_bounds_not_utc_day(
    session, seeded_world, actor_for
):
    w = seeded_world
    # Two instants that land on DIFFERENT calendar days in IST (+5:30):
    #   20:00 UTC Jul 18  ->  01:30 IST Jul 19
    #   02:00 UTC Jul 18  ->  07:30 IST Jul 18
    w.account_a1.created_at = dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC)
    w.account_a2.created_at = dt.datetime(2026, 7, 18, 2, 0, tzinfo=UTC)
    await session.flush()

    svc = AccountService(session, actor_for(w.user_exec_a))  # exec sees all regions

    # An IST user filtering their day "Jul 19" → the client sends that day's UTC
    # bounds [Jul 18 18:30Z, Jul 19 18:29:59Z].
    ist_jul19, _ = await svc.list(
        date_from="2026-07-18T18:30:00+00:00",
        date_to="2026-07-19T18:29:59+00:00",
        limit=200,
    )
    ids = {a.id for a in ist_jul19}
    assert w.account_a1.id in ids       # 20:00Z is IST Jul 19 ✓
    # 02:00Z is IST Jul 18 — a UTC-day cast would wrongly include it here:
    assert w.account_a2.id not in ids

    # The SAME records under a UTC day "Jul 18" [00:00Z, 23:59:59Z] → BOTH.
    utc_jul18, _ = await svc.list(
        date_from="2026-07-18T00:00:00+00:00",
        date_to="2026-07-18T23:59:59+00:00",
        limit=200,
    )
    ids2 = {a.id for a in utc_jul18}
    assert w.account_a1.id in ids2 and w.account_a2.id in ids2


@pytest.mark.asyncio
async def test_bare_date_bound_still_works_backward_compatible(
    session, seeded_world, actor_for
):
    # A legacy caller passing a bare yyyy-mm-dd still filters (UTC day edges).
    w = seeded_world
    w.account_a1.created_at = dt.datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
    await session.flush()
    svc = AccountService(session, actor_for(w.user_exec_a))
    items, _ = await svc.list(date_from="2026-07-18", date_to="2026-07-18", limit=200)
    assert w.account_a1.id in {a.id for a in items}
