"""Dynamics 365 OData first-time sync — credential-based live pull with the
ONE-TIME guardrail.

The OData connector pulls accounts, contacts, and opportunities directly
from a configured D365 tenant (mock rows under DYNAMICS_DEV_MOCK). Because
006-INTEGRATIONS §6 is migrate-and-cut-over — never continuous sync — each
(org, entity) pull may run exactly once: the `migration_runs` ledger row is
claimed at the start of the pull and its UNIQUE constraint makes a second
pull impossible at the database, not just in Python. CSV endpoints stay
open as the corrections path.

Runs in mock mode (DYNAMICS_DEV_MOCK default True): 2 accounts, 3 contacts
(one parented to an account the StaffMind doesn't hold), 3 opportunities (one
open, one historical Won, one orphan).
"""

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
    """These tests describe the IMPORTER, not the tenant — so pin the mock
    provider instead of inheriting whatever `.env` happens to say.

    They used to read `DYNAMICS_DEV_MOCK` from ambient config, which defaults to
    True and so passed quietly. The moment real credentials were configured
    (DYNAMICS_DEV_MOCK=False), all four pull tests started hitting the live
    tenant and failing with 403 — a test outcome that depended on a developer's
    local file, and would have broken CI the same way. `get_settings` is
    lru_cached, so the flag is patched on the cached object and restored after.
    """
    from src.core.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "DYNAMICS_DEV_MOCK", True, raising=False)
    yield


@pytest.mark.asyncio
async def test_accounts_pull_is_repeatable_and_never_duplicates(
    session, seeded_world
):
    """AMENDED 2026-08-20: the pull used to be refused the second time. The org
    asked for it to be repeatable, and it is safe because duplicates are
    prevented per ROW — accounts match on normalized_name, so a re-pull re-reads
    Dynamics and SKIPS what is already here.

    So the assertion flipped: the second pull must SUCCEED, and must create
    nothing. That second half is what makes the first half safe, and is the more
    important of the two."""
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

    # SECOND pull: allowed, and it creates nothing because both accounts are
    # already here. `rows_skipped` is how the run reports that honestly.
    again = await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    assert again.succeeded
    assert again.accounts_created == 0
    assert again.accounts_dedup_skipped == 2

    # TWO runs on the ledger now — it is a history, not a one-time slot.
    runs = (
        await session.execute(
            select(MigrationRun)
            .where(MigrationRun.org_id == w.org_a.id)
            .where(MigrationRun.entity == "accounts")
        )
    ).scalars().all()
    assert len(runs) == 2

    # Still exactly 2 imported accounts — nothing was pulled twice.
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
    """Contacts land on the account matching their D365 parent by name; a
    parent the StaffMind doesn't hold is an honest error, never a guess. The
    guardrail is PER ENTITY — the accounts lock doesn't block contacts."""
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

    # Repeatable since 2026-08-20: the second pull is ALLOWED — no Conflict —
    # and creates nothing, because per-row idempotency skips what is here.
    #
    # `succeeded` is deliberately NOT asserted: these mock fixtures include a
    # row that cannot be imported by design (an orphan account / an unanchorable
    # lead), so the report carries that error on EVERY run including the first.
    # Asserting it would test the fixture, not the re-pull.
    again = await svc.ingest_contacts_odata()
    assert again.contacts_created == 0


@pytest.mark.asyncio
async def test_contacts_orphan_falls_back_to_default_account(session, seeded_world):
    """With a default account given, the unmatched parent lands there
    instead of erroring — an explicit choice, still never a guess."""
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
    """Opps carry dynamics source keys (DB-level idempotency, migration
    0055); stage is remapped; the historical Won imports with close_outcome
    set under migration authority."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    off = await _offering(session, w.org_a.id)
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    report = await svc.ingest_opportunities_odata(
        region_id=w.region_a1.id, default_service_offering_id=off.id
    )
    assert report.opportunities_created == 2
    assert len(report.errors) == 1  # the orphan deal

    open_opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Acme Cloud Migration")
        )
    ).scalars().one()
    assert open_opp.source_system == "dynamics"
    assert open_opp.source_record_id == "20000000-0000-0000-0000-000000000001"
    assert open_opp.stage == OppStage.DEVELOPING  # salesstage 1 → developing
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

    # Repeatable since 2026-08-20: the second pull is ALLOWED — no Conflict —
    # and creates nothing, because per-row idempotency skips what is here.
    #
    # `succeeded` is deliberately NOT asserted: these mock fixtures include a
    # row that cannot be imported by design (an orphan account / an unanchorable
    # lead), so the report carries that error on EVERY run including the first.
    # Asserting it would test the fixture, not the re-pull.
    again = await svc.ingest_opportunities_odata(region_id=w.region_a1.id)
    assert again.opportunities_created == 0


@pytest.mark.asyncio
async def test_leads_pull_branches_and_locks(session, seeded_world):
    """A lead whose D365 company matches an imported account lands on that
    account (existing branch); an unknown company becomes a net-new-company
    lead with the typed person; a row with nothing to anchor on is an
    honest error. One-time per org. Leads carry dynamics source keys."""
    from src.models.lead import Lead

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)

    report = await svc.ingest_leads_odata(region_id=w.region_a1.id)
    assert report.leads_created == 2
    assert len(report.errors) == 1  # the anchorless row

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
    assert net_new.subject  # derived from the company name

    # Repeatable since 2026-08-20: the second pull is ALLOWED — no Conflict —
    # and creates nothing, because per-row idempotency skips what is here.
    #
    # `succeeded` is deliberately NOT asserted: these mock fixtures include a
    # row that cannot be imported by design (an orphan account / an unanchorable
    # lead), so the report carries that error on EVERY run including the first.
    # Asserting it would test the fixture, not the re-pull.
    again = await svc.ingest_leads_odata(region_id=w.region_a1.id)
    assert again.leads_created == 0


@pytest.mark.asyncio
async def test_csv_corrections_path_stays_open_after_odata_lock(
    session, seeded_world
):
    """The one-time guardrail fences the LIVE PULL only — CSV migration (the
    corrections path) still works after the OData pull has run."""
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
    """The Settings → D365 Migration UI reads /migration/status: config flags
    (never secrets) + this org's consumed one-time slots. After a pull, the
    run appears with honest counts; other orgs' runs never leak (IR-4)."""
    from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    # A foreign org's run must not appear in org A's status.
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
    """Repeatable is not concurrent.

    Dropping the one-time constraint also dropped the accidental protection it
    gave: two people pressing Run pull together would read the same Dynamics
    rows twice and race each other's dedup checks. That is now a PARTIAL unique
    index over in-flight runs (`completed_at IS NULL`), so the second claim
    fails in the DATABASE rather than depending on a Python check winning the
    race.

    Simulated by leaving a claim unfinished — exactly the state a pull is in
    while it runs.
    """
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

    # And once it finishes, the entity is pullable again — an interrupted or
    # completed run must never lock the entity permanently.
    in_flight.completed_at = datetime.now(UTC)
    await session.flush()
    report = await svc.ingest_accounts_odata(region_id=w.region_a1.id)
    assert report.accounts_created == 2
