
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
    w.account_a1.created_at = dt.datetime(2026, 7, 18, 20, 0, tzinfo=UTC)
    w.account_a2.created_at = dt.datetime(2026, 7, 18, 2, 0, tzinfo=UTC)
    await session.flush()

    svc = AccountService(session, actor_for(w.user_exec_a))

    ist_jul19, _ = await svc.list(
        date_from="2026-07-18T18:30:00+00:00",
        date_to="2026-07-19T18:29:59+00:00",
        limit=200,
    )
    ids = {a.id for a in ist_jul19}
    assert w.account_a1.id in ids
    assert w.account_a2.id not in ids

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
    w = seeded_world
    w.account_a1.created_at = dt.datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
    await session.flush()
    svc = AccountService(session, actor_for(w.user_exec_a))
    items, _ = await svc.list(date_from="2026-07-18", date_to="2026-07-18", limit=200)
    assert w.account_a1.id in {a.id for a in items}
