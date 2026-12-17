
from __future__ import annotations

import uuid

import pytest

from src.models.account import AccountStatus
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService

pytestmark = pytest.mark.integration


async def _account(session, actor_for, w, *, name):
    return await AccountService(session, actor_for(w.user_rep_a1)).create(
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
    _, past_total = await svc.list(date_from="2000-01-01", date_to="2000-12-31", limit=200)
    assert past_total == 0
    _, wide_total = await svc.list(date_from="2000-01-01", date_to="2999-12-31", limit=200)
    assert wide_total >= 1


@pytest.mark.asyncio
async def test_unknown_sort_falls_back_safely(session, seeded_world, actor_for):
    w = seeded_world
    await _account(session, actor_for, w, name=f"One {uuid.uuid4().hex[:6]}")
    svc = AccountService(session, actor_for(w.user_rep_a1))
    rows, _ = await svc.list(sort="drop table", order="asc", limit=200)
    assert isinstance(rows, list)


@pytest.mark.asyncio
async def test_owner_filter_scopes_to_that_owner(session, seeded_world, actor_for):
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
    w = seeded_world
    acc = await _account(session, actor_for, w, name=f"Facet {uuid.uuid4().hex[:6]}")
    svc = AccountService(session, actor_for(w.user_rep_a1))

    prospects, _ = await svc.list(status=AccountStatus.PROSPECT, limit=200)
    assert all(a.account_status == AccountStatus.PROSPECT for a in prospects)
    assert any(a.id == acc.id for a in prospects)

    lost, lost_total = await svc.list(status=AccountStatus.LOST, limit=200)
    assert all(a.account_status == AccountStatus.LOST for a in lost)
    assert lost_total == len(lost)
