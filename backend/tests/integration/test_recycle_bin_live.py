
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.user import User, UserRole
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.recycle_bin_service import (
    ADMIN_ONLY_ENTITIES,
    ENTITIES,
    RecycleBinService,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Mgr",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


@pytest.fixture
async def admin_a1(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Adm",
        role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def manager_a2(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-mgr2-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Mgr2",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a2.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _deleted_account(session, seeded_world, actor_for, manager):
    acct = await AccountService(session, actor_for(seeded_world.user_rep_a1)).create(
        AccountCreate(name=f"RB {uuid.uuid4().hex[:6]}", region_id=seeded_world.region_a1.id)
    )
    await AccountService(session, actor_for(manager)).soft_delete(acct.id)
    await session.flush()
    return acct


@pytest.mark.asyncio
async def test_a_deleted_record_is_findable_and_restorable(
    session, seeded_world, actor_for, manager_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))

    page = await rb.list_deleted(entity="accounts")
    ids = [i["id"] for i in page["items"]]
    assert str(acct.id) in ids, "a just-deleted account must appear in the recycle bin"
    row = next(i for i in page["items"] if i["id"] == str(acct.id))
    assert row["label"] == acct.name
    assert row["deleted_at"] is not None

    await rb.restore(entity="accounts", record_id=acct.id)

    rows, _ = await AccountService(session, actor_for(manager_a1)).list()
    assert acct.id in [r.id for r in rows]
    after = await rb.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in after["items"]]


@pytest.mark.asyncio
async def test_restoring_twice_reports_nothing_to_restore(
    session, seeded_world, actor_for, manager_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))
    await rb.restore(entity="accounts", record_id=acct.id)
    with pytest.raises(NotFound):
        await rb.restore(entity="accounts", record_id=acct.id)


@pytest.mark.asyncio
async def test_counts_cover_every_governed_entity(
    session, seeded_world, actor_for, manager_a1, admin_a1
):
    admin_counts = await RecycleBinService(session, actor_for(admin_a1)).counts()
    assert set(admin_counts) == set(ENTITIES), "every rule-13 record type needs a bin"
    assert all(isinstance(v, int) for v in admin_counts.values())

    mgr_counts = await RecycleBinService(session, actor_for(manager_a1)).counts()
    assert set(mgr_counts) == set(ENTITIES) - ADMIN_ONLY_ENTITIES


@pytest.mark.asyncio
async def test_another_regions_deleted_record_is_now_listed(
    session, seeded_world, actor_for, manager_a1, manager_a2
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    other = RecycleBinService(session, actor_for(manager_a2))
    page = await other.list_deleted(entity="accounts")
    assert str(acct.id) in [i["id"] for i in page["items"]]


@pytest.mark.asyncio
async def test_another_regions_deleted_record_can_now_be_restored(
    session, seeded_world, actor_for, manager_a1, manager_a2
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    other = RecycleBinService(session, actor_for(manager_a2))
    await other.restore(entity="accounts", record_id=acct.id)
    await session.refresh(acct)
    assert acct.is_deleted is False
    page = await other.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]


@pytest.fixture
def manager_org_b(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_b.id,
        email=f"rb-mgr-b-{uuid.uuid4().hex[:6]}@b.test",
        first_name="Rb", last_name="MgrB",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_b1.id,
    )
    session.add(mgr)
    return mgr


@pytest.mark.asyncio
async def test_another_orgs_deleted_record_is_never_listed_or_restorable(
    session, seeded_world, actor_for, manager_a1, manager_org_b
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    outsider = RecycleBinService(session, actor_for(manager_org_b))

    page = await outsider.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]

    with pytest.raises(NotFound):
        await outsider.restore(entity="accounts", record_id=acct.id)


@pytest.mark.asyncio
async def test_a_rep_can_neither_browse_nor_restore(
    session, seeded_world, actor_for, manager_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rep = RecycleBinService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.list_deleted(entity="accounts")
    with pytest.raises(PermissionDenied):
        await rep.restore(entity="accounts", record_id=acct.id)
    with pytest.raises(PermissionDenied):
        await rep.counts()


@pytest.mark.asyncio
async def test_a_converted_lead_is_history_not_a_deletion(
    session, seeded_world, actor_for, manager_a1
):
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    channel = f"rb-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()

    svc = LeadService(session, actor_for(seeded_world.user_rep_a1))
    lead = await svc.create(
        subject=f"RB closed {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
        company_name="RB Co",
    )
    await svc.close_without_conversion(lead.id, "duplicate of an existing lead")
    await session.flush()

    page = await RecycleBinService(session, actor_for(manager_a1)).list_deleted(entity="leads")
    assert str(lead.id) not in [i["id"] for i in page["items"]], (
        "a lead closed as a business outcome is history, not a restorable deletion"
    )


@pytest.mark.asyncio
async def test_an_unknown_entity_is_refused_not_guessed(session, seeded_world, actor_for, manager_a1):
    rb = RecycleBinService(session, actor_for(manager_a1))
    with pytest.raises(Validation):
        await rb.list_deleted(entity="invoices")


@pytest.mark.asyncio
async def test_purge_permanently_deletes_a_binned_record(
    session, seeded_world, actor_for, admin_a1
):
    from sqlalchemy import func, select

    from src.models.account import Account

    acct = await _deleted_account(session, seeded_world, actor_for, admin_a1)
    rb = RecycleBinService(session, actor_for(admin_a1))
    res = await rb.purge(entity="accounts", record_id=acct.id)
    assert res["permanent"] is True
    await session.flush()

    gone = (
        await session.execute(
            select(func.count(Account.id)).where(Account.id == acct.id)
        )
    ).scalar()
    assert gone == 0, "a purge must remove the row, not hide it"
    page = await rb.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]


@pytest.mark.asyncio
async def test_the_audit_trail_survives_the_purge(
    session, seeded_world, actor_for, admin_a1
):
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    acct = await _deleted_account(session, seeded_world, actor_for, admin_a1)
    await RecycleBinService(session, actor_for(admin_a1)).purge(
        entity="accounts", record_id=acct.id
    )
    await session.flush()

    actions = (
        (
            await session.execute(
                select(AuditLog.action).where(AuditLog.entity_id == acct.id)
            )
        )
        .scalars()
        .all()
    )
    assert "account.purged" in actions
    assert "account.deleted" in actions, "the earlier history survives too"


@pytest.mark.asyncio
async def test_purge_is_admin_only_even_for_a_manager_who_may_soft_delete(
    session, seeded_world, actor_for, manager_a1, admin_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))
    page = await rb.list_deleted(entity="accounts")
    assert str(acct.id) in [i["id"] for i in page["items"]]
    with pytest.raises(PermissionDenied):
        await rb.purge(entity="accounts", record_id=acct.id)


@pytest.mark.asyncio
async def test_a_live_record_cannot_be_purged_in_one_step(
    session, seeded_world, actor_for, admin_a1
):
    from src.schemas.account import AccountCreate

    live = await AccountService(session, actor_for(seeded_world.user_rep_a1)).create(
        AccountCreate(name=f"Live {uuid.uuid4().hex[:6]}", region_id=seeded_world.region_a1.id)
    )
    with pytest.raises(NotFound):
        await RecycleBinService(session, actor_for(admin_a1)).purge(
            entity="accounts", record_id=live.id
        )


@pytest.mark.asyncio
async def test_purge_is_refused_when_realized_revenue_would_be_orphaned(
    session, seeded_world, actor_for, admin_a1
):
    from datetime import UTC, date, datetime
    from decimal import Decimal

    from src.models.lead_source import LeadSource
    from src.models.revenue_actual import RevenueActual
    from src.models.service_offering import ServiceOffering
    from src.models.lead import SqlStatus
    from src.services.lead_service import LeadService
    from src.services.opportunity_service import OpportunityService

    rep = actor_for(seeded_world.user_rep_a1)
    channel = f"pg-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    lead = await LeadService(session, rep).create(
        subject=f"Purge {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
    )
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    opp = await OpportunityService(session, rep).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id,
        name=f"Purge deal {uuid.uuid4().hex[:6]}",
        service_offering_id=off.id,
        tcv_currency="USD",
        auto_account_name=f"Purge Co {uuid.uuid4().hex[:5]}",
    )
    now = datetime.now(UTC)
    session.add(
        RevenueActual(
            org_id=seeded_world.org_a.id, opportunity_id=opp.id,
            fiscal_year=now.year, fiscal_period=1,
            period_start=date(now.year, 1, 1), period_end=date(now.year, 1, 31),
            amount=Decimal("500.00"), currency="USD", source="manual",
            recognized_at=now, entered_by_user_id=admin_a1.id,
        )
    )
    await session.flush()
    await OpportunityService(session, actor_for(admin_a1)).delete(opp.id)
    await session.flush()

    with pytest.raises(Conflict) as err:
        await RecycleBinService(session, actor_for(admin_a1)).purge(
            entity="opportunities", record_id=opp.id
        )
    assert "actual" in str(err.value).lower()
