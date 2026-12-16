"""Imported records belong to their SOURCE owner, not to whoever imported.

732 leads landed owned by "Local Admin" because the extract carried no owner
column and the importer stamped the acting user. `convert_lead` already states
the rule for the whole codebase — "the converting actor (often marketing/ops)
must never silently become the owner" — and an import is that situation at
scale: every ranked queue, quota roll-up and notification follows the wrong
person, invisibly, because the data looks correctly assigned.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.lead import Lead
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.asyncio

HEADER = (
    "subject,first_name,last_name,company,email,phone,title,source_record_id,"
    "createdon,owner_email,owner_name\n"
)


def _ops(w):
    """An ORG_ADMIN importer — deliberately NOT the rep who should own the rows."""
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


async def _import(session, w, csv_text):
    svc = DynamicsMigrationService(session, _ops(w))
    return await svc.ingest_leads_csv(csv_text=csv_text, region_id=w.region_a1.id)


async def test_the_owner_email_from_the_source_wins(session, seeded_world):
    w = seeded_world
    rep = w.user_rep_a1
    report = await _import(session, w, HEADER + (
        f"AI,Patti,Kolodziejczyk,{w.account_a1.name},,,,g-o1,"
        f"2024-03-15T14:50:32Z,{rep.email},\n"
    ))
    assert report.leads_created == 1, report.errors
    lead = (await session.execute(
        select(Lead).where(Lead.source_record_id == "g-o1"))).scalars().one()
    assert lead.owner_user_id == rep.id
    assert lead.owner_user_id != _ops(w).user_id, "the importer took ownership"


async def test_the_owner_name_resolves_when_there_is_no_email(session, seeded_world):
    w = seeded_world
    rep = w.user_rep_a1
    full = f"{rep.first_name} {rep.last_name}"
    await _import(session, w, HEADER + (
        f"AI,Kevin,Pollard,{w.account_a1.name},,,,g-o2,"
        f"2024-03-15T14:50:33Z,,{full}\n"
    ))
    lead = (await session.execute(
        select(Lead).where(Lead.source_record_id == "g-o2"))).scalars().one()
    assert lead.owner_user_id == rep.id


async def test_an_owner_we_do_not_have_is_REPORTED_not_silently_swallowed(
    session, seeded_world
):
    """Lead.owner_user_id is NOT NULL, so the importing user remains the
    fallback — but the report must say so by name, or the book looks correctly
    assigned when it is not."""
    w = seeded_world
    report = await _import(session, w, HEADER + (
        f"AI,Someone,Else,{w.account_a1.name},,,,g-o3,"
        f"2024-03-15T14:50:34Z,leaver@nowhere.example,Former Employee\n"
    ))
    assert report.leads_created == 1, report.errors
    lead = (await session.execute(
        select(Lead).where(Lead.source_record_id == "g-o3"))).scalars().one()
    assert lead.owner_user_id == _ops(w).user_id  # NOT NULL forces a fallback
    assert report.owner_unmatched, "an unmatched owner must be visible"
    assert any("leaver@nowhere.example" in k for k in report.owner_unmatched)


async def test_no_owner_column_keeps_the_old_behaviour(session, seeded_world):
    """A file without owner columns must still import — the fix must not make
    the owner mandatory."""
    w = seeded_world
    plain = (
        "subject,first_name,last_name,company,email,phone,title,source_record_id,createdon\n"
        f"AI,No,Owner,{w.account_a1.name},,,,g-o4,2024-03-15T14:50:35Z\n"
    )
    report = await _import(session, w, plain)
    assert report.leads_created == 1, report.errors
    lead = (await session.execute(
        select(Lead).where(Lead.source_record_id == "g-o4"))).scalars().one()
    assert lead.owner_user_id == _ops(w).user_id
    assert not report.owner_unmatched, "a file with no owner column is not an unmatched owner"


async def test_accounts_and_opportunities_also_take_the_source_owner(
    session, seeded_world
):
    """Not just leads. Every migrated entity used to be stamped with the
    importing admin — 1,000 accounts, 3,117 contacts and 483 opportunities all
    showed "Local Admin". The extract now carries the owner for all four, so
    each import path must actually use it.
    """
    from src.models.account import Account
    from src.models.opportunity import Opportunity

    w = seeded_world
    rep = w.user_rep_a1
    svc = DynamicsMigrationService(session, _ops(w))

    acct_report = await svc.ingest_accounts_csv(
        csv_text=(
            "name,domain,country,createdon,owner_email,owner_name\n"
            f"Ownerful Ltd,,US,2021-01-02T00:00:00Z,{rep.email},\n"
        ),
        region_id=w.region_a1.id,
    )
    assert acct_report.accounts_created == 1, acct_report.errors
    acct = (
        await session.execute(
            select(Account).where(Account.org_id == w.org_a.id)
            .where(Account.name == "Ownerful Ltd")
        )
    ).scalars().one()
    assert acct.owner_user_id == rep.id
    assert acct.owner_user_id != _ops(w).user_id

    opp_report = await svc.ingest_opportunities_csv(
        csv_text=(
            "name,account,amount,currency,stage,status,probability,close_date,"
            "source_record_id,createdon,owner_email,owner_name\n"
            f"Deal One,Ownerful Ltd,50000,USD,Develop,Open,40,2026-09-30,"
            f"opp-own-1,2025-01-02T00:00:00Z,{rep.email},\n"
        ),
        region_id=w.region_a1.id,
    )
    assert opp_report.opportunities_created == 1, opp_report.errors
    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.source_record_id == "opp-own-1")
        )
    ).scalars().one()
    assert opp.owner_user_id == rep.id, "the importing admin took the deal"
