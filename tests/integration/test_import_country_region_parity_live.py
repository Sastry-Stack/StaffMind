"""A country resolves a region on EVERY entity, or blanks it. It never refuses.

pending.md §5, closed 2026-11-17.

WHAT WAS WRONG
--------------
Dynamics has no Region field, only `Address 1: Country/Region`, so on
2026-09-09 that header was aliased straight onto `region` for leads and
opportunities. It made a GEOGRAPHY behave like a STATED territory, and the two
are governed differently on purpose:

    account          country -> canonicalised -> region derived, else BLANK
    lead / deal      region  -> matched on code or name, exactly, else REFUSED

The refusal is right for a stated region — the file asserted something specific
and we could not honour it — and wrong for a country, which is a fact about
where a company is rather than a claim about which territory books the work.

Measured on the org's own export: `Country/Region` held `USA` on 36 lead rows.
The region is coded `US` and named `United States`, so `USA` matched neither
and all 36 failed AT COMMIT — after the preview had counted them as
importable. 751 previewed, 735 landed. The same cell on an ACCOUNT worked,
because that path canonicalises the country first. One spreadsheet, two
outcomes, decided by which entity was importing.

That is the preview-contradicts-commit defect this importer is otherwise
careful about, and it is the reason this file exists.

WHAT MUST NOT CHANGE
--------------------
`region` keeps its meaning everywhere. A STATED region that does not resolve is
still refused — test four. Loosening the country must not loosen the territory.
"""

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
    """The two spellings that broke, as the org's own region list writes them.

    `US` / `United States` is the pair that turns `USA` into a commit failure:
    the stated-region lookup matches code or name, and `USA` is neither.
    `Korea (South)` is the second half of the same bug — the export says
    `Korea, Republic of`, which only the canonical-country pass can match.
    """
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
    """Upload the way the UI does — analyse first, then send that mapping.

    The mapping matters here and nowhere else in this file: the whole fix is
    about WHICH field a `Country/Region` header lands on, so a test that
    hand-wrote canonical headers would assert nothing.
    """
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
    """THE reported case, in one row.

    `USA` is not the region's code (`US`) nor its name (`United States`), so
    before this it reached the stated-region lookup, matched nothing and failed
    the row. It is now read as a country, canonicalised, and resolves.
    """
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
    """The defect itself, stated as the contradiction it was.

    Four spellings the org's real file actually carried. What the preview
    promises and what the import delivers must be the same number — that is
    the whole complaint, and counting regions is downstream of it.
    """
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
    """Resolve-or-blank. A country we cannot place is not a reason to throw a
    lead away — NULL says the territory is unknown, and means it."""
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
    """The governance that had to survive the fix.

    Loosening the COUNTRY must not loosen the TERRITORY. A `Region` header is
    a claim about which territory books the work; if the org holds no such
    region we cannot honour it, and silently blanking it would file the record
    somewhere nobody chose.
    """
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
    """The opportunity half. Precedence is stated region > the account > the
    country, so this needs an account that supplies nothing.

    A D365 opportunity export carries no Region column at all, which is why
    the `Country/Region` header was pointed at `region` in the first place and
    why the same commit-time refusal reached deals.
    """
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
    """The question this file has to answer out loud: the account says one
    territory and the FILE says another - which wins?

    It depends on WHICH COLUMN the file used, and that distinction is the whole
    point of pending.md §5:

      * a `Region` column is an ASSERTION. The file says which territory books
        the work, and it knows something we do not, so it wins over the
        account.
      * a `Country` column is a FACT ABOUT GEOGRAPHY. It is a fallback for a
        territory nobody stated - so the account, which is the relationship we
        already hold, wins over it.

    BEHAVIOUR CHANGE, stated plainly: before 2026-11-17 a `Country/Region`
    header was aliased onto `region`, so the country was read as an assertion
    and BEAT the account. A lead on an account in Korea whose row said `USA`
    landed in the US. It now lands in Korea. That is the intended direction -
    "a lead in a different region from its own company is a record two
    territories both think is theirs" - but it does move rows, so it is pinned
    here rather than discovered.
    """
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

    # 1. Country says USA, the account says Korea -> the ACCOUNT wins.
    quiet = f"Country Loses {uuid.uuid4().hex[:8]}"
    _, job = await _lead_import(
        svc, f"Topic,Account,Country/Region{NL}{quiet},{acct_name},USA{NL}",
    )
    assert job.rows_failed == 0
    assert await _region_of_lead(session, quiet) == "KR", (
        "a country must not override the territory that owns the account"
    )

    # 2. A stated Region says United States -> the FILE wins.
    loud = f"Region Wins {uuid.uuid4().hex[:8]}"
    _, job = await _lead_import(
        svc, f"Topic,Account,Region{NL}{loud},{acct_name},United States{NL}",
    )
    assert job.rows_failed == 0
    assert await _region_of_lead(session, loud) == "US", (
        "a stated region is an assertion and still outranks the account"
    )
