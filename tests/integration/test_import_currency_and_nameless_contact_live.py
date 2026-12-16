"""Two real import failures from 2026-09-09, reproduced through the importer.

**1. "US Dollar" in a three-character column.** The leads preview said 486 rows
were ready; the commit then failed all 486 on

    StringDataRightTruncationError: value too long for type character(3)

The opportunity path was worse and did not fail at all: `[:3].upper()` stored
**"US "** and filed the deal in a currency that does not exist.

**2. A contact with no first name.** Dynamics requires only a last name, so a
real export carries rows with the first name blank. Both columns were NOT NULL,
so the row imported with `""` as a name.

The preview half is the point of this file as much as the commit half: the
first failure was 486 identical errors AFTER the user pressed import, on a
value that could not possibly have fitted. A refusal the preview cannot predict
is a refusal the user meets at the worst moment.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.contact import Contact
from src.models.lead import Lead
from src.models.lead_source import LeadSource
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def admin(seeded_world):
    """An org_admin actor, the way the other import suites build one: the
    fixture roster has no admin USER, and an import is an admin action."""
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _analyze_and_commit(svc, entity, csv: bytes, name: str, **kw):
    analysis = await svc.analyze_file(
        entity_type=entity, file_bytes=csv, file_name=name, **kw,
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type=entity, file_bytes=csv, file_name=name,
        column_mapping=mapping, **kw,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    return analysis, job, counts


# ── 1. the currency ──────────────────────────────────────────────────────────


async def test_a_lead_currency_named_us_dollar_imports_as_usd(
    session, seeded_world, admin,
):
    w = seeded_world
    session.add(LeadSource(org_id=w.org_a.id, code="inbound_marketing", label="Inbound"))
    await session.flush()
    subject = f"Currency lead {uuid.uuid4().hex[:8]}"
    csv = (
        "subject,company_name,currency,source_channel" + NL
        + f"{subject},Wexley Grain,US Dollar,inbound_marketing" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    _, _, counts = await _analyze_and_commit(svc, "lead", csv, "cur.csv")
    await session.flush()

    assert counts["failed"] == 0
    got = (
        await session.execute(select(Lead.currency).where(Lead.subject == subject))
    ).scalar_one()
    assert got == "USD"


async def test_an_opportunity_currency_is_a_code_not_three_truncated_letters(
    session, seeded_world, admin,
):
    """The silent one. `[:3].upper()` gave "US " — three characters, no error,
    a deal filed in a currency that does not exist and sums into nothing."""
    w = seeded_world
    name = f"Currency deal {uuid.uuid4().hex[:8]}"
    csv = (
        "name,account_name,amount,currency" + NL
        + f"{name},{w.account_a1.name},250000,US Dollar" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    _, _, counts = await _analyze_and_commit(svc, "opportunity", csv, "cur-opp.csv")
    await session.flush()

    assert counts["failed"] == 0
    got = (
        await session.execute(
            select(Opportunity.tcv_currency).where(Opportunity.name == name)
        )
    ).scalar_one()
    assert got == "USD"
    assert got != "US "


async def test_a_blank_opportunity_currency_takes_the_REGION_default(
    session, seeded_world, admin,
):
    """Not a hardcoded "USD". `tcv_currency` is NOT NULL so something real must
    go in, and the region has already declared what money means where the deal
    lives — guessing USD for an INR region overstates the deal ~80x once FX
    converts it."""
    w = seeded_world
    region = (
        await session.execute(select(Region).where(Region.id == w.region_a1.id))
    ).scalar_one()
    region.default_currency = "INR"
    await session.flush()

    name = f"Blank currency {uuid.uuid4().hex[:8]}"
    csv = (
        "name,account_name,amount,currency,region" + NL
        + f"{name},{w.account_a1.name},250000,,{region.code}" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    _, _, counts = await _analyze_and_commit(svc, "opportunity", csv, "blank-cur.csv")
    await session.flush()

    assert counts["failed"] == 0
    got = (
        await session.execute(
            select(Opportunity.tcv_currency).where(Opportunity.name == name)
        )
    ).scalar_one()
    assert got == "INR"


async def test_an_unreadable_currency_is_REFUSED_IN_THE_PREVIEW(
    session, seeded_world, admin,
):
    """The half that was missing. A currency nobody can read must be reported
    before anything is written — the original failure was 486 rows of raw SQL
    after the user pressed import."""
    w = seeded_world
    session.add(LeadSource(org_id=w.org_a.id, code="inbound_marketing", label="Inbound"))
    await session.flush()
    csv = (
        "subject,company_name,currency,source_channel" + NL
        + f"Bad cur {uuid.uuid4().hex[:6]},Wexley Grain,Klingon Credit,inbound_marketing" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=csv, file_name="bad-cur.csv",
    )

    assert analysis["importable_rows"] == 0
    codes = {i["code"] for i in analysis["row_issues"]}
    assert "bad_currency" in codes
    # And the sentence names the value and both accepted forms, rather than
    # quoting a database error at somebody holding a spreadsheet.
    msg = analysis["row_errors"][0]["message"]
    assert "Klingon Credit" in msg
    assert "USD" in msg


# ── 2. the nameless contact ──────────────────────────────────────────────────


async def test_a_contact_with_no_first_name_imports_with_NULL(
    session, seeded_world, admin,
):
    """NULL, not "". The empty string is a value: it makes every nameless
    contact compare equal, which is the dedup hazard `contacts` already
    documents for its address fields."""
    email = f"nofirst-{uuid.uuid4().hex[:8]}@example.test"
    csv = (
        "first_name,last_name,email" + NL
        + f",Attibele,{email}" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    _, _, counts = await _analyze_and_commit(svc, "contact", csv, "nofirst.csv")
    await session.flush()

    assert counts["failed"] == 0
    row = (
        await session.execute(
            select(Contact.first_name, Contact.last_name)
            .where(Contact.email == email)
        )
    ).one()
    assert row.first_name is None
    assert row.last_name == "Attibele"


async def test_a_contact_with_no_name_at_all_imports_on_its_email(
    session, seeded_world, admin,
):
    """A badge scan or a phone-only relationship. The email is the handle."""
    email = f"noname-{uuid.uuid4().hex[:8]}@example.test"
    csv = ("first_name,last_name,email" + NL + f",,{email}" + NL).encode()

    svc = BulkImportService(session, admin)
    _, _, counts = await _analyze_and_commit(svc, "contact", csv, "noname.csv")
    await session.flush()

    assert counts["failed"] == 0
    row = (
        await session.execute(
            select(Contact.first_name, Contact.last_name)
            .where(Contact.email == email)
        )
    ).one()
    assert (row.first_name, row.last_name) == (None, None)


async def test_a_row_with_no_name_and_no_email_is_refused_in_the_preview(
    session, seeded_world, admin,
):
    """The floor. With both names nullable (0075) and email optional (0066) all
    three can be blank at once — and that row is not a person, it is an id with
    a company attached. Refused where it can be seen, not 3,000 times at
    commit."""
    csv = (
        "first_name,last_name,email,account_name" + NL
        + f",,,{seeded_world.account_a1.name}" + NL
    ).encode()

    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="contact", file_bytes=csv, file_name="empty-person.csv",
    )

    assert analysis["importable_rows"] == 0
    assert "no_contact_handle" in {i["code"] for i in analysis["row_issues"]}


async def test_a_contact_file_with_no_first_name_COLUMN_is_not_refused(
    session, seeded_world, admin,
):
    """`first_name`/`last_name` were `required=True` in the catalogue, which
    made it a FILE-level demand: an export identifying every one of its people
    by last name and email was refused for a column it did not carry."""
    email = f"nocol-{uuid.uuid4().hex[:8]}@example.test"
    csv = ("last_name,email" + NL + f"Pramanik,{email}" + NL).encode()

    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="contact", file_bytes=csv, file_name="nocol.csv",
    )

    assert analysis["missing_required"] == []
    assert analysis["importable_rows"] == 1
