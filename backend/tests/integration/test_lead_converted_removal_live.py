
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.lead import SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def admin_a1(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"rm-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rm", last_name="Admin",
        role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _converted_lead(session, seeded_world, actor_for, offering_id=None):
    rep = actor_for(seeded_world.user_rep_a1)
    channel = f"rm-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()

    lead = await LeadService(session, rep).create(
        subject=f"Removal {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
        company_name="Removal Co",
    )
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    opp = await OpportunityService(session, rep).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id,
        name=f"Deal {uuid.uuid4().hex[:6]}",
        service_offering_id=off.id,
        tcv_currency="USD",
        auto_account_name=f"Removal Co {uuid.uuid4().hex[:5]}",
    )
    await session.flush()
    return lead, opp


@pytest.mark.asyncio
async def test_admin_can_remove_a_disqualified_lead(
    session, seeded_world, actor_for, admin_a1
):
    from src.models.lead import LeadStatus

    rep = actor_for(seeded_world.user_rep_a1)
    channel = f"rm-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    lead = await LeadService(session, rep).create(
        subject=f"Disq {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
        company_name="Disq Co",
    )
    await LeadService(session, rep).close_without_conversion(lead.id, "no budget")
    await session.flush()
    assert lead.status is LeadStatus.DISQUALIFIED
    assert lead.is_deleted

    with pytest.raises(PermissionDenied):
        await LeadService(session, rep).remove_converted(lead.id)

    res = await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)
    assert res["scope"] == "lead_only"
    assert res["opportunity_id"] is None
    await session.flush()
    assert lead.admin_removed_at is not None

    binned, _ = await LeadService(session, actor_for(admin_a1)).list_deleted()
    assert any(r.id == lead.id for r in binned)

    with pytest.raises(Conflict):
        await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)


@pytest.mark.asyncio
async def test_cascade_removes_the_lead_and_its_opportunity(
    session, seeded_world, actor_for, admin_a1
):
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    svc = LeadService(session, actor_for(admin_a1))

    res = await svc.remove_converted(lead.id)
    assert res["opportunity_id"] == str(opp.id)
    await session.flush()

    rows, _ = await LeadService(session, actor_for(admin_a1)).list(include_terminal=True)
    assert lead.id not in [r.id for r in rows]

    opps, _ = await OpportunityService(session, actor_for(admin_a1)).list()
    assert opp.id not in [o.id for o in opps]


@pytest.mark.asyncio
async def test_both_records_are_recoverable_afterwards(
    session, seeded_world, actor_for, admin_a1
):
    from src.services.recycle_bin_service import RecycleBinService

    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)
    await session.flush()

    rb = RecycleBinService(session, actor_for(admin_a1))
    opp_bin = await rb.list_deleted(entity="opportunities")
    assert str(opp.id) in [i["id"] for i in opp_bin["items"]]
    lead_bin = await rb.list_deleted(entity="leads")
    assert str(lead.id) in [i["id"] for i in lead_bin["items"]], (
        "an admin-removed lead must be recoverable — the dialog says so"
    )

    await rb.restore(entity="opportunities", record_id=opp.id)
    opps, _ = await OpportunityService(session, actor_for(admin_a1)).list()
    assert opp.id in [o.id for o in opps]


@pytest.mark.asyncio
async def test_restoring_the_lead_returns_it_to_history_not_to_active_work(
    session, seeded_world, actor_for, admin_a1
):
    from src.services.recycle_bin_service import RecycleBinService

    lead, _ = await _converted_lead(session, seeded_world, actor_for)
    svc = LeadService(session, actor_for(admin_a1))
    await svc.remove_converted(lead.id)
    await session.flush()

    await RecycleBinService(session, actor_for(admin_a1)).restore(
        entity="leads", record_id=lead.id
    )
    await session.flush()
    await session.refresh(lead)

    assert lead.admin_removed_at is None, "the removal marker must be cleared"
    assert lead.is_deleted is True, "a converted lead stays soft-deleted"
    hist, _ = await svc.list(include_terminal=True)
    assert lead.id in [r.id for r in hist]
    active, _ = await svc.list()
    assert lead.id not in [r.id for r in active]


@pytest.mark.asyncio
async def test_lead_only_keeps_the_opportunity(
    session, seeded_world, actor_for, admin_a1
):
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    res = await LeadService(session, actor_for(admin_a1)).remove_converted(
        lead.id, scope="lead_only"
    )
    await session.flush()
    assert res["scope"] == "lead_only"
    assert res["opportunity_id"] is None

    opps, _ = await OpportunityService(session, actor_for(admin_a1)).list()
    assert opp.id in [o.id for o in opps], "the deal must survive a lead-only removal"
    await session.refresh(opp)
    assert opp.is_deleted is False


@pytest.mark.asyncio
async def test_lead_only_works_even_when_the_cascade_is_blocked(
    session, seeded_world, actor_for, admin_a1
):
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    opp.contract_status = "executed"
    opp.contract_id = "CLM-77777"
    await session.flush()
    svc = LeadService(session, actor_for(admin_a1))

    with pytest.raises(Conflict):
        await svc.remove_converted(lead.id, scope="lead_and_opportunity")
    res = await svc.remove_converted(lead.id, scope="lead_only")
    assert res["scope"] == "lead_only"
    await session.refresh(opp)
    assert opp.is_deleted is False


@pytest.mark.asyncio
async def test_the_cascade_deletes_the_materialised_forecast_row(
    session, seeded_world, actor_for, admin_a1
):
    from sqlalchemy import func, select

    from src.models.target_bob_forecast import SalesForecast

    lead, opp = await _converted_lead(session, seeded_world, actor_for)

    async def forecast_rows() -> int:
        return int(
            (
                await session.execute(
                    select(func.count(SalesForecast.id)).where(
                        SalesForecast.opportunity_id == opp.id
                    )
                )
            ).scalar()
            or 0
        )

    assert await forecast_rows() >= 1, "conversion materialises a forecast row"
    await LeadService(session, actor_for(admin_a1)).remove_converted(
        lead.id, scope="lead_and_opportunity"
    )
    await session.flush()
    assert await forecast_rows() == 0


@pytest.mark.asyncio
async def test_an_unknown_scope_is_refused(session, seeded_world, actor_for, admin_a1):
    lead, _ = await _converted_lead(session, seeded_world, actor_for)
    with pytest.raises(Validation):
        await LeadService(session, actor_for(admin_a1)).remove_converted(
            lead.id, scope="everything"
        )


@pytest.mark.asyncio
async def test_refused_when_the_opportunity_is_contract_backed(
    session, seeded_world, actor_for, admin_a1
):
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    opp.contract_status = "executed"
    opp.contract_id = "CLM-12345"
    await session.flush()

    with pytest.raises(Conflict) as err:
        await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)
    assert "CLM" in str(err.value) or "contract" in str(err.value).lower()


@pytest.mark.asyncio
async def test_refused_when_actuals_are_recorded(
    session, seeded_world, actor_for, admin_a1
):
    from datetime import UTC, date, datetime
    from decimal import Decimal

    from src.models.revenue_actual import RevenueActual

    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    now = datetime.now(UTC)
    session.add(
        RevenueActual(
            org_id=seeded_world.org_a.id,
            opportunity_id=opp.id,
            fiscal_year=now.year,
            fiscal_period=1,
            period_start=date(now.year, 1, 1),
            period_end=date(now.year, 1, 31),
            amount=Decimal("1000.00"),
            currency="USD",
            source="manual",
            recognized_at=now,
            entered_by_user_id=admin_a1.id,
        )
    )
    await session.flush()

    with pytest.raises(Conflict) as err:
        await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)
    assert "actual" in str(err.value).lower()


@pytest.mark.asyncio
async def test_preview_names_what_would_be_removed(
    session, seeded_world, actor_for, admin_a1
):
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    p = await LeadService(session, actor_for(admin_a1)).preview_converted_removal(lead.id)
    assert p["lead_subject"] == lead.subject
    assert p["opportunity"]["id"] == str(opp.id)
    assert p["opportunity"]["name"] == opp.name
    assert p["blocked_reason"] is None
    assert "Account" in p["not_removed"]


@pytest.mark.asyncio
async def test_a_rep_cannot_cascade_remove(session, seeded_world, actor_for):
    lead, _ = await _converted_lead(session, seeded_world, actor_for)
    with pytest.raises(PermissionDenied):
        await LeadService(session, actor_for(seeded_world.user_rep_a1)).remove_converted(
            lead.id
        )


@pytest.mark.asyncio
async def test_a_non_converted_lead_is_refused(session, seeded_world, actor_for, admin_a1):
    channel = f"rm-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    lead = await LeadService(session, actor_for(seeded_world.user_rep_a1)).create(
        subject=f"Still live {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
    )
    with pytest.raises(Validation):
        await LeadService(session, actor_for(admin_a1)).remove_converted(lead.id)


@pytest.mark.asyncio
async def test_removing_twice_is_refused(session, seeded_world, actor_for, admin_a1):
    lead, _ = await _converted_lead(session, seeded_world, actor_for)
    svc = LeadService(session, actor_for(admin_a1))
    await svc.remove_converted(lead.id)
    await session.flush()
    with pytest.raises((Conflict, Exception)):
        await svc.remove_converted(lead.id)
