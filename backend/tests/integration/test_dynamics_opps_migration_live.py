
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.models.account import Account, AccountStatus
from src.models.audit_log import AuditLog
from src.models.opportunity import CloseOutcome, Opportunity, OppStage
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.integration


def _ops_actor(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="sales_ops",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _account(session, org_id, region_id, name="Globex Corp"):
    from src.services.account_service import normalize_name

    a = Account(
        org_id=org_id, name=name, normalized_name=normalize_name(name),
        region_id=region_id, account_status=AccountStatus.PROSPECT,
    )
    session.add(a)
    await session.flush()
    return a


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


@pytest.mark.asyncio
async def test_import_open_opp_maps_stage_and_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    ops = _ops_actor(w)
    acct = await _account(session, w.org_a.id, w.region_a1.id)
    off = await _offering(session, w.org_a.id)

    csv_text = (
        "name,account,amount,currency,stage,status,probability,close_date\n"
        "Globex Cloud Migration,Globex Corp,250000,USD,Develop,Open,40,2026-09-30\n"
    )
    svc = DynamicsMigrationService(session, ops)
    report = await svc.ingest_opportunities_csv(
        csv_text=csv_text,
        region_id=w.region_a1.id,
        default_service_offering_id=off.id,
    )
    assert report.opportunities_created == 1
    assert report.succeeded

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().first()
    assert opp is not None
    assert opp.account_id == acct.id
    assert opp.stage == OppStage.DEVELOPING
    assert opp.tcv_amount == Decimal("250000")
    assert opp.close_outcome is None

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == opp.id,
                AuditLog.action == "opportunity.created_via_migration",
            )
        )
    ).scalars().first()
    assert audit is not None


@pytest.mark.asyncio
async def test_import_won_opp_sets_close_outcome(session, seeded_world, actor_for):
    w = seeded_world
    ops = _ops_actor(w)
    await _account(session, w.org_a.id, w.region_a1.id, name="Initech")
    off = await _offering(session, w.org_a.id)

    csv_text = (
        "name,account,amount,currency,stage,status,close_date\n"
        "Initech Platform,Initech,500000,USD,Close,Won,2026-05-15\n"
    )
    svc = DynamicsMigrationService(session, ops)
    report = await svc.ingest_opportunities_csv(
        csv_text=csv_text, region_id=w.region_a1.id,
        default_service_offering_id=off.id,
    )
    assert report.opportunities_created == 1

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Initech Platform")
        )
    ).scalars().first()
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.close_outcome_at is not None


@pytest.mark.asyncio
async def test_import_skips_unknown_account(session, seeded_world, actor_for):
    w = seeded_world
    ops = _ops_actor(w)
    off = await _offering(session, w.org_a.id)
    csv_text = (
        "name,account,amount,currency,stage,status\n"
        "Orphan Deal,Nonexistent Co,1000,USD,Qualify,Open\n"
    )
    svc = DynamicsMigrationService(session, ops)
    report = await svc.ingest_opportunities_csv(
        csv_text=csv_text, region_id=w.region_a1.id,
        default_service_offering_id=off.id,
    )
    assert report.opportunities_created == 0
    assert len(report.errors) == 1

    count = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().all()
    assert len(count) == 0


@pytest.mark.asyncio
async def test_import_fallback_service_offering(session, seeded_world, actor_for):
    w = seeded_world
    ops = _ops_actor(w)
    await _account(session, w.org_a.id, w.region_a1.id, name="Umbrella")
    csv_text = (
        "name,account,amount,currency,stage,status\n"
        "Umbrella Expansion,Umbrella,75000,USD,Qualify,Open\n"
    )
    svc = DynamicsMigrationService(session, ops)
    report = await svc.ingest_opportunities_csv(
        csv_text=csv_text, region_id=w.region_a1.id,
        default_service_offering_id=None,
    )
    assert report.opportunities_created == 1
    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Umbrella Expansion")
        )
    ).scalars().first()
    off = (
        await session.execute(
            select(ServiceOffering).where(
                ServiceOffering.id == opp.service_offering_id
            )
        )
    ).scalar_one()
    assert "Migrated" in off.name


@pytest.mark.asyncio
async def test_rep_cannot_import_opps(session, seeded_world, actor_for):
    w = seeded_world
    csv_text = "name,account,stage,status\nX,Y,Qualify,Open\n"
    with pytest.raises(PermissionDenied):
        await DynamicsMigrationService(
            session, actor_for(w.user_rep_a1)
        ).ingest_opportunities_csv(
            csv_text=csv_text, region_id=w.region_a1.id,
        )
