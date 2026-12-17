
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update as sa_update

from src.models.account import Account
from src.models.lead import Lead, SourceChannel
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _lead(session, actor_for, w, channel, *, subject, account_id=None):
    return await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=subject, source_channel=channel,
        region_id=w.region_a1.id, account_id=account_id or w.account_a1.id,
    )


@pytest.mark.asyncio
async def test_sort_by_subject_ascending_and_descending(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    await _lead(session, actor_for, w, ch, subject="Zeta enquiry")
    await _lead(session, actor_for, w, ch, subject="Alpha enquiry")
    await _lead(session, actor_for, w, ch, subject="Mid enquiry")

    svc = LeadService(session, actor_for(w.user_exec_a))
    asc, _ = await svc.list(sort="subject", order="asc", limit=200)
    subs = [x.subject for x in asc]
    assert subs == sorted(subs, key=str.lower)

    desc, _ = await svc.list(sort="subject", order="desc", limit=200)
    subs_d = [x.subject for x in desc]
    assert subs_d == sorted(subs_d, key=str.lower, reverse=True)


@pytest.mark.asyncio
async def test_keyword_search_filters_by_subject(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    uniq = f"Meridian-{uuid.uuid4().hex[:8]}"
    await _lead(session, actor_for, w, ch, subject=f"{uniq} demo request")
    await _lead(session, actor_for, w, ch, subject="Unrelated enquiry")

    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, total = await svc.list(q=uniq[:14], limit=200)
    assert total >= 1
    assert all(uniq[:14].lower() in x.subject.lower() for x in rows)


@pytest.mark.asyncio
async def test_created_date_range_filters(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    await _lead(session, actor_for, w, ch, subject="Fresh lead")

    svc = LeadService(session, actor_for(w.user_exec_a))
    _, past_total = await svc.list(date_from="2000-01-01", date_to="2000-12-31", limit=200)
    assert past_total == 0
    _, wide_total = await svc.list(date_from="2000-01-01", date_to="2999-12-31", limit=200)
    assert wide_total >= 1


@pytest.mark.asyncio
async def test_owner_filter_scopes_to_that_owner(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    mine = await LeadService(session, actor_for(w.user_rep_a1)).create(
        subject=f"Mine-{tag}", source_channel=ch, region_id=w.region_a1.id,
    )
    await LeadService(session, actor_for(w.user_rep_a2)).create(
        subject=f"Theirs-{tag}", source_channel=ch, region_id=w.region_a2.id,
    )

    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, total = await svc.list(owner_user_id=w.user_rep_a1.id, q=tag, limit=50)
    assert total == 1
    assert [x.id for x in rows] == [mine.id]


@pytest.mark.asyncio
async def test_unknown_sort_falls_back_safely(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    await _lead(session, actor_for, w, ch, subject="One lead")
    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(sort="drop table", order="asc", limit=200)
    assert isinstance(rows, list)


@pytest.mark.asyncio
async def test_search_finds_a_lead_by_company_and_by_account_name(
    session, seeded_world, actor_for
):
    import uuid as _uuid

    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    w = seeded_world
    code = f"src{_uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_exec_a))

    token = _uuid.uuid4().hex[:8]
    typed = await svc.create(
        subject="Website enquiry", source_channel=code,
        region_id=w.region_a1.id, company_name=f"Zorblex {token}",
    )
    linked = await svc.create(
        subject="Expansion talk", source_channel=code,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )

    items, total = await svc.list(q=f"Zorblex {token}")
    assert [x.id for x in items] == [typed.id], (total, [x.subject for x in items])

    items, _ = await svc.list(q=w.account_a1.name)
    assert linked.id in [x.id for x in items]

    items, total = await svc.list(q="Website enquiry")
    assert typed.id in [x.id for x in items]
    assert total == len(items)


@pytest.mark.asyncio
async def test_sort_by_account_name_ascending_and_descending(session, seeded_world, actor_for):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)

    accounts = []
    for label in ("Mercury Systems", "Zenith Partners", "Apex Logistics"):
        acct = Account(
            org_id=w.org_a.id,
            name=f"{label} {uuid.uuid4().hex[:6]}",
            normalized_name=f"{label.lower().replace(' ', '')}{uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            owner_user_id=w.user_rep_a1.id,
        )
        session.add(acct)
        accounts.append(acct)
    await session.flush()

    for acct in accounts:
        await _lead(
            session, actor_for, w, ch,
            subject=f"Enquiry from {acct.name}", account_id=acct.id,
        )

    names = {a.id: a.name for a in accounts}
    alphabetical = sorted(names.values(), key=str.lower)
    svc = LeadService(session, actor_for(w.user_exec_a))

    def _mine(rows):
        return [names[x.account_id] for x in rows if x.account_id in names]

    asc, _ = await svc.list(sort="account", order="asc", limit=200)
    assert _mine(asc) == alphabetical

    desc, _ = await svc.list(sort="account", order="desc", limit=200)
    assert _mine(desc) == list(reversed(alphabetical))

    for offset, acct in enumerate(accounts):
        await session.execute(
            sa_update(Lead)
            .where(Lead.account_id == acct.id)
            .values(created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=offset))
        )
    await session.flush()

    insertion_order = [a.name for a in accounts]
    assert insertion_order != alphabetical, (
        "the fixture's insertion order is alphabetical, so the fallback is "
        "indistinguishable from the sorted result and this assertion is dead"
    )

    fallback, _ = await svc.list(sort="not-a-column", order="asc", limit=200)
    assert _mine(fallback) == insertion_order
