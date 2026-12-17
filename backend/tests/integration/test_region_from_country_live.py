
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.models.region import Region
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def admin(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def geo_regions(session, seeded_world):
    made = []
    for code, name, ccy in (
        ("ZDK", "Testland", "DKK"),
        ("ZQA", "Testqatar", "QAR"),
        ("ZME", "Testeast", "AED"),
    ):
        r = Region(org_id=seeded_world.org_a.id, code=code, name=name,
                   default_currency=ccy, is_active=True)
        session.add(r)
        made.append(r)
    await session.flush()
    return {r.name: r for r in made}


async def _import(svc, csv: str, name="acc.csv"):
    raw = csv.encode()
    analysis = await svc.analyze_file(
        entity_type="account", file_bytes=raw, file_name=name,
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="account", file_bytes=raw, file_name=name,
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    return analysis, counts


async def _account(session, name: str):
    return (
        await session.execute(
            select(Account.country, Region.code, Region.name)
            .join(Region, Region.id == Account.region_id)
            .where(Account.name == name)
        )
    ).one()


async def test_the_country_column_sets_the_region(
    session, seeded_world, admin, geo_regions,
):
    name = f"Geo Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Testland" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    got = await _account(session, name)
    assert got.country == "Testland"
    assert got.code == "ZDK"


async def test_a_STATED_region_still_wins_over_the_country(
    session, seeded_world, admin, geo_regions,
):
    name = f"Stated Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{name},Testqatar,Testland" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    got = await _account(session, name)
    assert got.code == "ZQA"
    assert got.country == "Testland"


async def test_a_country_with_no_region_leaves_the_region_BLANK(
    session, seeded_world, admin, geo_regions,
):
    name = f"Nowhere Co {uuid.uuid4().hex[:8]}"
    analysis, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Brazil" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    row = (
        await session.execute(
            select(Account.country, Account.region_id)
            .where(Account.name == name)
        )
    ).one()
    assert row.country == "Brazil"
    assert row.region_id is None
    assert analysis["region_plan"]["left_blank"] == 1
    assert analysis["region_plan"]["from_country"] == 0


async def test_it_matches_the_CANONICAL_country_name_too(
    session, seeded_world, admin,
):
    r = Region(
        org_id=seeded_world.org_a.id,
        code="ZCI", name="Côte d'Ivoire", default_currency="EUR", is_active=True,
    )
    session.add(r)
    await session.flush()

    name = f"Abidjan Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL
        + f"{name},Ivory Coast" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    got = await _account(session, name)
    assert got.code == "ZCI"
    assert got.country == "Côte d'Ivoire"


async def test_an_inactive_region_is_not_used(
    session, seeded_world, admin,
):
    r = Region(
        org_id=seeded_world.org_a.id,
        code="ZOLD", name="Retiredland", default_currency="USD", is_active=False)
    session.add(r)
    await session.flush()

    name = f"Retired Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Retiredland" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    row = (
        await session.execute(
            select(Account.region_id).where(Account.name == name)
        )
    ).scalar_one()
    assert row is None
    assert row != r.id


async def test_the_preview_counts_all_three_sources(
    session, seeded_world, admin, geo_regions,
):
    prefix = uuid.uuid4().hex[:6]
    csv = (
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{prefix} A,Testqatar,Testland" + NL
        + f"{prefix} B,,Testland" + NL
        + f"{prefix} C,,Brazil" + NL
        + f"{prefix} D,,," + NL
    ).encode()

    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="account", file_bytes=csv, file_name="mix.csv",
    )
    plan = analysis["region_plan"]

    assert plan["column"] == "Region"
    assert plan["country_column"] == "Address 1: Country/Region"
    assert plan["from_file"] == 1
    assert plan["from_country"] == 1
    assert plan["left_blank"] == 2
    assert "from_actor" not in plan


async def test_a_region_the_file_NAMES_but_we_lack_is_still_refused(
    session, seeded_world, admin, geo_regions,
):
    name = f"Bad Region Co {uuid.uuid4().hex[:8]}"
    analysis, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{name},EMEA,Testland" + NL,
    )

    assert counts["committed"] == 0
    assert "EMEA" in analysis["region_plan"]["unresolved_values"]


async def test_an_opportunity_takes_its_region_from_its_ACCOUNT(
    session, seeded_world, admin, geo_regions,
):
    from src.models.opportunity import Opportunity
    from src.services.account_service import AccountService
    from src.schemas.account import AccountCreate

    acct_name = f"Danish Customer {uuid.uuid4().hex[:8]}"
    await AccountService(session, admin).create(
        AccountCreate(name=acct_name, region_id=geo_regions["Testland"].id),
    )
    await session.flush()

    deal = f"Danish Deal {uuid.uuid4().hex[:8]}"
    raw = (
        "name,account_name,amount,currency" + NL
        + f"{deal},{acct_name},120000,USD" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="opportunity", file_bytes=raw, file_name="opp.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="opportunity", file_bytes=raw, file_name="opp.csv",
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    await session.flush()

    assert counts["failed"] == 0, counts
    got = (
        await session.execute(
            select(Opportunity.region_id).where(Opportunity.name == deal)
        )
    ).scalar_one()
    assert got == geo_regions["Testland"].id
    assert got != admin.region_id, "took the importer's region, not the customer's"


async def test_a_STATED_opportunity_region_still_wins_over_the_account(
    session, seeded_world, admin, geo_regions,
):
    from src.models.opportunity import Opportunity
    from src.services.account_service import AccountService
    from src.schemas.account import AccountCreate

    acct_name = f"Danish Customer {uuid.uuid4().hex[:8]}"
    await AccountService(session, admin).create(
        AccountCreate(name=acct_name, region_id=geo_regions["Testland"].id),
    )
    await session.flush()

    deal = f"Booked Elsewhere {uuid.uuid4().hex[:8]}"
    raw = (
        "name,account_name,amount,currency,region" + NL
        + f"{deal},{acct_name},120000,USD,Testqatar" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="opportunity", file_bytes=raw, file_name="opp2.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="opportunity", file_bytes=raw, file_name="opp2.csv",
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    got = (
        await session.execute(
            select(Opportunity.region_id).where(Opportunity.name == deal)
        )
    ).scalar_one()
    assert got == geo_regions["Testqatar"].id


async def test_the_columns_permit_absence_but_the_API_does_not(session):
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity
    from src.schemas.lead import LeadCreate
    from src.schemas.opportunity import OpportunityCreate

    assert Opportunity.__table__.c.account_id.nullable is True
    assert Opportunity.__table__.c.region_id.nullable is True
    assert Lead.__table__.c.region_id.nullable is True
    from src.models.account import Account

    assert Account.__table__.c.region_id.nullable is True

    assert OpportunityCreate.model_fields["account_id"].is_required()
    assert OpportunityCreate.model_fields["region_id"].is_required()
    assert LeadCreate.model_fields["region_id"].is_required()

async def test_a_lead_against_an_existing_account_inherits_its_region(
    session, seeded_world, admin, geo_regions,
):
    from src.models.lead import Lead
    from src.models.lead_source import LeadSource
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    session.add(LeadSource(
        org_id=seeded_world.org_a.id, code="inbound_marketing", label="Inbound",
    ))
    acct_name = f"Danish Co {uuid.uuid4().hex[:8]}"
    await AccountService(session, admin).create(
        AccountCreate(name=acct_name, region_id=geo_regions["Testland"].id),
    )
    await session.flush()

    subject = f"Danish lead {uuid.uuid4().hex[:8]}"
    raw = (
        "subject,account_name,source_channel" + NL
        + f"{subject},{acct_name},inbound_marketing" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="lead.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    await svc.upload_csv(
        entity_type="lead", file_bytes=raw, file_name="lead.csv",
        column_mapping=mapping,
    )
    await session.flush()

    got = (
        await session.execute(select(Lead.region_id).where(Lead.subject == subject))
    ).scalar_one()
    assert got == geo_regions["Testland"].id
    assert got != admin.region_id
