"""An account's region comes from its country, when the file states no region.

Dynamics has **no Region field** — only `Address 1: Country/Region` — so the
org made its regions its countries (2026-09-09) and asked for that column to
drive the territory. Before this, all 1,001 imported accounts landed in one
region: the file had no Region column, every row inherited the region of the
admin running the import, and the result looked deliberate in a group-by.

Region governs who can ever SEE a record (Iron Rule 4) and is the dimension
targets are planned against (`gtm_targets.region_id`), so a fabricated one is
not cosmetic.

WHAT THIS IS NOT
----------------
Not a country→region mapping table. There is no rule here about which country
belongs to which sales region — only a lookup against regions **the org created
itself**, by code or name. An org that has not made its regions countries gets
nothing from this and keeps the old behaviour. That is the difference between
reading the org's own configuration and inventing a territory model.

PRECEDENCE, narrowest first
---------------------------
    a Region column that resolves  >  the country  >  the importing user
so a stated region can never be overridden by a guess, and an unresolvable
STATED region is still refused rather than quietly replaced.
"""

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
    """Three regions named after countries, as the org's own list now is.

    Owned by org_a. Phase 11a made regions org-scoped, which is what this
    module was always describing — its own docstring says the lookup is
    "against regions the org created itself" — but until then the rows had no
    owner and the claim was aspirational.
    """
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
    """One Dynamics column, both fields: the country is STORED as the country
    and RESOLVES the region."""
    name = f"Geo Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Testland" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    got = await _account(session, name)
    assert got.country == "Testland"      # kept as given (not a real country)
    assert got.code == "ZDK"              # and it chose the region


async def test_a_STATED_region_still_wins_over_the_country(
    session, seeded_world, admin, geo_regions,
):
    """Precedence, and the reason it is that way round: the country is a
    fallback for a column Dynamics does not have, never an override of one the
    user did map."""
    name = f"Stated Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{name},Testqatar,Testland" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    got = await _account(session, name)
    assert got.code == "ZQA"              # the Region column
    assert got.country == "Testland"      # the country is still stored


async def test_a_country_with_no_region_leaves_the_region_BLANK(
    session, seeded_world, admin, geo_regions,
):
    """The honest limit. The org has no Brazil region, so a Brazilian account
    cannot be filed in one — and refusing the row would lose the account over
    its territory.

    It used to fall back to the importing user's region. That is what 0077
    removed, at the org's insistence: a guessed territory cannot be found in
    the data, an empty one is a visible gap somebody can fill. The preview
    says how many.
    """
    name = f"Nowhere Co {uuid.uuid4().hex[:8]}"
    analysis, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Brazil" + NL,
    )
    await session.flush()

    assert counts["failed"] == 0
    # No join here: the account has NO region, and a join would drop the row.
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
    """A sheet and a region list rarely agree on spelling. The org's export
    says "Korea, Republic of" while a sensible region is named "Korea (South)",
    and "Ivory Coast" is the ASCII spelling of "Côte d'Ivoire" — in both cases
    only the CANONICAL name matches, so the raw value and the canonical one are
    both tried.

    Uses Côte d'Ivoire rather than Korea deliberately: the dev database already
    holds a "Korea (South)" region, so a test creating a second one with the
    same name proved nothing about canonicalisation — it matched the real row.
    Region names are not unique, and a fixture that collides with live config
    is a test that passes for the wrong reason.

    Since Phase 11a that collision is structurally impossible — the dev org's
    regions belong to the dev org and this fixture's belong to org_a — but the
    country is left as it is: the test is about canonicalisation, and changing
    it now would only re-prove the fix.
    """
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
    # And the country itself is stored canonically, not as the sheet wrote it.
    assert got.country == "Côte d'Ivoire"


async def test_an_inactive_region_is_not_used(
    session, seeded_world, admin,
):
    """A region retired in Settings must not come back through an import — it
    is hidden from every picker, so a record filed there would be unreachable
    by the people who work that territory."""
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
    # BLANK rather than the retired region, which is what this test is about.
    # It used to assert the actor fallback; since 0077 there is no fallback,
    # and the assertion that matters is unchanged: the retired region was not
    # used.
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
    """The number that was missing when 1,001 accounts went to one region: the
    mapping step now says how many rows land where, and why, before anything is
    written."""
    prefix = uuid.uuid4().hex[:6]
    csv = (
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{prefix} A,Testqatar,Testland" + NL     # from the Region column
        + f"{prefix} B,,Testland" + NL              # from the country
        + f"{prefix} C,,Brazil" + NL                # neither -> the actor
        + f"{prefix} D,,," + NL                     # nothing at all -> the actor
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
    # Was `from_actor` until 0077 — renamed WITH the behaviour, so a client
    # still reading the old key fails loudly rather than printing "they will
    # be filed under United States", which is now false.
    assert plan["left_blank"] == 2
    assert "from_actor" not in plan


async def test_a_region_the_file_NAMES_but_we_lack_is_still_refused(
    session, seeded_world, admin, geo_regions,
):
    """Unchanged, and it must stay that way: the file asserted something
    specific. Falling back to the country there would silently overrule what
    the user wrote — the difference between filling a gap and overriding an
    instruction."""
    name = f"Bad Region Co {uuid.uuid4().hex[:8]}"
    analysis, counts = await _import(
        BulkImportService(session, admin),
        "Account Name,Region,Address 1: Country/Region" + NL
        + f"{name},EMEA,Testland" + NL,
    )

    assert counts["committed"] == 0
    assert "EMEA" in analysis["region_plan"]["unresolved_values"]

# ── opportunities take their region from the customer ────────────────────────


async def test_an_opportunity_takes_its_region_from_its_ACCOUNT(
    session, seeded_world, admin, geo_regions,
):
    """Org, 2026-09-09: "the opps region should be populated by the acc it is
    in". The Dynamics opportunity export carries no region column at all, so
    without this every imported deal took the region of whoever ran the import
    — the same defect as the 1,001 accounts, one entity along."""
    from src.models.opportunity import Opportunity
    from src.services.account_service import AccountService
    from src.schemas.account import AccountCreate

    # An account in a region that is NOT the importer's.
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
    """The account is a sensible default, not a correction. If the file says
    which territory books the deal, it knows something we do not."""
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
    """This test used to assert the OPPOSITE, and that is the point.

    It was written as a tripwire — "`account_id` is NOT NULL, so a region-less
    deal is unreachable; if that ever changes, whoever changes it has to decide
    what it means for Iron Rule 4 first". The org then changed it (0076), and
    the decision it demanded is what this file now tests: an IMPORTED deal may
    have no customer and no territory, and the app still may not create one.

    Kept as a schema assertion because that asymmetry is the whole design and
    the easiest thing to undo by accident — tightening the column would break
    the migration, and relaxing the create schema would let a form make a
    customer-less deal.
    """
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity
    from src.schemas.lead import LeadCreate
    from src.schemas.opportunity import OpportunityCreate

    # The columns permit absence…
    assert Opportunity.__table__.c.account_id.nullable is True
    assert Opportunity.__table__.c.region_id.nullable is True
    assert Lead.__table__.c.region_id.nullable is True
    # …including an ACCOUNT since 0077. I argued the other way once — an
    # account is the anchor every region-scoped read hangs off, so a
    # region-less one is invisible to the people who work its territory, and
    # its CONTACTS are too. Both true; the org weighed them against 1,001
    # accounts sitting in a territory nobody chose, and chose the blank.
    from src.models.account import Account

    assert Account.__table__.c.region_id.nullable is True

    # The API refuses what the column allows.
    assert OpportunityCreate.model_fields["account_id"].is_required()
    assert OpportunityCreate.model_fields["region_id"].is_required()
    assert LeadCreate.model_fields["region_id"].is_required()

async def test_a_lead_against_an_existing_account_inherits_its_region(
    session, seeded_world, admin, geo_regions,
):
    """The same rule as an opportunity, for the same reason: a lead sitting in
    a different region from the company it names is a record two territories
    both think is theirs.

    Only on the EXISTING-ACCOUNT branch. A net-new-company lead has no account
    to inherit from — that is the case the org asked to resolve as NULL, and
    `leads.region_id` is still NOT NULL, so it keeps the documented default
    ("region default US", org 2026-08-20) until that changes.
    """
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
