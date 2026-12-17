
from __future__ import annotations

import uuid

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, PermissionDenied
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.migration_run import MigrationRun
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


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


@pytest.fixture(autouse=True)
def _force_mock_provider(monkeypatch):
    from src.core.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "DYNAMICS_DEV_MOCK", True, raising=False)
    yield


@pytest.mark.asyncio
async def test_accounts_pull_is_repeatable_and_never_duplicates(
    session, seeded_world
):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))

    report = await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    assert report.accounts_created == 2
    assert report.succeeded

    run = (
        await session.execute(
            select(MigrationRun)
            .where(MigrationRun.org_id == w.org_a.id)
            .where(MigrationRun.entity == "accounts")
        )
    ).scalar_one()
    assert run.completed_at is not None
    assert run.rows_created == 2
    assert run.run_by_user_id == w.user_exec_a.id

    again = await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    assert again.succeeded
    assert again.accounts_created == 0
    assert again.accounts_dedup_skipped == 2

    runs = (
        await session.execute(
            select(MigrationRun)
            .where(MigrationRun.org_id == w.org_a.id)
            .where(MigrationRun.entity == "accounts")
        )
    ).scalars().all()
    assert len(runs) == 2

    names = (
        await session.execute(
            select(Account.name)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name.in_(["Acme Pvt Ltd", "Globex Industries"]))
        )
    ).scalars().all()
    assert sorted(names) == ["Acme Pvt Ltd", "Globex Industries"]


@pytest.mark.asyncio
async def test_contacts_pull_links_by_account_and_errors_orphans(
    session, seeded_world
):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    report = await svc.ingest_contacts_odata()
    assert report.contacts_created == 2
    assert len(report.errors) == 1
    assert "Unknown Holdings" in report.errors[0]

    jane = (
        await session.execute(
            select(Contact).where(Contact.email == "jane.doe@acme.example")
        )
    ).scalars().one()
    acme = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == "Acme Pvt Ltd")
        )
    ).scalars().one()
    assert jane.account_id == acme.id

    again = await svc.ingest_contacts_odata()
    assert again.contacts_created == 0


@pytest.mark.asyncio
async def test_contacts_orphan_falls_back_to_default_account(session, seeded_world):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    acme = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == "Acme Pvt Ltd")
        )
    ).scalars().one()

    report = await svc.ingest_contacts_odata(default_account_id=acme.id)
    assert report.contacts_created == 3
    assert report.errors == []


@pytest.mark.asyncio
async def test_opportunities_pull_source_keys_stage_and_outcome(
    session, seeded_world
):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    off = await _offering(session, w.org_a.id)
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    report = await svc.ingest_opportunities_odata(
        region_id=w.region_a1.id, default_service_offering_id=off.id
    )
    assert report.opportunities_created == 2
    assert len(report.errors) == 1

    open_opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Acme Cloud Migration")
        )
    ).scalars().one()
    assert open_opp.source_system == "dynamics"
    assert open_opp.source_record_id == "20000000-0000-0000-0000-000000000001"
    assert open_opp.stage == OppStage.DEVELOPING
    assert open_opp.close_outcome is None

    won_opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Globex Platform Build")
        )
    ).scalars().one()
    assert won_opp.close_outcome == CloseOutcome.WON
    assert won_opp.close_outcome_at is not None

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == won_opp.id,
                AuditLog.action == "opportunity.created_via_odata_migration",
            )
        )
    ).scalars().first()
    assert audit is not None

    again = await svc.ingest_opportunities_odata(region_id=w.region_a1.id)
    assert again.opportunities_created == 0


@pytest.mark.asyncio
async def test_leads_pull_branches_and_locks(session, seeded_world):
    from src.models.lead import Lead

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    report = await svc.ingest_leads_odata(region_id=w.region_a1.id)
    assert report.leads_created == 2
    assert len(report.errors) == 1

    acme = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == "Acme Pvt Ltd")
        )
    ).scalars().one()

    existing_branch = (
        await session.execute(
            select(Lead).where(
                Lead.org_id == w.org_a.id,
                Lead.source_record_id == "30000000-0000-0000-0000-000000000001",
            )
        )
    ).scalars().one()
    assert existing_branch.account_id == acme.id
    assert existing_branch.source_system == "dynamics"

    net_new = (
        await session.execute(
            select(Lead).where(
                Lead.org_id == w.org_a.id,
                Lead.source_record_id == "30000000-0000-0000-0000-000000000002",
            )
        )
    ).scalars().one()
    assert net_new.account_id is None
    assert net_new.company_name == "Stark Metals"
    assert net_new.contact_email == "tony@starkmetals.example"
    assert net_new.subject

    again = await svc.ingest_leads_odata(region_id=w.region_a1.id)
    assert again.leads_created == 0


@pytest.mark.asyncio
async def test_csv_corrections_path_stays_open_after_odata_lock(
    session, seeded_world
):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    csv_text = "name,domain\nWayne Enterprises,wayne.example\n"
    report = await svc.ingest_accounts_csv(
        csv_text=csv_text, region_id=w.region_a1.id
    )
    assert report.accounts_created == 1


@pytest.mark.asyncio
async def test_migration_status_reports_consumed_slots(session, seeded_world):
    from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    session.add(MigrationRun(
        org_id=w.org_b.id, connector=ODATA_CONNECTOR, entity="contacts",
    ))
    await session.flush()

    runs = (
        await session.execute(
            select(MigrationRun)
            .where(MigrationRun.org_id == w.org_a.id)
            .where(MigrationRun.connector == ODATA_CONNECTOR)
        )
    ).scalars().all()
    assert [r.entity for r in runs] == ["accounts"]
    assert runs[0].rows_created == 2
    assert runs[0].completed_at is not None


@pytest.mark.asyncio
async def test_rep_cannot_run_odata_pulls(session, seeded_world, actor_for):
    w = seeded_world
    svc = DynamicsMigrationService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    with pytest.raises(PermissionDenied):
        await svc.ingest_contacts_odata()
    with pytest.raises(PermissionDenied):
        await svc.ingest_leads_odata(region_id=w.region_a1.id)
    with pytest.raises(PermissionDenied):
        await svc.ingest_opportunities_odata(region_id=w.region_a1.id)


@pytest.mark.asyncio
async def test_a_second_pull_of_the_same_entity_at_the_same_time_is_refused(
    session, seeded_world
):
    from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))

    in_flight = MigrationRun(
        org_id=w.org_a.id,
        connector=ODATA_CONNECTOR,
        entity="accounts",
        run_by_user_id=w.user_exec_a.id,
    )
    session.add(in_flight)
    await session.flush()
    assert in_flight.completed_at is None

    with pytest.raises(Conflict, match="already running"):
        await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    in_flight.completed_at = datetime.now(UTC)
    await session.flush()
    report = await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    assert report.accounts_created == 2
