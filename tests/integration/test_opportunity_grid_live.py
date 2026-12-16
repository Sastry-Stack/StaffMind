"""Opportunity grid — server-side sort + keyword search (the clean listing).

The daily muscle is the Opportunity grid (their D365 screenshot): sortable
columns (asc/desc) + a keyword filter. The list endpoint/service must sort and
search on the server (never client-side row caps — Wave-1 rule). This proves
the service honors sort/order/q with Iron-Rule-4 scoping intact.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import update as sa_update

from src.models.account import Account
from src.models.opportunity import CloseOutcome, Opportunity
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="G", code=f"G-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _opp(session, actor_for, w, off, *, name, tcv, close, account_id=None):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=name,
        account_id=account_id or w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal(tcv),
        expected_close_date=close,
        probability_pct=40,
        has_promise=True,
    )


@pytest.mark.asyncio
async def test_sort_by_tcv_ascending_and_descending(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, name="Zeta", tcv="300000", close=date(2026, 9, 1))
    await _opp(session, actor_for, w, off, name="Alpha", tcv="100000", close=date(2026, 7, 1))
    await _opp(session, actor_for, w, off, name="Mid", tcv="200000", close=date(2026, 8, 1))

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    asc, _ = await svc.list(sort="tcv", order="asc", limit=50)
    amounts = [o.tcv_amount for o in asc]
    assert amounts == sorted(amounts)

    desc, _ = await svc.list(sort="tcv", order="desc", limit=50)
    amounts_d = [o.tcv_amount for o in desc]
    assert amounts_d == sorted(amounts_d, reverse=True)


@pytest.mark.asyncio
async def test_sort_by_name(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, name="Yankee", tcv="10", close=date(2026, 9, 1))
    await _opp(session, actor_for, w, off, name="Bravo", tcv="20", close=date(2026, 9, 1))

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    rows, _ = await svc.list(sort="name", order="asc", limit=50)
    names = [o.name for o in rows]
    assert names == sorted(names, key=str.lower)


@pytest.mark.asyncio
async def test_keyword_search_filters_by_name(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    uniq = f"Meridian-{uuid.uuid4().hex[:6]}"
    await _opp(session, actor_for, w, off, name=uniq, tcv="1000", close=date(2026, 9, 1))
    await _opp(session, actor_for, w, off, name="Unrelated Deal", tcv="1000", close=date(2026, 9, 1))

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    rows, total = await svc.list(q=uniq[:12], limit=50)
    assert total == 1
    assert all(uniq[:12].lower() in o.name.lower() for o in rows)


@pytest.mark.asyncio
async def test_unknown_sort_falls_back_safely(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, name="One", tcv="1", close=date(2026, 9, 1))
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    # A bogus sort column must not error (no SQL injection surface) — falls back.
    rows, _ = await svc.list(sort="drop table", order="asc", limit=50)
    assert isinstance(rows, list)


@pytest.mark.asyncio
async def test_owner_filter_scopes_to_that_owner(session, seeded_world, actor_for):
    """The Opportunities grid's new "Owner" filter (a manager or exec looking
    for "my deals" / a specific rep's deals) — the service already supported
    owner_user_id; this pins the behavior before the router exposes it.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    exec_actor = actor_for(w.user_exec_a)
    mine = await OpportunityService(session, exec_actor).create(
        name=f"Mine-{tag}", account_id=w.account_a1.id, service_offering_id=off.id,
        region_id=w.region_a1.id, tcv_currency="USD", tcv_amount=Decimal("10"),
        expected_close_date=date(2026, 9, 1), probability_pct=40, has_promise=True,
        owner_user_id=w.user_rep_a1.id,
    )
    theirs = await OpportunityService(session, exec_actor).create(
        name=f"Theirs-{tag}", account_id=w.account_a1.id, service_offering_id=off.id,
        region_id=w.region_a1.id, tcv_currency="USD", tcv_amount=Decimal("10"),
        expected_close_date=date(2026, 9, 1), probability_pct=40, has_promise=True,
        owner_user_id=w.user_rep_a2.id,
    )

    rows, total = await OpportunityService(session, exec_actor).list(
        owner_user_id=w.user_rep_a1.id, q=tag, limit=50,
    )
    assert total == 1
    assert [o.id for o in rows] == [mine.id]
    assert mine.id != theirs.id


@pytest.mark.asyncio
async def test_open_only_excludes_closed_deals(session, seeded_world, actor_for):
    """Closed deals keep their last open stage (OppStage has no closed member),
    so the grid's open-stage facet must scope to genuinely-open deals via
    ``open_only`` — otherwise a "closing" filter surfaces already-won deals.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    open_opp = await _opp(session, actor_for, w, off, name=f"Open-{tag}", tcv="10", close=date(2026, 9, 1))
    won_opp = await _opp(session, actor_for, w, off, name=f"Won-{tag}", tcv="20", close=date(2026, 9, 1))
    # Land the win directly on the row — both rows share the same stage.
    won_opp.close_outcome = CloseOutcome.WON
    await session.flush()

    svc = OpportunityService(session, actor_for(w.user_rep_a1))

    # No open_only → both rows returned for that stage.
    both, _ = await svc.list(stage=open_opp.stage, q=tag, limit=50)
    ids = {o.id for o in both}
    assert {open_opp.id, won_opp.id} <= ids

    # open_only → the won deal drops out; the open one stays.
    only_open, _ = await svc.list(stage=open_opp.stage, q=tag, open_only=True, limit=50)
    open_ids = {o.id for o in only_open}
    assert open_opp.id in open_ids
    assert won_opp.id not in open_ids
    assert all(o.close_outcome is None for o in only_open)

    # The outcome path (close_outcome) returns exactly the won deal.
    won_rows, _ = await svc.list(close_outcome=CloseOutcome.WON, q=tag, limit=50)
    assert [o.id for o in won_rows] == [won_opp.id]


@pytest.mark.asyncio
async def test_search_finds_a_deal_by_its_account_name(session, seeded_world, actor_for):
    """The Opportunities box offers "deal name or account", and the account half
    was missing: `q` matched only name + short_id, so searching a customer's
    name returned nothing.

    That mattered because the page filters ONE 200-row fetch in memory — past
    row 200 a deal could not be searched, selected or opened at all, even
    though its own endpoint returned it fine.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    # A deal whose NAME shares nothing with its account's name.
    deal = await _opp(
        session, actor_for, w, off,
        name=f"Zzz{tag} platform work", tcv="150000", close=date(2026, 9, 1),
    )
    svc = OpportunityService(session, actor_for(w.user_rep_a1))

    # Found by the ACCOUNT's name, which appears nowhere in the deal name.
    rows, total = await svc.list(q=w.account_a1.name, limit=50)
    assert deal.id in [o.id for o in rows], (total, [o.name for o in rows])
    # The count stays honest — an EXISTS must not duplicate rows into the total.
    assert total == len(rows)

    # Name search and short_id search still work.
    by_name, _ = await svc.list(q=f"Zzz{tag}", limit=50)
    assert [o.id for o in by_name] == [deal.id]
    by_short, _ = await svc.list(q=deal.short_id, limit=50)
    assert deal.id in [o.id for o in by_short]


@pytest.mark.asyncio
async def test_sort_by_account_name_ascending_and_descending(session, seeded_world, actor_for):
    """UAT: the Account column sorts A-Z / Z-A.

    The grid shows the customer's NAME, but the row carries only `account_id`,
    so this sort is the scalar subquery in `_SORT_EXPRESSIONS` rather than a
    column on `opportunities`.

    The three names are deliberately out of step with BOTH the insertion order
    and its reverse. That matters more than it looks: an unrecognised sort key
    falls back to `created_at` instead of erroring, so a version of this test
    whose alphabetical order happened to match insertion order would pass just
    as happily against a build where the sort was never wired at all.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)

    # Insertion order M, Z, A -> created asc (M,Z,A) and desc (A,Z,M) both
    # differ from alphabetical (A,M,Z).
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
        await _opp(
            session, actor_for, w, off,
            name=f"Deal for {acct.name}", tcv="1000",
            close=date(2026, 9, 1), account_id=acct.id,
        )

    names = {a.id: a.name for a in accounts}
    alphabetical = sorted(names.values(), key=str.lower)
    svc = OpportunityService(session, actor_for(w.user_rep_a1))

    def _mine(rows):
        # A subsequence, so unrelated seeded deals cannot break the assertion.
        return [names[o.account_id] for o in rows if o.account_id in names]

    asc, _ = await svc.list(sort="account", order="asc", limit=200)
    assert _mine(asc) == alphabetical

    desc, _ = await svc.list(sort="account", order="desc", limit=200)
    assert _mine(desc) == list(reversed(alphabetical))

    # Guarding the guard: prove the fallback really would answer differently,
    # so this test can actually fail if the sort key stops being recognised.
    #
    # The timestamps are staggered FIRST, for the reason written out in the
    # lead-grid twin: `created_at` is `server_default=func.now()`, and
    # PostgreSQL's `now()` is the TRANSACTION timestamp, so all three deals
    # created above share one value and the fallback order is arbitrary. One
    # of the six permutations is alphabetical, which made this assertion fail
    # roughly one run in six. With distinct timestamps the fallback is
    # deterministic and the assertion can be POSITIVE — "not alphabetical" is
    # satisfied by every wrong answer as well as the right one.
    for offset, acct in enumerate(accounts):
        await session.execute(
            sa_update(Opportunity)
            .where(Opportunity.account_id == acct.id)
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

@pytest.mark.asyncio
async def test_region_filter_can_express_no_region(session, seeded_world, actor_for):
    """`region_id="unassigned"` must mean IS NULL, not `IN ('unassigned')`.

    SQL `IN` never matches NULL, so without the translation the filter would
    return an empty grid for the largest bucket in the book -- or raise, since
    a non-uuid string cannot bind into a uuid column. This filter is shared by
    the Opportunities grid, the Revenue Attainment region filter and StaffMind's
    `find_records`, so a regression here is visible on three surfaces.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    placed = await _opp(session, actor_for, w, off, name="HasRegion",
                        tcv="100000", close=date(2026, 9, 1))
    # `create` REQUIRES a region; the bulk import leaves the column NULL.
    orphan = await _opp(session, actor_for, w, off, name="NoRegion",
                        tcv="200000", close=date(2026, 9, 1))
    orphan.region_id = None
    await session.flush()

    svc = OpportunityService(session, actor_for(w.user_rep_a1))

    only_unassigned, total = await svc.list(region_id="unassigned", limit=50)
    ids = {o.id for o in only_unassigned}
    assert orphan.id in ids
    assert placed.id not in ids
    assert total == len(ids) >= 1  # the count query agrees with the page

    only_real, _ = await svc.list(region_id=w.region_a1.id, limit=50)
    real_ids = {o.id for o in only_real}
    assert placed.id in real_ids
    assert orphan.id not in real_ids

    # Both halves in ONE filter: "this region OR no region" must OR, not
    # drop the sentinel and silently narrow to the real region.
    both, _ = await svc.list(region_id=[w.region_a1.id, "unassigned"], limit=50)
    both_ids = {o.id for o in both}
    assert {placed.id, orphan.id} <= both_ids

@pytest.mark.asyncio
async def test_router_accepts_the_unassigned_region_drill(session, seeded_world, actor_for):
    """`GET /opportunities?region_id=unassigned` must be a 200, not a 422.

    The service layer has understood the sentinel all along, but the ROUTER
    parsed this param as a strict UUID -- so the Revenue Attainment breakdown
    could render a "Global (Unassigned)" row (the majority of the production
    book) whose drill-through answered 422. The service test above proves the
    predicate; this proves the door is open.
    """
    from fastapi import HTTPException

    from src.routers.opportunities import list_opportunities

    w = seeded_world
    off = await _offering(session, w.org_a.id)
    placed = await _opp(session, actor_for, w, off, name="HasRegion",
                        tcv="100000", close=date(2026, 9, 1))
    orphan = await _opp(session, actor_for, w, off, name="NoRegion",
                        tcv="200000", close=date(2026, 9, 1))
    orphan.region_id = None
    await session.flush()

    actor = actor_for(w.user_rep_a1)

    page = await list_opportunities(actor, session, region_id="unassigned")
    ids = {r.id for r in page.items}
    assert orphan.id in ids
    assert placed.id not in ids

    # A real region still works, unchanged.
    page = await list_opportunities(actor, session, region_id=str(w.region_a1.id))
    ids = {r.id for r in page.items}
    assert placed.id in ids
    assert orphan.id not in ids

    # "this region OR no region" in ONE filter.
    page = await list_opportunities(
        actor, session, region_id=f"{w.region_a1.id},unassigned",
    )
    assert {placed.id, orphan.id} <= {r.id for r in page.items}

    # The widening is exactly one literal -- garbage is still a loud 422, never
    # a silently empty list that reads as "no deals in that region".
    with pytest.raises(HTTPException) as exc:
        await list_opportunities(actor, session, region_id="not-a-uuid")
    assert exc.value.status_code == 422
