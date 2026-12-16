"""Admin removal of an already-CONVERTED lead, cascading to its opportunity.

The gap: conversion soft-deletes the lead (it lives on as its opportunity) while
the Leads list still shows it as pipeline history. So `delete()` returned
"Lead not found" on a row the admin was looking at, and there was no way to clear
junk or test data. `remove_converted` is that way — and it must take the
opportunity with it, because a deal whose originating lead is gone is parented by
nothing.

Pinned here:
  * the cascade removes BOTH, and both leave their normal lists
  * it is REFUSED where the revenue is real — executed contract, or recorded
    actuals — mirroring validate_revert_won rather than inventing a second policy
  * the preview names what would go, so the dialog can enumerate it
  * a rep cannot do it; a non-converted lead is refused
  * both records are recoverable afterwards (soft, not hard)
"""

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
    """A lead put through the real conversion path, so the state is genuine."""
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
    # Conversion requires SQL approval; set it directly, as the other convert
    # integration tests do — the gate itself is covered by its own suites.
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    # convert_lead is keyword-only; auto_account_name lets it create the account
    # the lead never had, which is the ordinary inline-capture path.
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
    """2026-08-04: an admin must be able to delete ANY lead. A soft-deleted
    DISQUALIFIED lead previously had NO removal path — normal delete can't
    see the row and this path refused non-converted — so junk sat on the
    Leads list forever with a disabled Delete. Now: admin_removed marker set
    (row leaves the terminal-history view, enters the recycle bin), audited;
    a rep is still refused."""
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
    # Disqualify through the real path (close_without_conversion soft-deletes
    # as a side effect of the business outcome).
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

    # Now in the recycle bin (admin_removed branch of list_deleted) → purgeable.
    binned, _ = await LeadService(session, actor_for(admin_a1)).list_deleted()
    assert any(r.id == lead.id for r in binned)

    # A second removal is an honest conflict, not a silent no-op.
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

    # The lead leaves even the terminal-history view — the point of the marker.
    rows, _ = await LeadService(session, actor_for(admin_a1)).list(include_terminal=True)
    assert lead.id not in [r.id for r in rows]

    # And the opportunity is gone from the normal deal list.
    opps, _ = await OpportunityService(session, actor_for(admin_a1)).list()
    assert opp.id not in [o.id for o in opps]


@pytest.mark.asyncio
async def test_both_records_are_recoverable_afterwards(
    session, seeded_world, actor_for, admin_a1
):
    """Soft, not hard: rule 13 holds even for a cascade — and the confirm dialog
    promises BOTH records stay recoverable, so both must actually be in the bin.
    (The first cut of this feature listed only the opportunity, which made that
    promise false.)"""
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
    """The restore trap: clearing is_deleted on a CONVERTED lead would put it back
    in active work lists, competing with the opportunity it became. It must return
    to exactly what it was — soft-deleted, visible as terminal history."""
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
    # Visible as history again...
    hist, _ = await svc.list(include_terminal=True)
    assert lead.id in [r.id for r in hist]
    # ...and NOT in the active list.
    active, _ = await svc.list()
    assert lead.id not in [r.id for r in active]


# ── The two scopes: the admin chooses, nothing cascades by default ──────────


@pytest.mark.asyncio
async def test_lead_only_keeps_the_opportunity(
    session, seeded_world, actor_for, admin_a1
):
    """"Delete the lead" and "delete the lead and its deal" are different
    intentions. lead_only must leave the opportunity — and therefore pipeline,
    forecast and attainment — completely untouched."""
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
    """The dead end this fixes: a converted lead whose opportunity carries an
    executed contract could not be touched at all. Removing the lead alone has no
    revenue consequence, so it must stay available."""
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    opp.contract_status = "executed"
    opp.contract_id = "CLM-77777"
    await session.flush()
    svc = LeadService(session, actor_for(admin_a1))

    with pytest.raises(Conflict):
        await svc.remove_converted(lead.id, scope="lead_and_opportunity")
    # ...but the narrower action goes through.
    res = await svc.remove_converted(lead.id, scope="lead_only")
    assert res["scope"] == "lead_only"
    await session.refresh(opp)
    assert opp.is_deleted is False


@pytest.mark.asyncio
async def test_the_cascade_deletes_the_materialised_forecast_row(
    session, seeded_world, actor_for, admin_a1
):
    """"Revenue and forecast should be removed too": the computed reads already
    exclude a deleted opportunity, but the materialised sales_forecasts row was
    left behind — the very drift the nightly watchdog reports."""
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


# ── Refusals: the revenue guards, mirroring validate_revert_won ─────────────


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


# ── Preview + gating ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_preview_names_what_would_be_removed(
    session, seeded_world, actor_for, admin_a1
):
    """The dialog enumerates real records; a vague "related records" warning is
    not something an admin can consent to."""
    lead, opp = await _converted_lead(session, seeded_world, actor_for)
    p = await LeadService(session, actor_for(admin_a1)).preview_converted_removal(lead.id)
    assert p["lead_subject"] == lead.subject
    assert p["opportunity"]["id"] == str(opp.id)
    assert p["opportunity"]["name"] == opp.name
    assert p["blocked_reason"] is None
    # The cascade's edge is stated, not implied.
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
    """Guards the entry point: this action exists only for the converted case,
    and the ordinary delete already covers a live lead."""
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
