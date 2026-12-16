"""A migrated lead keeps its D365 BUDGET (2026-08-21).

Every imported lead showed a blank value. The cause was upstream of the
importer: the extract never selected `budgetamount`, which is what D365 calls a
lead's money field ("estimated value" is the opportunity term). No column, no
value — the importer had nothing to store.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.lead import Lead
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.asyncio

HEADER = (
    "subject,first_name,last_name,company,email,phone,title,source_record_id,"
    "createdon,estimated_value,currency\n"
)


def _ops(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


async def _imp(session, w, csv_text):
    return await DynamicsMigrationService(session, _ops(w)).ingest_leads_csv(
        csv_text=csv_text, region_id=w.region_a1.id
    )


async def _lead(session, sid):
    return (await session.execute(
        select(Lead).where(Lead.source_record_id == sid))).scalars().one()


async def test_the_budget_lands_on_the_lead(session, seeded_world):
    w = seeded_world
    report = await _imp(session, w, HEADER + (
        f"AI,Patti,Kolodziejczyk,{w.account_a1.name},,,,g-v1,"
        f"2024-03-15T14:50:32Z,150000,USD\n"
    ))
    assert report.leads_created == 1, report.errors
    lead = await _lead(session, "g-v1")
    assert lead.estimated_value == Decimal("150000")
    assert lead.currency == "USD"


async def test_a_spreadsheet_formatted_amount_survives(session, seeded_world):
    """The file has usually been through Excel by the time it reaches us."""
    w = seeded_world
    await _imp(session, w, HEADER + (
        f"AI,Kevin,Pollard,{w.account_a1.name},,,,g-v2,"
        f'2024-03-15T14:50:33Z,"$250,000.00",USD\n'
    ))
    assert (await _lead(session, "g-v2")).estimated_value == Decimal("250000.00")


async def test_a_blank_budget_stays_blank_and_still_imports(session, seeded_world):
    """Most D365 leads genuinely have no budget. That must be an absence, not a
    zero — a zero would drag weighted-pipeline maths down with fabricated data."""
    w = seeded_world
    report = await _imp(session, w, HEADER + (
        f"AI,No,Budget,{w.account_a1.name},,,,g-v3,2024-03-15T14:50:34Z,,\n"
    ))
    assert report.leads_created == 1, report.errors
    lead = await _lead(session, "g-v3")
    assert lead.estimated_value is None
    assert lead.currency is None


async def test_an_unreadable_amount_does_not_lose_the_lead(session, seeded_world):
    w = seeded_world
    report = await _imp(session, w, HEADER + (
        f"AI,Junk,Amount,{w.account_a1.name},,,,g-v4,2024-03-15T14:50:35Z,N/A,USD\n"
    ))
    assert report.leads_created == 1, report.errors
    assert (await _lead(session, "g-v4")).estimated_value is None


async def test_it_also_accepts_the_source_column_name(session, seeded_world):
    """A hand-built sheet says "budget"; the Dataverse API says "budgetamount".
    Both mean the same field, so both are read."""
    w = seeded_world
    await _imp(session, w, (
        "subject,first_name,last_name,company,source_record_id,createdon,budget\n"
        f"AI,Budget,Column,{w.account_a1.name},g-v5,2024-03-15T14:50:36Z,90000\n"
    ))
    assert (await _lead(session, "g-v5")).estimated_value == Decimal("90000")
