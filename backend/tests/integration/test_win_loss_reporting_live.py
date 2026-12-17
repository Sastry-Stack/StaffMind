
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.models.opportunity import ClosedLostReason, CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration

TODAY = datetime.now(UTC).date()


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="WL", code=f"WL-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="WL", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _mk_opp(session, w, actor_for, off, *, tcv, currency="USD"):
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    return await svc.create(
        name=f"WL-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
        expected_close_date=TODAY,
    )


@pytest.fixture
async def closed_book(session, seeded_world, actor_for, offering, manager):
    w = seeded_world
    mgr_svc = OpportunityService(session, actor_for(manager))
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))

    firm = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await mgr_svc.close_won(
        firm.id, provisional=False,
        reasons=["Better Technical Fit", "Competitive Pricing"],
        won_exception_reason="customer_paper", evidence_ref="PO-WL-1",
        won_amount=Decimal("220000"),
    )
    prov = await _mk_opp(session, w, actor_for, offering, tcv="80000")
    await rep_svc.close_won(prov.id, provisional=True, reasons=["Speed of Delivery"])
    lost = await _mk_opp(session, w, actor_for, offering, tcv="60000")
    await rep_svc.close_lost(
        lost.id, reason=ClosedLostReason.PRICE, competitor="Acme",
        notes="Undercut on rate card",
    )
    await session.flush()

    class B:
        pass

    b = B()
    b.firm, b.prov, b.lost = firm, prov, lost
    return b


@pytest.mark.asyncio
async def test_win_loss_reports_the_captured_amount_for_a_firm_win(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")
    assert payload["won_count"] == 1


@pytest.mark.asyncio
async def test_a_provisional_win_never_enters_the_firm_total(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_provisional_tcv_total"]) == Decimal("80000.00")
    assert payload["won_provisional_count"] == 1
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")


@pytest.mark.asyncio
async def test_a_loss_reports_its_estimate_because_it_captured_nothing(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["lost_tcv_total"]) == Decimal("60000.00")
    assert payload["lost_count"] == 1


@pytest.mark.asyncio
async def test_win_reasons_are_counted_as_citations_and_the_payload_says_so(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert payload["by_win_reason"]["Better Technical Fit"] == 1
    assert payload["by_win_reason"]["Competitive Pricing"] == 1
    assert sum(payload["by_win_reason"].values()) > payload["won_count"]
    assert payload["win_reason_basis"] == "citations_not_deals"


@pytest.mark.asyncio
async def test_loss_reasons_and_competitors_are_aggregated(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert payload["by_loss_reason"]["price"] == 1
    assert payload["by_reason"] == payload["by_loss_reason"]
    assert payload["by_competitor"]["Acme"] == 1


@pytest.mark.asyncio
async def test_a_captured_amount_in_another_currency_is_converted_not_added(
    session, seeded_world, actor_for, offering, manager
):
    from src.routers.reports import win_loss
    from src.services.fx_rate_service import FxRateService

    w = seeded_world
    admin = User(
        org_id=w.org_a.id, email=f"adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Adm", last_name="WL", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    session.add(admin)
    await session.flush()
    await FxRateService(session, actor_for(admin)).refresh()

    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-WL-FX",
        won_amount=Decimal("90000"), won_currency="EUR",
    )
    payload = await win_loss(mgr, session)
    total = Decimal(payload["won_tcv_total"])
    assert total != Decimal("90000.00")
    assert total != Decimal("100000.00")
    assert total > 0
    assert payload["fx_indicative"] is True


@pytest.mark.asyncio
async def test_the_export_carries_the_captured_amount_too(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.services.export_service import ExportService

    rows, headers = await ExportService(
        session, actor_for(manager)
    )._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    assert headers == ["metric", "value"]
    assert metrics["won_count"] == "1"
    assert metrics["lost_count"] == "1"
    assert Decimal(metrics["lost_tcv_total"]) == Decimal("60000.00")


@pytest.mark.asyncio
async def test_the_export_merges_provisional_into_won_which_the_report_does_not(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.services.export_service import ExportService

    rows, _ = await ExportService(session, actor_for(manager))._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    assert Decimal(metrics["won_tcv_total"]) == Decimal("300000.00")
    assert metrics["won_provisional_count"] == "1"
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")


@pytest.mark.asyncio
async def test_both_surfaces_are_iron_rule_4_scoped(
    session, seeded_world, actor_for, offering, closed_book
):
    from src.routers.reports import win_loss
    from src.services.export_service import ExportService

    outsider = actor_for(seeded_world.user_pre_sales_a2)
    payload = await win_loss(outsider, session)
    assert payload["won_count"] == 0
    assert payload["lost_count"] == 0
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")

    rows, _ = await ExportService(session, outsider)._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    assert metrics["won_count"] == "0"
    assert Decimal(metrics["won_tcv_total"]) == Decimal("0")


@pytest.mark.asyncio
async def test_an_open_deal_appears_on_neither_surface(
    session, seeded_world, actor_for, offering, manager, closed_book
):
    from src.routers.reports import win_loss

    w = seeded_world
    await _mk_opp(session, w, actor_for, offering, tcv="999000")
    await session.flush()

    payload = await win_loss(actor_for(manager), session)
    assert payload["lost_count"] == 1
    assert Decimal(payload["lost_tcv_total"]) == Decimal("60000.00")
    assert payload["won_count"] + payload["won_provisional_count"] == 2


@pytest.mark.asyncio
async def test_a_reverted_win_leaves_the_won_totals(
    session, seeded_world, actor_for, manager, closed_book
):
    from src.routers.reports import win_loss

    mgr = actor_for(manager)
    await OpportunityService(session, mgr).revert_won(
        closed_book.firm.id, reason="Booked against the wrong account"
    )
    await session.flush()

    payload = await win_loss(mgr, session)
    assert payload["won_count"] == 0
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")
    assert payload["won_provisional_count"] == 1


@pytest.mark.asyncio
async def test_a_deal_with_no_amount_is_counted_but_adds_nothing(
    session, seeded_world, actor_for, offering, manager
):
    from src.routers.reports import win_loss

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="0")
    opp.tcv_amount = None
    await session.flush()
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-WL-NIL",
    )
    payload = await win_loss(mgr, session)
    assert payload["won_count"] == 1
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")
    assert opp.close_outcome == CloseOutcome.WON
