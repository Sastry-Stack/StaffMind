"""Filter opportunities by their PRIMARY contact (2026-12-09).

The Contact column on the Opportunities grid had a sort arrow and no funnel:
every other entity column could be narrowed, that one could not.

Two things are worth pinning rather than assuming:

1. The filter narrows on `primary_contact_id` — the person the column SHOWS.
   It is deliberately not "any contact who ever touched this deal": a funnel
   in a column header must answer a question about that column, or it quietly
   returns rows whose visible cell does not match what was asked for.

2. A deal with NO primary contact matches no contact filter. That is not an
   edge case here — it is every imported D365 deal (620 of 620 in the local
   parity database carry none), so the absence is the common path and the
   behaviour has to be deliberate rather than discovered in production.

As with the region filter, the filter composes with Iron-Rule-4 scope instead
of standing in for it, which is asserted with a still-region-scoped actor.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="C", code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _contact(session, w, *, account_id, last_name):
    c = Contact(
        org_id=w.org_a.id, account_id=account_id,
        first_name="Pat", last_name=last_name,
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        owner_user_id=w.user_rep_a1.id,
    )
    session.add(c)
    await session.flush()
    return c


async def _opp(session, actor_for, w, off, *, name, contact_id=None,
               account_id=None, region=None):
    return await OpportunityService(session, actor_for(w.user_exec_a)).create(
        name=name,
        account_id=account_id or w.account_a1.id,
        service_offering_id=off.id,
        region_id=(region or w.region_a1).id,
        primary_contact_id=contact_id,
        tcv_currency="USD",
        tcv_amount=Decimal("50000"),
        expected_close_date=date.today() + timedelta(days=30),
        probability_pct=40,
    )


@pytest.mark.asyncio
async def test_a_deal_is_returned_for_its_own_contact_and_not_another(
    session, seeded_world, actor_for
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"One{tag}")
    c2 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"Two{tag}")
    o1 = await _opp(session, actor_for, w, off, name=f"D1-{tag}", contact_id=c1.id)
    o2 = await _opp(session, actor_for, w, off, name=f"D2-{tag}", contact_id=c2.id)

    svc = OpportunityService(session, actor_for(w.user_exec_a))

    only1, total1 = await svc.list(primary_contact_id=c1.id, limit=200)
    ids1 = {o.id for o in only1}
    assert o1.id in ids1
    assert o2.id not in ids1
    assert total1 == len(only1)

    only2, _ = await svc.list(primary_contact_id=c2.id, limit=200)
    assert o2.id in {o.id for o in only2}
    assert o1.id not in {o.id for o in only2}


@pytest.mark.asyncio
async def test_two_contacts_return_both_deals(session, seeded_world, actor_for):
    """Multi-select is the point — the funnel is a picker, not a radio."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"M1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"M2{tag}")
    o1 = await _opp(session, actor_for, w, off, name=f"M1-{tag}", contact_id=c1.id)
    o2 = await _opp(session, actor_for, w, off, name=f"M2-{tag}", contact_id=c2.id)

    svc = OpportunityService(session, actor_for(w.user_exec_a))
    both, total = await svc.list(primary_contact_id=[c1.id, c2.id], limit=200)
    assert {o1.id, o2.id} <= {o.id for o in both}
    assert total == len(both)


@pytest.mark.asyncio
async def test_a_deal_with_no_primary_contact_matches_no_contact_filter(
    session, seeded_world, actor_for
):
    """The common path, not an edge case — every imported deal looks like this.

    The positive half is what makes the assertion mean something: the deal is
    still perfectly visible UNFILTERED, so this is an absence from one filtered
    view rather than a deal that has gone missing from the pipeline.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"N{tag}")
    orphan = await _opp(session, actor_for, w, off, name=f"NOC-{tag}", contact_id=None)

    svc = OpportunityService(session, actor_for(w.user_exec_a))

    unfiltered, _ = await svc.list(limit=200)
    assert orphan.id in {o.id for o in unfiltered}

    filtered, _ = await svc.list(primary_contact_id=c1.id, limit=200)
    assert orphan.id not in {o.id for o in filtered}


@pytest.mark.asyncio
async def test_the_filter_never_widens_region_scope(
    session, seeded_world, actor_for
):
    """A scoped actor filtering on a contact in a region they cannot see gets
    nothing — the contact filter narrows WITHIN Iron-Rule-4 scope."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"S{tag}")
    o2 = await _opp(
        session, actor_for, w, off, name=f"S-{tag}", contact_id=c2.id,
        account_id=w.account_a2.id, region=w.region_a2,
    )

    scoped = OpportunityService(session, actor_for(w.user_pre_sales_a1))
    rows, total = await scoped.list(primary_contact_id=c2.id, limit=200)
    assert [o.id for o in rows] == []
    assert total == 0

    unscoped, _ = await OpportunityService(
        session, actor_for(w.user_exec_a)
    ).list(primary_contact_id=c2.id, limit=200)
    assert o2.id in {o.id for o in unscoped}


@pytest.mark.asyncio
async def test_the_summary_agrees_with_the_filtered_list(
    session, seeded_world, actor_for
):
    """A breakdown and the list it drills into must describe the same deals."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"Q{tag}")
    await _opp(session, actor_for, w, off, name=f"Q1-{tag}", contact_id=c1.id)
    await _opp(session, actor_for, w, off, name=f"Q2-{tag}", contact_id=c1.id)

    svc = OpportunityService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(primary_contact_id=c1.id, limit=200)
    summary = await svc.summarize(group_by="stage", primary_contact_id=c1.id)
    assert summary["totals"]["count"] == len(rows)


# ── The contacts `id` filter that makes a saved contact filter readable ─────


@pytest.mark.asyncio
async def test_contacts_can_be_fetched_by_a_list_of_ids(
    session, seeded_world, actor_for
):
    """Without this, a saved view reloads its contact filter as bare uuids.

    The Contact funnel stores IDS. Reopening a saved view has to turn them back
    into names, which is one lookup by id — the same thing the accounts list
    has offered all along.
    """
    from src.services.contact_service import ContactService

    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"I1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"I2{tag}")
    c3 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"I3{tag}")

    svc = ContactService(session, actor_for(w.user_exec_a))
    rows, total = await svc.list(contact_id=[c1.id, c2.id], limit=200)
    ids = {r["id"] for r in rows}
    assert ids == {c1.id, c2.id}
    assert c3.id not in ids
    assert total == 2
