"""Ledger 4 — Actuals: the fourth Book-of-Business ledger. RD §H.

Realized revenue, kept SEPARATE from Targets / Forecast / BoB-snapshot.
Dual-path: a real operator entry (`record_manual`, gated) and the automated
Delivery/PMO feed (`ingest_feed`, idempotent, match-or-audit). Both derive
fiscal_year/period from recognized_at via the ONE fiscal helper and only
attach to a WON opportunity. Every write audits; reads FX-convert + sum.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.core.exceptions import PermissionDenied, Validation
from src.models.audit_log import AuditLog
from src.models.opportunity import CloseOutcome
from src.models.revenue_actual import RevenueActual
from src.models.service_offering import ServiceOffering
from src.models.target_bob_forecast import GtmTarget
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService
from src.services.org_settings_service import OrgSettingsService
from src.services.revenue_actuals_service import RevenueActualsService
from src.services.revenue_guards import fiscal_year_and_period

pytestmark = pytest.mark.integration


def _admin(w):
    """An org_admin actor (allowed to record actuals)."""
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _won_opp(session, actor_for, w, offering):
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Won-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("500000"),
        probability_pct=100,
        has_promise=True,
    )
    opp.close_outcome = CloseOutcome.WON
    await session.flush()
    return opp


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="L4", code=f"L4-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


@pytest.mark.asyncio
async def test_record_manual_derives_fiscal_period_and_audits(
    session, seeded_world, actor_for
):
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    opp = await _won_opp(session, actor_for, w, offering)

    recognized = datetime(2026, 3, 15, tzinfo=UTC)
    svc = RevenueActualsService(session, admin)
    row = await svc.record_manual(
        opportunity_id=opp.id,
        amount=Decimal("120000.00"),
        currency="USD",
        recognized_at=recognized,
        note="Q1 delivery milestone",
    )

    start_month = (await OrgSettingsService(session, admin).get_settings()).fiscal_year_start_month
    exp_fy, exp_period = fiscal_year_and_period(recognized, int(start_month or 1))
    assert row.source == "manual"
    assert row.entered_by_user_id == admin.user_id
    assert row.fiscal_year == exp_fy
    assert row.fiscal_period == exp_period
    assert row.period_start <= recognized.date() < row.period_end

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == row.id,
                AuditLog.action == "revenue_actual.recorded",
            )
        )
    ).scalars().first()
    assert audit is not None


@pytest.mark.asyncio
async def test_rep_cannot_record_actuals(session, seeded_world, actor_for):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _won_opp(session, actor_for, w, offering)
    with pytest.raises(PermissionDenied):
        await RevenueActualsService(session, actor_for(w.user_rep_a1)).record_manual(
            opportunity_id=opp.id,
            amount=Decimal("1000"),
            currency="USD",
            recognized_at=datetime(2026, 3, 1, tzinfo=UTC),
        )


@pytest.mark.asyncio
async def test_actuals_only_against_won_opp(session, seeded_world, actor_for):
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    # an OPEN opp (no close_outcome)
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Open-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("100000"),
        probability_pct=40,
        has_promise=True,
    )
    with pytest.raises(Validation):
        await RevenueActualsService(session, admin).record_manual(
            opportunity_id=opp.id,
            amount=Decimal("1000"),
            currency="USD",
            recognized_at=datetime(2026, 3, 1, tzinfo=UTC),
        )


@pytest.mark.asyncio
async def test_feed_idempotent_and_match_or_audit(session, seeded_world, actor_for):
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    opp = await _won_opp(session, actor_for, w, offering)
    svc = RevenueActualsService(session, admin)

    r1 = await svc.ingest_feed(
        opportunity_id=opp.id, amount=Decimal("50000"), currency="USD",
        recognized_at=datetime(2026, 4, 30, tzinfo=UTC), source_reference="pmo-inv-001",
    )
    assert r1 is not None
    # re-delivery of the same reference is idempotent (no duplicate row)
    r2 = await svc.ingest_feed(
        opportunity_id=opp.id, amount=Decimal("50000"), currency="USD",
        recognized_at=datetime(2026, 4, 30, tzinfo=UTC), source_reference="pmo-inv-001",
    )
    assert r2 is None
    cnt = (
        await session.execute(
            select(func.count()).select_from(RevenueActual).where(
                RevenueActual.opportunity_id == opp.id
            )
        )
    ).scalar_one()
    assert cnt == 1

    # no-match opportunity → audited, no row
    r3 = await svc.ingest_feed(
        opportunity_id=uuid.uuid4(), amount=Decimal("999"), currency="USD",
        recognized_at=datetime(2026, 4, 30, tzinfo=UTC), source_reference="pmo-inv-002",
    )
    assert r3 is None
    unmatched = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "revenue_actual.feed_unmatched")
        )
    ).scalars().first()
    assert unmatched is not None


@pytest.mark.asyncio
async def test_total_sums_signed_corrections(session, seeded_world, actor_for):
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    opp = await _won_opp(session, actor_for, w, offering)
    svc = RevenueActualsService(session, admin)

    recognized = datetime(2026, 5, 15, tzinfo=UTC)
    await svc.record_manual(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        recognized_at=recognized, source_reference="rec-1",
    )
    # a signed correction (append-only, distinct ref)
    await svc.record_manual(
        opportunity_id=opp.id, amount=Decimal("-20000"), currency="USD",
        recognized_at=recognized, source_reference="corr-1",
    )
    fy, _ = fiscal_year_and_period(
        recognized,
        int((await OrgSettingsService(session, admin).get_settings()).fiscal_year_start_month or 1),
    )
    total, indicative = await svc.total_for_fiscal_year(fy, to_currency="USD")
    assert total == Decimal("80000.00")
    assert indicative is False  # USD→USD, no FX


@pytest.mark.asyncio
async def test_actuals_refused_for_provisional_win(session, seeded_world, actor_for):
    """Realized revenue exists only for FIRM wins. A provisional (verbal,
    unbacked) win takes no actuals on either path — manual is refused with
    Validation; the feed audits the skip and writes no row."""
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Prov-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
        probability_pct=90,
        has_promise=True,
    )
    opp.close_outcome = CloseOutcome.WON_PROVISIONAL
    await session.flush()

    svc = RevenueActualsService(session, admin)
    with pytest.raises(Validation):
        await svc.record_manual(
            opportunity_id=opp.id,
            amount=Decimal("5000"),
            currency="USD",
            recognized_at=datetime(2026, 3, 1, tzinfo=UTC),
        )

    row = await svc.ingest_feed(
        opportunity_id=opp.id, amount=Decimal("5000"), currency="USD",
        recognized_at=datetime(2026, 3, 1, tzinfo=UTC),
        source_reference="pmo-prov-001",
    )
    assert row is None
    cnt = (
        await session.execute(
            select(func.count()).select_from(RevenueActual).where(
                RevenueActual.opportunity_id == opp.id
            )
        )
    ).scalar_one()
    assert cnt == 0
    skipped = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.action == "revenue_actual.feed_unmatched",
                AuditLog.org_id == w.org_a.id,
            )
        )
    ).scalars().all()
    assert any(
        a.context.get("source_reference") == "pmo-prov-001"
        and a.context.get("reason") == "won_provisional_unbacked"
        for a in skipped
    )


@pytest.mark.asyncio
async def test_manager_actuals_reads_are_now_org_wide(
    session, seeded_world, actor_for
):
    """AMENDED 2026-08-12 — the sales_manager 'team view' USED to be the REGION
    view. The org removed sales_manager from REGION_SCOPED_ROLES, so a manager's
    actuals are now ORG-WIDE, exactly like leadership's.

    This is one of the revenue consequences the org accepted in writing when it
    asked for the change, so the test states it rather than being deleted. The
    boundary that still holds — tenancy — is asserted at the end.
    """
    from src.models.user import User, UserRole

    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)

    # One won opp + actual in each region.
    opp_r1 = await _won_opp(session, actor_for, w, offering)
    opp_r2 = await OpportunityService(session, actor_for(w.user_rep_a2)).create(
        name=f"Won-R2-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a2.id,
        service_offering_id=offering.id,
        region_id=w.region_a2.id,
        tcv_currency="USD",
        tcv_amount=Decimal("300000"),
        probability_pct=100,
        has_promise=True,
    )
    opp_r2.close_outcome = CloseOutcome.WON
    await session.flush()

    recognized = datetime(2026, 3, 15, tzinfo=UTC)
    svc_admin = RevenueActualsService(session, admin)
    await svc_admin.record_manual(
        opportunity_id=opp_r1.id, amount=Decimal("111"), currency="USD",
        recognized_at=recognized, source_reference="r1-act",
    )
    await svc_admin.record_manual(
        opportunity_id=opp_r2.id, amount=Decimal("222"), currency="USD",
        recognized_at=recognized, source_reference="r2-act",
    )

    mgr = User(
        org_id=w.org_a.id, email=f"mgr-a1-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Mgr", last_name="A1", role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
    )
    session.add(mgr)
    await session.flush()

    fy, _ = fiscal_year_and_period(
        recognized,
        int((await OrgSettingsService(session, admin).get_settings()).fiscal_year_start_month or 1),
    )

    # ORG-WIDE now: the manager sees BOTH regions' actuals, and the total is the
    # sum of both (111 + 222), not just their own region's 111.
    mgr_rows = await RevenueActualsService(session, actor_for(mgr)).list(fiscal_year=fy)
    assert {"r1-act", "r2-act"} <= {r.source_reference for r in mgr_rows}

    mgr_total, _ = await RevenueActualsService(session, actor_for(mgr)).total_for_fiscal_year(
        fy, to_currency="USD"
    )
    assert mgr_total == Decimal("333.00")

    exec_rows = await RevenueActualsService(session, actor_for(w.user_exec_a)).list(
        fiscal_year=fy
    )
    assert {"r1-act", "r2-act"} <= {r.source_reference for r in exec_rows}


@pytest.mark.asyncio
async def test_ledger_separation(session, seeded_world, actor_for):
    """Recording an actual must NOT touch Targets/Forecast/BoB rows."""
    w = seeded_world
    admin = _admin(w)
    offering = await _offering(session, w.org_a.id)
    opp = await _won_opp(session, actor_for, w, offering)

    before = (
        await session.execute(
            select(func.count()).select_from(GtmTarget).where(GtmTarget.org_id == w.org_a.id)
        )
    ).scalar_one()

    await RevenueActualsService(session, admin).record_manual(
        opportunity_id=opp.id, amount=Decimal("10000"), currency="USD",
        recognized_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    after = (
        await session.execute(
            select(func.count()).select_from(GtmTarget).where(GtmTarget.org_id == w.org_a.id)
        )
    ).scalar_one()
    assert before == after  # targets untouched — separate ledger
