"""Amount range filters — the money half of the grid listing (UAT: "filter by
price, GTE, LTE, etc.").

Three grids gained an INCLUSIVE ``[min, max]`` filter over their money column:

    opportunities  tcv_min / tcv_max        -> Opportunity.tcv_amount
    leads          value_min / value_max    -> Lead.estimated_value
    accounts       revenue_min/revenue_max  -> Account.public_revenue_usd

Four properties matter enough to pin, and they are all things the date-window
filters got right and a money filter can plausibly get wrong:

1. **Both ends are INCLUSIVE.** The date windows are deliberately half-open
   ``[from, to)`` so quarter boundaries cannot double-count. Money is not a
   period: "at most 250,000" has to include the deal worth exactly 250,000.
   That is why these params are ``_min``/``_max`` and not ``_from``/``_to``.
2. **The filtered TOTAL matches the filtered page.** This is CTO-REVIEW-V1 M-7
   — scope-only counting once made every filtered list report the unfiltered
   total and over-page. Opportunities and leads share one ``conds`` list across
   both queries so they get this structurally; ACCOUNTS applies every filter to
   ``items_stmt`` and ``total_stmt`` by hand, so it is the one that can drift,
   and the accounts cases below are the reason this file exists.
3. **A row with NO amount is excluded**, because NULL satisfies neither bound.
   That is correct SQL and intended behaviour, so it is asserted rather than
   left to be rediscovered as a bug.
4. **Iron Rule 4 still bounds the result.** A bound is a value filter, not a
   scope, so it must never widen what the actor can see.
"""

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


# --------------------------------------------------------------------------- #
# seeding helpers — one amount ladder per entity, plus a row with no amount
# --------------------------------------------------------------------------- #

async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="AF", code=f"AF-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _seed_opps(session, actor_for, w):
    """100k / 200k / 300k plus one deal with NO tcv_amount."""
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
    # No amount at all. `create` requires a value gate for ADVANCING a stage,
    # not for existing, so an unvalued deal is a legitimate record — and the
    # exact row a bound must drop.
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


# Each entry: (label, seeder, service, actor attr, min kwarg, max kwarg, id-getter)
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


# --------------------------------------------------------------------------- #
# 1. the four comparisons the UI offers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_each_comparison_returns_exactly_its_rows(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    mine = {made[k].id for k in ("low", "mid", "high", "none")}

    # ">= 200000" — INCLUSIVE, so `mid` is in, not just `high`.
    rows, _ = await svc.list(limit=200, **{kmin: Decimal("200000")})
    assert _ids(rows) & mine == {made["mid"].id, made["high"].id}

    # "<= 200000" — INCLUSIVE at the top end too. This is the assertion that
    # would fail if the money bounds had copied the half-open date convention.
    rows, _ = await svc.list(limit=200, **{kmax: Decimal("200000")})
    assert _ids(rows) & mine == {made["low"].id, made["mid"].id}

    # "between 150000 and 250000" — both bounds together.
    rows, _ = await svc.list(
        limit=200, **{kmin: Decimal("150000"), kmax: Decimal("250000")}
    )
    assert _ids(rows) & mine == {made["mid"].id}

    # "= 200000" — the UI sends min == max rather than a separate operator.
    rows, _ = await svc.list(
        limit=200, **{kmin: Decimal("200000"), kmax: Decimal("200000")}
    )
    assert _ids(rows) & mine == {made["mid"].id}


@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_a_row_with_no_amount_is_excluded_by_any_bound(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    """NULL satisfies neither >= nor <=. Correct, and the filter control says so
    ("… with no amount are excluded") precisely so the row going missing does
    not read as data loss."""
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    unvalued = made["none"].id

    # Visible with no bound at all...
    rows, _ = await svc.list(limit=200)
    assert unvalued in _ids(rows)

    # ...and absent under a bound that spans everything, either way round.
    for kwargs in ({kmin: Decimal("0")}, {kmax: Decimal("999999999")}):
        rows, _ = await svc.list(limit=200, **kwargs)
        assert unvalued not in _ids(rows)


# --------------------------------------------------------------------------- #
# 2. the filtered TOTAL — CTO-REVIEW-V1 M-7
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_the_filtered_total_counts_the_filter_not_the_scope(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    """The count query must carry the same bounds as the page query.

    Asked with a page big enough to hold everything, `total` and the number of
    rows returned have to agree. A bound applied to the page but not the count
    reports the unfiltered total and makes the pager offer pages that are empty
    — which is exactly what M-7 was. Accounts is the case that can regress:
    that service has no shared conds list and applies each filter twice.
    """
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

    # And the bound must actually narrow: an unfiltered total strictly larger
    # than a filtered one is what proves the count is not just always right by
    # being always the same number.
    _, unfiltered = await svc.list(limit=200)
    _, narrowed = await svc.list(limit=200, **{kmin: Decimal("250000")})
    assert narrowed < unfiltered


# --------------------------------------------------------------------------- #
# 3. inverted range — empty, never an error
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seed,service,actor_attr,kmin,kmax", GRIDS)
@pytest.mark.asyncio
async def test_an_inverted_range_is_empty_and_does_not_error(
    session, seeded_world, actor_for, seed, service, actor_attr, kmin, kmax
):
    """min > max yields nothing. Each bound is appended independently — exactly
    as the date bounds are — so the service cannot raise on it and the count
    cannot disagree with the page. The FILTER CONTROL is what tells the user
    ("The second amount must be at least the first"); the service stays dumb."""
    w = seeded_world
    made = await seed(session, actor_for, w)
    svc = service(session, actor_for(getattr(w, actor_attr)))
    mine = {made[k].id for k in ("low", "mid", "high", "none")}

    rows, total = await svc.list(
        limit=200, **{kmin: Decimal("300000"), kmax: Decimal("100000")}
    )
    assert _ids(rows) & mine == set()
    assert total == len(rows)


# --------------------------------------------------------------------------- #
# 4. Iron Rule 4 — a bound is a filter, never a scope widener
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_a_bound_never_reaches_across_a_region(
    session, seeded_world, actor_for
):
    """A region-scoped actor sees their own region's rows under any bound, and
    never the other region's.

    `pre_sales` is the actor because sales_rep and sales_manager read ORG-WIDE
    since the 2026-08-12 amendment — a rep can no longer demonstrate the region
    layer at all.
    """
    w = seeded_world
    off = await _offering(session, w.org_a.id)

    # Seeded by the EXEC, who writes across regions -- pre_sales is a read role
    # here and cannot create a deal (PIPELINE_WRITE_ROLES). The point of the
    # test is what pre_sales can SEE, so who wrote the rows is incidental.
    writer = OpportunityService(session, actor_for(w.user_exec_a))

    # One matching deal in each region, same amount, so ONLY scope can separate
    # them: if the bound leaked past the region layer, both would come back.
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
    """Tenancy is the boundary that never moved. An account in org B stays
    invisible to org A under any revenue bound."""
    w = seeded_world
    svc_a = AccountService(session, actor_for(w.user_rep_a1))
    mine = await svc_a.create(AccountCreate(
        name=f"AF-org-{uuid.uuid4().hex[:6]}", region_id=w.region_a1.id,
        public_revenue_usd=Decimal("750000"),
    ))
    # Same revenue, other org, written directly — org B's actor fixtures are
    # not needed to prove org A cannot see it.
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


# --------------------------------------------------------------------------- #
# 5. probability — the same bound shape, one important difference
# --------------------------------------------------------------------------- #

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
    """The trap, pinned deliberately.

    probability_pct is NOT NULL, so unlike an amount no row drops out for
    lacking a value — but close_won pins it to 100. So `prob_min=70` alone
    matches every win ever recorded, and only `open_only` narrows it to the
    live deals a user asking for "high probability" almost certainly meant.

    This asserts the LITERAL behaviour on purpose: a bound that silently also
    applied open_only would be a filter doing something nobody asked for. The
    control carries the warning and the chip passes open_only explicitly.
    """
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

    # The bare bound catches the won deal even though it was at 10% when live.
    rows, _ = await mgr.list(limit=200, prob_min=70)
    ids = _ids(rows)
    assert live.id in ids
    assert won.id in ids, "a bare bound includes wins — this is the documented trap"

    # open_only is what the chip adds, and it is what makes the answer useful.
    rows, total = await mgr.list(limit=200, prob_min=70, open_only=True)
    ids = _ids(rows)
    assert live.id in ids
    assert won.id not in ids
    assert total == len(rows)
