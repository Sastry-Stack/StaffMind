
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.integration.conftest import ensure_region

from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def admin(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id,
        user_id=u.id,
        role="org_admin",
        region_id=u.region_id,
        is_restricted_partner=False,
    )


@pytest.fixture
async def country_regions(session, seeded_world):
    await ensure_region(session, seeded_world.org_a.id, code="US", name="United States")
    await ensure_region(session, seeded_world.org_a.id, code="KR", name="Korea (South)")


async def _source(session, org_id):
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code="inbound_marketing", label="Inbound Marketing", is_active=True
    )
    session.add(sc)
    await session.flush()
    return sc


async def _lead_import(svc, csv: str):
    raw = csv.encode()
    analysis = await svc.analyze_file(
        entity_type="lead",
        file_bytes=raw,
        file_name="leads.csv",
        source_channel="inbound_marketing",
    )
    mapping = {s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")}
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=raw,
        file_name="leads.csv",
        column_mapping=mapping,
        source_channel="inbound_marketing",
    )
    return analysis, job


async def _region_of_lead(session, subject: str):
    return (
        await session.execute(
            select(Region.code)
            .join(Lead, Lead.region_id == Region.id)
            .where(Lead.subject == subject)
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_usa_on_a_lead_no_longer_fails_at_commit(
    session,
    seeded_world,
    admin,
    country_regions,
):
    w = seeded_world
    await _source(session, w.org_a.id)
    subject = f"Country Lead {uuid.uuid4().hex[:8]}"

    _, job = await _lead_import(
        BulkImportService(session, admin),
        f"Topic,Company,Country/Region{NL}{subject},Northwind Robotics,USA{NL}",
    )

    assert job.rows_failed == 0, "a country must never fail a row"
    assert job.rows_committed == 1
    assert await _region_of_lead(session, subject) == "US"


@pytest.mark.asyncio
async def test_the_preview_and_the_commit_agree_on_a_country_file(
    session,
    seeded_world,
    admin,
    country_regions,
):
    w = seeded_world
    await _source(session, w.org_a.id)
    rows = [f"Spread {uuid.uuid4().hex[:8]}" for _ in range(4)]
    csv = (
        "Topic,Company,Country/Region"
        + NL
        + NL.join(
            f"{s},Co {i},{v}"
            for i, (s, v) in enumerate(
                zip(rows, ("USA", "US", "United States", "Korea, Republic of"))
            )
        )
        + NL
    )

    analysis, job = await _lead_import(BulkImportService(session, admin), csv)

    assert job.rows_committed == analysis["importable_rows"], (
        "the preview promised a number the import did not deliver - this is "
        f"exactly pending.md §5: {analysis['importable_rows']} previewed, "
        f"{job.rows_committed} landed, {job.rows_failed} failed"
    )
    assert job.rows_failed == 0


@pytest.mark.asyncio
async def test_an_unknown_country_blanks_the_region_rather_than_refusing(
    session,
    seeded_world,
    admin,
    country_regions,
):
    w = seeded_world
    await _source(session, w.org_a.id)
    subject = f"Unplaceable {uuid.uuid4().hex[:8]}"

    _, job = await _lead_import(
        BulkImportService(session, admin),
        f"Topic,Company,Country/Region{NL}{subject},Freedonia Co,Freedonia{NL}",
    )

    assert job.rows_committed == 1, "an unknown country must not fail the row"
    assert await _region_of_lead(session, subject) is None


@pytest.mark.asyncio
async def test_a_stated_region_that_does_not_resolve_is_STILL_refused(
    session,
    seeded_world,
    admin,
    country_regions,
):
    w = seeded_world
    await _source(session, w.org_a.id)
    subject = f"Stated {uuid.uuid4().hex[:8]}"

    _, job = await _lead_import(
        BulkImportService(session, admin),
        f"Topic,Company,Region{NL}{subject},Nowhere Co,Atlantis{NL}",
    )

    assert job.rows_committed == 0
    assert job.rows_failed == 1, "a stated region we cannot honour is a refusal"


@pytest.mark.asyncio
async def test_a_deal_takes_the_country_when_its_account_has_no_region(
    session,
    seeded_world,
    admin,
    country_regions,
):
    from src.models.account import Account
    from src.services.account_service import normalize_name

    w = seeded_world
    acct_name = f"Regionless {uuid.uuid4().hex[:8]}"
    acct = Account(
        org_id=w.org_a.id, name=acct_name,
        normalized_name=normalize_name(acct_name), region_id=None,
    )
    session.add(acct)
    await session.flush()

    name = f"Country Deal {uuid.uuid4().hex[:8]}"
    svc = BulkImportService(session, admin)
    raw = (f"Topic,Account,Country/Region{NL}{name},{acct.name},USA{NL}").encode()
    analysis = await svc.analyze_file(
        entity_type="opportunity",
        file_bytes=raw,
        file_name="opps.csv",
    )
    mapping = {s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")}
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=raw,
        file_name="opps.csv",
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)

    assert counts["failed"] == 0, "a country must never fail a deal row either"
    code = (
        await session.execute(
            select(Region.code)
            .join(Opportunity, Opportunity.region_id == Region.id)
            .where(Opportunity.name == name)
        )
    ).scalar_one_or_none()
    assert code == "US"


@pytest.mark.asyncio
async def test_the_account_beats_a_country_but_loses_to_a_stated_region(
    session, seeded_world, admin, country_regions,
):
    from src.models.account import Account
    from src.services.account_service import normalize_name

    w = seeded_world
    await _source(session, w.org_a.id)
    kr = (
        await session.execute(
            select(Region).where(Region.org_id == w.org_a.id)
            .where(Region.code == "KR")
        )
    ).scalar_one()

    acct_name = f"Korean Co {uuid.uuid4().hex[:8]}"
    session.add(Account(
        org_id=w.org_a.id, name=acct_name,
        normalized_name=normalize_name(acct_name), region_id=kr.id,
    ))
    await session.flush()

    svc = BulkImportService(session, admin)

    quiet = f"Country Loses {uuid.uuid4().hex[:8]}"
    _, job = await _lead_import(
        svc, f"Topic,Account,Country/Region{NL}{quiet},{acct_name},USA{NL}",
    )
    assert job.rows_failed == 0
    assert await _region_of_lead(session, quiet) == "KR", (
        "a country must not override the territory that owns the account"
    )

    loud = f"Region Wins {uuid.uuid4().hex[:8]}"
    _, job = await _lead_import(
        svc, f"Topic,Account,Region{NL}{loud},{acct_name},United States{NL}",
    )
    assert job.rows_failed == 0
    assert await _region_of_lead(session, loud) == "US", (
        "a stated region is an assertion and still outranks the account"
    )
