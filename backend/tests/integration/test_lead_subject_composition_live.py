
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
        f"AI,Patti,Kolodziejczyk,{account},,,,g-1,2024-03-15T14:50:32Z\n"
        f"AI,Kevin,Pollard,{account},,,,g-2,2024-03-15T14:50:33Z\n"
        f"AI,,,{account},,,,g-3,2024-03-15T14:50:34Z\n"
    )


async def test_two_leads_on_one_topic_both_import(session, seeded_world):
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
    assert "AI" in subjects


async def test_the_topic_still_reads_first(session, seeded_world):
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
    assert "Patti" not in subject


async def test_the_same_person_on_the_same_topic_twice_is_still_a_duplicate(
    session, seeded_world
):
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
    assert lead.company_name is None
    assert lead.contact_last_name == "Gatica"
    assert lead.region_id == w.region_a1.id


async def test_an_unanchored_lead_is_visible_in_the_list(session, seeded_world):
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
