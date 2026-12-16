"""A migrated lead is named for its topic AND its person (2026-08-21).

A Dynamics "subject" is a TOPIC, not an identifier: 151 leads in the real export
are called "AI", 64 "Microservices", 61 "Imagine23 Booth List". Our lead names
are unique org-wide (`LeadService._assert_subject_unique`, added 2026-08-12 so
the list cannot show two identical rows), so only the FIRST of each topic could
import — 476 leads were refused on that rule alone.

Org decision: compose the name — "AI" + Patti Kolodziejczyk becomes
"AI Patti Kolodziejczyk". The topic still reads first in the list; the row
becomes a distinct, searchable thing.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from src.models.lead import Lead
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.asyncio


HEADER = (
    "subject,first_name,last_name,company,email,phone,title,source_record_id,createdon\n"
)

def _ops(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


def _csv(account: str) -> str:
    return (
        "subject,first_name,last_name,company,email,phone,title,source_record_id,createdon\n"
        # the org's own example, twice on one topic — both must import
        f"AI,Patti,Kolodziejczyk,{account},,,,g-1,2024-03-15T14:50:32Z\n"
        f"AI,Kevin,Pollard,{account},,,,g-2,2024-03-15T14:50:33Z\n"
        # a third on the same topic with no person: keeps the bare topic
        f"AI,,,{account},,,,g-3,2024-03-15T14:50:34Z\n"
    )


async def test_two_leads_on_one_topic_both_import(session, seeded_world):
    """Before: the second was refused with "A lead named 'AI' already exists"."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    report = await svc.ingest_leads_csv(
        csv_text=_csv(w.account_a1.name), region_id=w.region_a1.id
    )
    assert report.leads_created == 3, report.errors

    subjects = set(
        (
            await session.execute(
                select(Lead.subject).where(Lead.org_id == w.org_a.id)
                .where(Lead.source_record_id.in_(["g-1", "g-2", "g-3"]))
            )
        ).scalars().all()
    )
    assert "AI Patti Kolodziejczyk" in subjects
    assert "AI Kevin Pollard" in subjects
    # No person on the row ⇒ nothing to append; the topic stands alone.
    assert "AI" in subjects


async def test_the_topic_still_reads_first(session, seeded_world):
    """Ordering matters for a human scanning the list: the topic groups the
    rows visually, the name distinguishes them. "Patti Kolodziejczyk AI" would
    scatter the topic across the alphabet."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    await svc.ingest_leads_csv(
        csv_text=_csv(w.account_a1.name), region_id=w.region_a1.id
    )
    subject = (
        await session.execute(
            select(Lead.subject).where(Lead.source_record_id == "g-1")
        )
    ).scalar_one()
    assert subject.startswith("AI ")


async def test_a_derived_subject_does_not_stutter(session, seeded_world):
    """A row with NO subject derives one from the company (or, failing that,
    the person). Composition must not also append the name, or a derived
    subject would read "Lead — A1 Inc Patti Kolodziejczyk" — and where the
    person is the derivation source, "Lead — Patti Kolodziejczyk Patti
    Kolodziejczyk".

    Written after the first version of this test asserted the wrong thing: it
    expected the person in the derived name, but `company or person` prefers
    the company, which is the better label when both exist.
    """
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    await svc.ingest_leads_csv(
        csv_text=(
            "subject,first_name,last_name,company,email,phone,title,source_record_id,createdon\n"
            f",Patti,Kolodziejczyk,{w.account_a1.name},,,,g-9,2024-03-15T14:50:32Z\n"
        ),
        region_id=w.region_a1.id,
    )
    subject = (
        await session.execute(
            select(Lead.subject).where(Lead.source_record_id == "g-9")
        )
    ).scalar_one()
    assert subject == f"Lead — {w.account_a1.name}", subject
    # The person is NOT appended to a derived subject — that is the stutter
    # this test exists to prevent.
    assert "Patti" not in subject


async def test_the_same_person_on_the_same_topic_twice_is_still_a_duplicate(
    session, seeded_world
):
    """Composition resolves topic collisions, not genuine duplicates. The real
    export lists 16 people twice under one topic; the second is refused, and
    that is the correct answer — it is the same lead."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    report = await svc.ingest_leads_csv(
        csv_text=(
            "subject,first_name,last_name,company,email,phone,title,source_record_id,createdon\n"
            f"AI,Patti,Kolodziejczyk,{w.account_a1.name},,,,g-a,2024-03-15T14:50:32Z\n"
            f"AI,Patti,Kolodziejczyk,{w.account_a1.name},,,,g-b,2024-03-15T14:50:33Z\n"
        ),
        region_id=w.region_a1.id,
    )
    assert report.leads_created == 1
    assert any("already exists" in e for e in report.errors), report.errors


async def test_re_import_is_still_idempotent(session, seeded_world):
    """Leads dedupe on the D365 GUID (0055), not the name — so changing how the
    name is built must not cause a re-run to create second copies."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    csv_text = _csv(w.account_a1.name)
    first = await svc.ingest_leads_csv(csv_text=csv_text, region_id=w.region_a1.id)
    await session.flush()
    again = await svc.ingest_leads_csv(csv_text=csv_text, region_id=w.region_a1.id)
    assert first.leads_created == 3
    assert again.leads_created == 0
    assert again.leads_dedup_skipped == 3


async def test_a_lead_with_no_company_and_no_account_is_imported(session, seeded_world):
    """Unanchored leads (2026-08-21). Rule 14 makes the capture FORM an
    exclusive choice — existing account or net-new company, never neither — and
    that is still right for a human typing a lead. It was wrong for migration:
    127 real people in the Dynamics export are badge scans with a name, a title
    and no employer ever recorded."""
    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    report = await svc.ingest_leads_csv(
        csv_text=(
            HEADER
            + "Att boomi customer,Hector,Gatica,,,,,g-nc1,2025-05-23T03:25:11Z\n"
        ),
        region_id=w.region_a1.id,
    )
    assert report.leads_created == 1, report.errors
    lead = (
        await session.execute(select(Lead).where(Lead.source_record_id == "g-nc1"))
    ).scalars().one()
    assert lead.account_id is None
    # None, not '' — an empty string is a value pretending to be a company name,
    # and it would render as a blank chip instead of an honest absence.
    assert lead.company_name is None
    assert lead.contact_last_name == "Gatica"
    # Leads carry their OWN region, so unlike contacts there is no scope to
    # inherit through an account — nothing is hidden by having none.
    assert lead.region_id == w.region_a1.id


async def test_an_unanchored_lead_is_visible_in_the_list(session, seeded_world):
    """The trap that bit contacts in 0065: imported, counted, and then hidden
    behind an inner join. `LeadService.list` already outer-joins accounts — this
    pins that it stays that way."""
    from src.services.lead_service import LeadService

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    await svc.ingest_leads_csv(
        csv_text=HEADER + "Badge scan,Arvind,Agrawal,,,,,g-nc2,2025-05-23T03:12:34Z\n",
        region_id=w.region_a1.id,
    )
    await session.flush()

    items, total = await LeadService(session, _ops(w)).list(limit=500)
    in_db = (
        await session.execute(
            select(func.count()).select_from(Lead)
            .where(Lead.org_id == w.org_a.id).where(Lead.is_deleted.is_(False))
        )
    ).scalar_one()
    assert total == in_db, "list() total hides leads that exist in the table"
    assert any(getattr(i, "source_record_id", None) == "g-nc2" for i in items)


async def test_converting_an_unanchored_lead_asks_for_the_company(session, seeded_world):
    """An unanchored lead must not quietly become a NAMELESS account on
    conversion. `convert_lead` already refuses without `auto_account_name`;
    this pins that an unanchored lead meets that refusal, and that the message
    says what to do next."""
    from src.core.exceptions import Validation
    from src.models.lead import LeadStatus, MqlStatus, SqlStatus
    from src.services.opportunity_service import OpportunityService

    w = seeded_world
    svc = DynamicsMigrationService(session, _ops(w))
    await svc.ingest_leads_csv(
        csv_text=HEADER + "Badge scan two,Jean,Ohlinger,,,,,g-nc3,2025-05-23T03:25:12Z\n",
        region_id=w.region_a1.id,
    )
    await session.flush()
    lead = (
        await session.execute(select(Lead).where(Lead.source_record_id == "g-nc3"))
    ).scalars().one()
    lead.status = LeadStatus.QUALIFIED
    lead.mql_status = MqlStatus.APPROVED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()

    with pytest.raises(Validation) as err:
        await OpportunityService(session, _ops(w)).convert_lead(lead_id=lead.id)
    assert "auto_account_name" in str(err.value)
