"""The quarterly forecast narrows by region — and its two target lookups agree.

Hema's UAT enhancement: a region filter on the Forecast page. The cockpit half
landed first; this is the quarterly half, and it is the harder one.

`quarterly_report` selects targets TWICE — an annual collapse, then a
per-quarter override keyed on `(offering, salesperson, region)`. A region
narrowing has to survive both, or a quarter row finds a plan the annual row does
not and the same page reports two different targets for the same region.

Also pinned here: BoB cannot be region-narrowed at all (`BobSnapshot` has no
region column — region is only reachable through the salesperson's user record),
so it stays org-wide and the payload SAYS so rather than letting an org-wide
number sit silently under a region-narrowed heading.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException

from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService
from src.services.org_settings_service import OrgSettingsService
from src.services.target_forecast_service import ForecastService, TargetService

pytestmark = pytest.mark.integration

# January-start org: FY == calendar year, so Q1 is Jan-Mar.
START_MONTH = 1


@pytest.fixture
async def admin(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"fadm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="F", last_name="Adm", role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def fiscal_jan(session, seeded_world, actor_for, admin):
    await OrgSettingsService(session, actor_for(admin)).update_settings(
        {"fiscal_year_start_month": START_MONTH}
    )
    return START_MONTH


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="FQ", code=f"FQ-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


def _exec(w):
    return ActorContext(
        org_id=w.org_a.id, user_id=w.user_exec_a.id, role="exec",
        region_id=w.user_exec_a.region_id, is_restricted_partner=False,
    )


async def _won(session, actor_for, w, offering, *, tcv, when, region=True):
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"FQ-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal(tcv),
    )
    opp.close_outcome = CloseOutcome.WON
    opp.close_outcome_at = when
    if not region:
        opp.region_id = None
    await session.flush()
    return opp


@pytest.mark.asyncio
async def test_quarterly_report_narrows_won_by_region(
    session, seeded_world, actor_for, offering, fiscal_jan, admin
):
    w = seeded_world
    fy = datetime.now(UTC).year
    in_q1 = datetime(fy, 2, 10, tzinfo=UTC)

    await _won(session, actor_for, w, offering, tcv="300000", when=in_q1)
    await _won(session, actor_for, w, offering, tcv="80000", when=in_q1, region=False)

    svc = ForecastService(session, _exec(w))

    everything = await svc.quarterly_report(fiscal_year=fy, quarter=1)
    assert Decimal(str(everything["cumulative"]["won_to_date"])) == Decimal("380000")

    only_region = await svc.quarterly_report(
        fiscal_year=fy, quarter=1, region_id=w.region_a1.id,
    )
    assert Decimal(str(only_region["cumulative"]["won_to_date"])) == Decimal("300000")

    # The region-less bucket is reachable here too, not just on the cockpit.
    only_none = await svc.quarterly_report(
        fiscal_year=fy, quarter=1, region_id="unassigned",
    )
    assert Decimal(str(only_none["cumulative"]["won_to_date"])) == Decimal("80000")


@pytest.mark.asyncio
async def test_region_narrowing_never_borrows_a_company_plan(
    session, seeded_world, actor_for, offering, fiscal_jan, admin
):
    """§F.2 one level down — the same ruling the cockpit makes."""
    w = seeded_world
    fy = datetime.now(UTC).year

    await TargetService(session, actor_for(admin)).upsert_target(
        fiscal_year=fy, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("4000000"), currency="USD",
    )
    await _won(session, actor_for, w, offering, tcv="300000",
               when=datetime(fy, 2, 10, tzinfo=UTC))

    svc = ForecastService(session, _exec(w))

    unfiltered = await svc.quarterly_report(fiscal_year=fy, quarter=1)
    # Company plan, evenly split across four quarters.
    assert Decimal(str(unfiltered["cumulative"]["target"])) == Decimal("1000000")

    narrowed = await svc.quarterly_report(
        fiscal_year=fy, quarter=1, region_id=w.region_a1.id,
    )
    # Bookings are real and still shown; the PLAN is not borrowed.
    assert Decimal(str(narrowed["cumulative"]["won_to_date"])) == Decimal("300000")
    assert Decimal(str(narrowed["cumulative"]["target"])) == Decimal("0")


@pytest.mark.asyncio
async def test_annual_and_quarter_lookups_select_the_same_plan(
    session, seeded_world, actor_for, offering, fiscal_jan, admin
):
    """The trap this whole change had to avoid.

    Targets are selected twice — an annual collapse, then a per-quarter override
    keyed on (offering, salesperson, region). If the region narrowing filtered
    one and not the other, a quarter would report a plan the year does not, on
    the same page.
    """
    w = seeded_world
    fy = datetime.now(UTC).year
    tsvc = TargetService(session, actor_for(admin))

    # A COMPANY plan as well, so `select_target_level` picks "company" and
    # DISCARDS every region row. Without the §F.2 override the narrowing would
    # then find nothing to narrow and fall back to the company number — which is
    # exactly the bug. This company row is what makes the assertion below real
    # rather than something that would pass with no narrowing code at all.
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("9000000"), currency="USD",
    )
    # A REGION-level annual plan, plus an explicit Q1 override for the SAME key.
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering.id,
        salesperson_user_id=None, region_id=w.region_a1.id,
        target_amount=Decimal("2000000"), currency="USD",
    )
    await tsvc.upsert_target(
        fiscal_year=fy, quarter=1, service_offering_id=offering.id,
        salesperson_user_id=None, region_id=w.region_a1.id,
        target_amount=Decimal("650000"), currency="USD",
    )

    out = await ForecastService(session, _exec(w)).quarterly_report(
        fiscal_year=fy, quarter=1, region_id=w.region_a1.id,
    )

    # The Q1 override wins verbatim. The three ways this can go wrong, and what
    # each would produce:
    #   2,250,000 -> the company plan leaked through (no narrowing applied)
    #     500,000 -> annual region plan found, but the quarter lookup missed it
    #           0 -> narrowing applied to the wrong collection and found nothing
    assert Decimal(str(out["cumulative"]["target"])) == Decimal("650000")


@pytest.mark.asyncio
async def test_router_hands_the_service_a_single_value_not_a_list(
    session, seeded_world, actor_for, offering, fiscal_jan, admin
):
    """The router half, not just the service half.

    Every test above calls `ForecastService.quarterly_report` directly with an
    already-single `uuid.UUID` — exactly what the router must never do, and
    exactly why the router's own bug (wrapping `region_id` in the list-
    returning `parse_csv_region`) went uncaught: `quarterly_report`'s target
    lookups compare `str(t.region_id) == str(region_id)`, and `str([UUID(...)])`
    matches nothing, so a region WITH a real target would silently report "no
    plan" instead of failing loudly. This calls the ROUTER function with a raw
    string, exactly what FastAPI delivers from `?region_id=...`.
    """
    from src.routers.forecast import quarterly_report

    w = seeded_world
    fy = datetime.now(UTC).year
    await TargetService(session, actor_for(admin)).upsert_target(
        fiscal_year=fy, quarter=1, service_offering_id=offering.id,
        salesperson_user_id=None, region_id=w.region_a1.id,
        target_amount=Decimal("650000"), currency="USD",
    )

    out = await quarterly_report(
        _exec(w), session, fiscal_year=fy, quarter=1,
        region_id=str(w.region_a1.id),
    )
    assert out.cumulative.target == Decimal("650000")

    # The sentinel must also survive the router unbroken.
    out_unassigned = await quarterly_report(
        _exec(w), session, fiscal_year=fy, quarter=1, region_id="unassigned",
    )
    assert out_unassigned.cumulative.target == Decimal("0")

    # Multi-select was already rejected on purpose (§7 decisions, RD §F.2) —
    # a comma-list is a 422, never silently narrowed to its first value.
    with pytest.raises(HTTPException) as exc:
        await quarterly_report(
            _exec(w), session, fiscal_year=fy, quarter=1,
            region_id=f"{w.region_a1.id},{w.region_b1.id}",
        )
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_bob_says_it_cannot_be_narrowed_by_region(
    session, seeded_world, actor_for, offering, fiscal_jan, admin
):
    """BoB has no region column, so it stays org-wide — and admits it.

    An org-wide ledger sitting silently under a region-narrowed heading is the
    contradiction this work exists to remove; the note is the honest alternative
    to pretending it narrowed.
    """
    w = seeded_world
    fy = datetime.now(UTC).year
    svc = ForecastService(session, _exec(w))

    unfiltered = await svc.quarterly_report(fiscal_year=fy, quarter=1)
    assert "org-wide" not in unfiltered["bob_source_note"].lower()

    narrowed = await svc.quarterly_report(
        fiscal_year=fy, quarter=1, region_id=w.region_a1.id,
    )
    note = narrowed["bob_source_note"].lower()
    assert "org-wide" in note
    assert "region" in note
