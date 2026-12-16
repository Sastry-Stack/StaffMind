"""Account grid — server-side sort + keyword search + a created date-range.

The Accounts listing is the same clean, D365-style grid as Opportunities:
sortable columns (asc/desc), a keyword filter, and a Created date-range with
quick presets. All of it round-trips to the server (never client-side row caps
— Wave-1 rule). This proves AccountService.list honors sort/order/q/date_from/
date_to with Iron-Rule-4 scoping intact.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.account import AccountStatus
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService

pytestmark = pytest.mark.integration


async def _account(session, actor_for, w, *, name):
    return await AccountService(session, actor_for(w.user_rep_a1)).create(
        # Industry is a catalog FK since 2026-08-25; these sort/search cases
        # don't exercise it, so the account is created without one.
        AccountCreate(name=name, region_id=w.region_a1.id)
    )


@pytest.mark.asyncio
async def test_sort_by_name_ascending_and_descending(session, seeded_world, actor_for):
    w = seeded_world
    await _account(session, actor_for, w, name=f"Zeta {uuid.uuid4().hex[:6]}")
    await _account(session, actor_for, w, name=f"Alpha {uuid.uuid4().hex[:6]}")
    await _account(session, actor_for, w, name=f"Mid {uuid.uuid4().hex[:6]}")

    svc = AccountService(session, actor_for(w.user_rep_a1))
    asc, _ = await svc.list(sort="name", order="asc", limit=200)
    names = [a.name for a in asc]
    assert names == sorted(names, key=str.lower)

    desc, _ = await svc.list(sort="name", order="desc", limit=200)
    names_d = [a.name for a in desc]
    assert names_d == sorted(names_d, key=str.lower, reverse=True)


@pytest.mark.asyncio
async def test_keyword_search_filters_by_name(session, seeded_world, actor_for):
    w = seeded_world
    uniq = f"Meridian-{uuid.uuid4().hex[:8]}"
    await _account(session, actor_for, w, name=uniq)
    await _account(session, actor_for, w, name=f"Unrelated {uuid.uuid4().hex[:6]}")

    svc = AccountService(session, actor_for(w.user_rep_a1))
    rows, total = await svc.list(q=uniq[:14], limit=200)
    assert total >= 1
    assert all(uniq[:14].lower() in a.name.lower() for a in rows)


@pytest.mark.asyncio
async def test_created_date_range_filters(session, seeded_world, actor_for):
    w = seeded_world
    await _account(session, actor_for, w, name=f"Fresh {uuid.uuid4().hex[:6]}")

    svc = AccountService(session, actor_for(w.user_rep_a1))
    # A window entirely in the past matches nothing (rows are created "now").
    _, past_total = await svc.list(date_from="2000-01-01", date_to="2000-12-31", limit=200)
    assert past_total == 0
    # A window spanning past→future includes the freshly-created rows.
    _, wide_total = await svc.list(date_from="2000-01-01", date_to="2999-12-31", limit=200)
    assert wide_total >= 1


@pytest.mark.asyncio
async def test_unknown_sort_falls_back_safely(session, seeded_world, actor_for):
    w = seeded_world
    await _account(session, actor_for, w, name=f"One {uuid.uuid4().hex[:6]}")
    svc = AccountService(session, actor_for(w.user_rep_a1))
    # A bogus sort column must not error (no SQL injection surface) — falls back.
    rows, _ = await svc.list(sort="drop table", order="asc", limit=200)
    assert isinstance(rows, list)


@pytest.mark.asyncio
async def test_owner_filter_scopes_to_that_owner(session, seeded_world, actor_for):
    """The Accounts grid's new "Owner" filter — AccountService.list gained
    owner_user_id alongside status/q/date-range. Accounts default owner to
    the creating actor (no override param), so two different actors —
    each in their own region — create the two rows.
    """
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    mine = await AccountService(session, actor_for(w.user_rep_a1)).create(
        AccountCreate(name=f"Mine-{tag}", region_id=w.region_a1.id)
    )
    await AccountService(session, actor_for(w.user_rep_a2)).create(
        AccountCreate(name=f"Theirs-{tag}", region_id=w.region_a2.id)
    )

    svc = AccountService(session, actor_for(w.user_exec_a))
    rows, total = await svc.list(owner_user_id=w.user_rep_a1.id, q=tag, limit=50)
    assert total == 1
    assert [a.id for a in rows] == [mine.id]


@pytest.mark.asyncio
async def test_status_facet_filters(session, seeded_world, actor_for):
    """The grid's Status quick-filter maps to AccountService.list(status=...)."""
    w = seeded_world
    # Newly created accounts default to PROSPECT; flip one to ACTIVE_CUSTOMER.
    acc = await _account(session, actor_for, w, name=f"Facet {uuid.uuid4().hex[:6]}")
    svc = AccountService(session, actor_for(w.user_rep_a1))

    prospects, _ = await svc.list(status=AccountStatus.PROSPECT, limit=200)
    assert all(a.account_status == AccountStatus.PROSPECT for a in prospects)
    assert any(a.id == acc.id for a in prospects)

    # Nothing is LOST in the seed → the filter yields an honest empty page,
    # never leaks rows of other statuses.
    lost, lost_total = await svc.list(status=AccountStatus.LOST, limit=200)
    assert all(a.account_status == AccountStatus.LOST for a in lost)
    assert lost_total == len(lost)
