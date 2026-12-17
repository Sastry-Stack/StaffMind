
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from src.models.account import Account
from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="AF", code=f"AF-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _seed_opps(session, actor_for, w):
    off = await _offering(session, w.org_a.id)
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    tag = uuid.uuid4().hex[:8]
    made = {}
    for label, tcv in (("low", "100000"), ("mid", "200000"), ("high", "300000")):
        made[label] = await svc.create(
            name=f"AF-{tag}-{label}",
            account_id=w.account_a1.id,
            service_offering_id=off.id,
            region_id=w.region_a1.id,
            tcv_currency="USD",
            tcv_amount=Decimal(tcv),
            expected_close_date=date(2026, 9, 1),
            probability_pct=40,
        )
    made["none"] = await svc.create(
        name=f"AF-{tag}-none",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=None,
        expected_close_date=date(2026, 9, 1),
        probability_pct=40,
    )
    return made


async def _seed_leads(session, actor_for, w):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_exec_a))
    tag = uuid.uuid4().hex[:8]
    made = {}
    for label, val in (("low", "100000"), ("mid", "200000"), ("high", "300000")):
        made[label] = await svc.create(
            subject=f"AF-{tag}-{label}", source_channel=channel,
            region_id=w.region_a1.id, account_id=w.account_a1.id,
            estimated_value=Decimal(val), currency="USD",
        )
    made["none"] = await svc.create(
        subject=f"AF-{tag}-none", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
        estimated_value=None,
    )
    return made


async def _seed_accounts(session, actor_for, w):
    svc = AccountService(session, actor_for(w.user_rep_a1))
    tag = uuid.uuid4().hex[:8]
    made = {}
    for label, rev in (("low", "100000"), ("mid", "200000"), ("high", "300000")):
        made[label] = await svc.create(AccountCreate(
            name=f"AF-{tag}-{label}", region_id=w.region_a1.id,
            public_revenue_usd=Decimal(rev),
        ))
    made["none"] = await svc.create(AccountCreate(
        name=f"AF-{tag}-none", region_id=w.region_a1.id,
    ))
    return made


GRIDS = [
    pytest.param(
        _seed_opps, OpportunityService, "user_rep_a1", "tcv_min", "tcv_max",
        id="opportunities",
    ),
    pytest.param(
        _seed_leads, LeadService, "user_exec_a", "value_min", "value_max",
        id="leads",
    ),
    pytest.param(
        _seed_accounts, AccountService, "user_rep_a1", "revenue_min", "revenue_max",
        id="accounts",
    ),
]


def _ids(rows):
    return {r.id for r in rows}


@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_each_comparison_returns_exactly_its_rows(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    mine = {made[k].id for k in ("low", "mid", "high", "none")}

    rows, _ = await svc.list(limit=200, **{kmin: Decimal("200000")})
    assert _ids(rows) & mine == {made["mid"].id, made["high"].id}

    rows, _ = await svc.list(limit=200, **{kmax: Decimal("200000")})
    assert _ids(rows) & mine == {made["low"].id, made["mid"].id}

    rows, _ = await svc.list(
        limit=200, **{kmin: Decimal("150000"), kmax: Decimal("250000")}
    )
    assert _ids(rows) & mine == {made["mid"].id}

    rows, _ = await svc.list(
        limit=200, **{kmin: Decimal("200000"), kmax: Decimal("200000")}
    )
    assert _ids(rows) & mine == {made["mid"].id}


@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_a_row_with_no_amount_is_excluded_by_any_bound(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    unvalued = made["none"].id

    rows, _ = await svc.list(limit=200)
    assert unvalued in _ids(rows)

    for kwargs in ({kmin: Decimal("0")}, {kmax: Decimal("999999999")}):
        rows, _ = await svc.list(limit=200, **kwargs)
        assert unvalued not in _ids(rows)


@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_the_filtered_total_counts_the_filter_not_the_scope(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    w = seeded_world
    await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))

    for kwargs in (
        {kmin: Decimal("200000")},
        {kmax: Decimal("200000")},
        {kmin: Decimal("150000"), kmax: Decimal("250000")},
    ):
        rows, total = await svc.list(limit=200, **kwargs)
        assert total == len(rows), f"total disagrees with the page for {kwargs}"

    _, unfiltered = await svc.list(limit=200)
    _, narrowed = await svc.list(limit=200, **{kmin: Decimal("250000")})
    assert narrowed < unfiltered


@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_an_inverted_range_is_empty_and_does_not_error(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    mine = {made[k].id for k in ("low", "mid", "high", "none")}

    rows, total = await svc.list(
        limit=200, **{kmin: Decimal("300000"), kmax: Decimal("100000")}
    )
    assert _ids(rows) & mine == set()
    assert total == len(rows)


@pytest.mark.asyncio
async def test_a_bound_never_reaches_across_a_region(
    session, seeded_world, actor_for
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)

    writer = OpportunityService(session, actor_for(w.user_exec_a))

    a1 = await writer.create(
        name=f"AF-scope-a1-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id, service_offering_id=off.id,
        region_id=w.region_a1.id, tcv_currency="USD",
        tcv_amount=Decimal("500000"), expected_close_date=date(2026, 9, 1),
        probability_pct=40,
    )
    a2 = await writer.create(
        name=f"AF-scope-a2-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a2.id, service_offering_id=off.id,
        region_id=w.region_a2.id, tcv_currency="USD",
        tcv_amount=Decimal("500000"), expected_close_date=date(2026, 9, 1),
        probability_pct=40,
    )

    rows, total = await OpportunityService(
        session, actor_for(w.user_pre_sales_a1)
    ).list(limit=200, tcv_min=Decimal("400000"))
    ids = _ids(rows)
    assert a1.id in ids
    assert a2.id not in ids
    assert total == len(rows)


@pytest.mark.asyncio
async def test_an_account_bound_never_reaches_across_an_org(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc_a = AccountService(session, actor_for(w.user_rep_a1))
    mine = await svc_a.create(AccountCreate(
        name=f"AF-org-{uuid.uuid4().hex[:6]}", region_id=w.region_a1.id,
        public_revenue_usd=Decimal("750000"),
    ))
    theirs = Account(
        org_id=w.org_b.id, name=f"AF-orgb-{uuid.uuid4().hex[:6]}",
        normalized_name=f"aforgb{uuid.uuid4().hex[:6]}",
        region_id=w.region_b1.id, public_revenue_usd=Decimal("750000"),
    )
    session.add(theirs)
    await session.flush()

    rows, total = await svc_a.list(limit=200, revenue_min=Decimal("700000"))
    ids = _ids(rows)
    assert mine.id in ids
    assert theirs.id not in ids
    assert total == len(rows)


@pytest.mark.asyncio
async def test_probability_bounds_are_inclusive_on_both_ends(
    session, seeded_world, actor_for
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    tag = uuid.uuid4().hex[:8]
    made = {}
    for label, pct in (("low", 20), ("mid", 70), ("high", 90)):
        made[label] = await svc.create(
            name=f"PB-{tag}-{label}", account_id=w.account_a1.id,
            service_offering_id=off.id, region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
            expected_close_date=date(2026, 9, 1), probability_pct=pct,
        )
    mine = {o.id for o in made.values()}

    rows, total = await svc.list(limit=200, prob_min=70)
    assert _ids(rows) & mine == {made["mid"].id, made["high"].id}
    assert total == len(rows)

    rows, _ = await svc.list(limit=200, prob_max=70)
    assert _ids(rows) & mine == {made["low"].id, made["mid"].id}

    rows, _ = await svc.list(limit=200, prob_min=60, prob_max=80)
    assert _ids(rows) & mine == {made["mid"].id}


@pytest.mark.asyncio
async def test_a_bare_probability_bound_includes_won_deals(
    session, seeded_world, actor_for
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    mgr = OpportunityService(session, actor_for(w.user_exec_a))
    tag = uuid.uuid4().hex[:8]

    live = await mgr.create(
        name=f"PBW-{tag}-live", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("5000"),
        expected_close_date=date(2026, 9, 1), probability_pct=80,
    )
    won = await mgr.create(
        name=f"PBW-{tag}-won", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("5000"),
        expected_close_date=date(2026, 9, 1), probability_pct=10,
    )
    await mgr.close_won(won.id, provisional=True)
    await session.flush()
    assert won.probability_pct == 100, "close_won should pin probability to 100"

    rows, _ = await mgr.list(limit=200, prob_min=70)
    ids = _ids(rows)
    assert live.id in ids
    assert won.id in ids, "a bare bound includes wins — this is the documented trap"

    rows, total = await mgr.list(limit=200, prob_min=70, open_only=True)
    ids = _ids(rows)
    assert live.id in ids
    assert won.id not in ids
    assert total == len(rows)
