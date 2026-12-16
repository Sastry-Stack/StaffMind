"""Dynamics CSV corrections path — leads importer + contacts account column
+ opportunity source keys (2026-08-04).

Added for the browser-session migration route: data extracted from a live
D365 tenant is imported as CSV, so the CSV path needed (a) a leads importer
(none existed — OData-only before), (b) an `account` column on contacts so
2,887 real contacts don't pile onto one default account, (c) source-key
idempotency on opportunities so re-importing the same export never
duplicates pipeline. Lead-row semantics are ONE brain (`_import_one_lead`,
rule 12) shared with the OData pull.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.account import Account, AccountStatus
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.integration


def _ops_actor(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="sales_ops",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _account(session, org_id, region_id, name):
    from src.services.account_service import normalize_name

    a = Account(
        org_id=org_id, name=name, normalized_name=normalize_name(name),
        region_id=region_id, account_status=AccountStatus.PROSPECT,
    )
    session.add(a)
    await session.flush()
    return a


@pytest.mark.asyncio
async def test_leads_csv_branches_dedup_and_idempotency(session, seeded_world):
    """Matched company → existing-account lead; unknown company → net-new;
    re-import of the same source_record_id is skipped, never duplicated."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    acme = await _account(session, w.org_a.id, w.region_a1.id, "Acme Pvt Ltd")

    csv_text = (
        "subject,first_name,last_name,company,email,phone,title,source_record_id\n"
        'Acme expansion,Priya,Nair,Acme Pvt Ltd,"priya@acme.example, priya2@acme.example",,IT Director,L-001\n'
        ",Tony,Stark,Stark Metals,tony@stark.example,,CEO,L-002\n"
        ",,,,,,,L-003\n"
    )
    report = await svc.ingest_leads_csv(csv_text=csv_text, region_id=w.region_a1.id)
    assert report.leads_created == 2
    assert len(report.errors) == 1  # L-003: nothing to anchor on

    existing = (
        await session.execute(
            select(Lead).where(
                Lead.org_id == w.org_a.id, Lead.source_record_id == "L-001"
            )
        )
    ).scalars().one()
    assert existing.account_id == acme.id
    # A D365 multi-email list is sanitized to its first address at the door
    # (stored raw it would have 500'd every list render).
    assert existing.contact_email == "priya@acme.example"

    net_new = (
        await session.execute(
            select(Lead).where(
                Lead.org_id == w.org_a.id, Lead.source_record_id == "L-002"
            )
        )
    ).scalars().one()
    assert net_new.account_id is None
    assert net_new.company_name == "Stark Metals"
    assert net_new.subject  # derived from company

    # Re-import: both keyed rows skip, the error row errors again — nothing new.
    report2 = await svc.ingest_leads_csv(csv_text=csv_text, region_id=w.region_a1.id)
    assert report2.leads_created == 0
    assert report2.leads_dedup_skipped == 2


@pytest.mark.asyncio
async def test_contacts_csv_account_column_and_email_dedup(session, seeded_world):
    """A row's `account` column resolves by normalized name; unmatched rows
    fall back to default_account_id when given, else error; an email already
    in the org is skipped (idempotent re-import)."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    acme = await _account(session, w.org_a.id, w.region_a1.id, "Acme Pvt Ltd")
    other = await _account(session, w.org_a.id, w.region_a1.id, "Fallback Co")

    csv_text = (
        "first_name,last_name,email,account\n"
        "Jane,Doe,jane@acme.example,Acme Pvt Ltd\n"
        "Bob,Ray,bob@nowhere.example,Ghost Corp\n"
        "Sam,Odd,not-an-email,Acme Pvt Ltd\n"
    )
    # No default: the unmatched account is an honest error; so is a junk
    # email (contacts REQUIRE a valid one — never store what can't render).
    report = await svc.ingest_contacts_csv(csv_text=csv_text)
    assert report.contacts_created == 1
    assert len(report.errors) == 2
    jane = (
        await session.execute(
            select(Contact).where(Contact.email == "jane@acme.example")
        )
    ).scalars().one()
    assert jane.account_id == acme.id

    # With a default: the unmatched row lands there; Jane's email dedups.
    report2 = await svc.ingest_contacts_csv(
        csv_text=csv_text, default_account_id=other.id
    )
    assert report2.contacts_created == 1
    assert report2.contacts_dedup_skipped == 1
    bob = (
        await session.execute(
            select(Contact).where(Contact.email == "bob@nowhere.example")
        )
    ).scalars().one()
    assert bob.account_id == other.id


@pytest.mark.asyncio
async def test_reassign_owner_on_account_and_opportunity(session, seeded_world, actor_for):
    """Owner reassignment (built for the D365 owner sync — imported records
    must carry their REAL owners, not the importing service account).
    Mirrors LeadService.reassign: manager+ gate, shared active-owner guard,
    audit row. A rep is refused."""
    from src.core.exceptions import PermissionDenied
    from src.models.audit_log import AuditLog
    from src.services.account_service import AccountService
    from src.services.opportunity_service import OpportunityService

    w = seeded_world
    ops = _ops_actor(w)
    svc = DynamicsMigrationService(session, ops)
    acct = await _account(session, w.org_a.id, w.region_a1.id, "Owner Corp")
    report = await svc.ingest_opportunities_csv(
        csv_text=("name,account,amount,currency,stage,status,source_record_id\n"
                  "Owner Deal,Owner Corp,1000,USD,Develop,Open,OWN-1\n"),
        region_id=w.region_a1.id,
    )
    assert report.opportunities_created == 1
    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.source_record_id == "OWN-1")
        )
    ).scalars().one()

    mgr = actor_for(w.user_exec_a)  # exec is in the reassign gate
    new_owner = w.user_rep_a1.id
    await AccountService(session, mgr).reassign(acct.id, new_owner)
    await OpportunityService(session, mgr).reassign(opp.id, new_owner)
    assert acct.owner_user_id == new_owner
    assert opp.owner_user_id == new_owner

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == opp.id,
                AuditLog.action == "opportunity.owner_changed",
            )
        )
    ).scalars().first()
    assert audit is not None

    with pytest.raises(PermissionDenied):
        await AccountService(session, actor_for(w.user_rep_a1)).reassign(
            acct.id, w.user_exec_a.id
        )


@pytest.mark.asyncio
async def test_same_timestamp_rows_paginate_without_dup_or_skip(
    session, seeded_world
):
    """Pagination must be deterministic when rows share the sort value.
    A bulk import writes every row with the SAME created_at (Postgres now()
    is transaction-stable), and ORDER BY created_at alone let Postgres
    return one row on two pages while another never appeared — the D365
    reconciliation caught a 457-row import where page-walking yielded 456
    unique opps (one twice) and one ('TSK New Opp - Robert Baldwin') never.
    The fix is an `id` tiebreaker on every entity list ORDER BY."""
    from src.services.opportunity_service import OpportunityService

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await _account(session, w.org_a.id, w.region_a1.id, "Pager Corp")
    rows = "".join(
        f"Deal {i:02d},Pager Corp,1000,USD,Develop,Open,P-{i:03d}\n"
        for i in range(9)
    )
    report = await svc.ingest_opportunities_csv(
        csv_text="name,account,amount,currency,stage,status,source_record_id\n" + rows,
        region_id=w.region_a1.id,
    )
    assert report.opportunities_created == 9

    opp_svc = OpportunityService(session, _ops_actor(w))
    seen: list[str] = []
    for offset in range(0, 12, 2):  # walk pages of 2
        items, total = await opp_svc.list(limit=2, offset=offset)
        seen += [str(o.id) for o in items]
    assert len(seen) == len(set(seen)), "a row appeared on two pages"
    assert len(set(seen)) == 9, "a row was skipped by pagination"


@pytest.mark.asyncio
async def test_opportunities_csv_source_keys_make_reimport_idempotent(
    session, seeded_world
):
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops_actor(w))
    await _account(session, w.org_a.id, w.region_a1.id, "Globex Corp")

    csv_text = (
        "name,account,amount,currency,stage,status,source_record_id\n"
        "Globex Cloud,Globex Corp,250000,USD,Develop,Open,O-001\n"
    )
    report = await svc.ingest_opportunities_csv(
        csv_text=csv_text, region_id=w.region_a1.id
    )
    assert report.opportunities_created == 1

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.name == "Globex Cloud")
        )
    ).scalars().one()
    assert opp.source_system == "dynamics"
    assert opp.source_record_id == "O-001"

    report2 = await svc.ingest_opportunities_csv(
        csv_text=csv_text, region_id=w.region_a1.id
    )
    assert report2.opportunities_created == 0
    assert report2.opportunities_dedup_skipped == 1
