"""A lead can be about a PERSON, with no company at all.

2026-09-09, from the org's real file: 52 of 803 leads refused with

    A lead needs either account_name (an existing account) or company_name
    (a net-new company). This row has neither.

Rule 11 (whole-scenario completeness) wrote down two lead shapes — against an
account we hold, or a net-new company — so that an import cannot create a
half-record. A real Dynamics export has a third: an individual enquiry, where
neither company column is filled but a PERSON is named.

Refusing those was the letter of the rule defeating its purpose. The purpose is
that something must say who the lead is about, and a subject plus a named human
satisfies it — you can call them. It also matches the org's ruling on the
neighbouring case a day earlier ("in leads, if a lead has a primary contact
also, allow it with a blank account").

WHAT IS STILL REFUSED, so the rule keeps meaning something: a row with no
company, no contact and no name. That one really is a subject and nothing else.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Validation
from src.models.lead import Lead
from src.models.lead_source import LeadSource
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
async def channel(session, seeded_world):
    session.add(LeadSource(
        org_id=seeded_world.org_a.id, code="inbound_marketing", label="Inbound",
    ))
    await session.flush()
    return "inbound_marketing"


async def _import(session, admin, csv: str):
    raw = csv.encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="p.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="lead", file_bytes=raw, file_name="p.csv",
        column_mapping=mapping,
    )
    await session.flush()
    return analysis, job


@pytest.mark.parametrize(
    ("label", "columns", "values"),
    [
        ("first and last name", "contact_first_name,contact_last_name", "Chris,Glenn"),
        ("last name only", "contact_last_name", "Glenn"),
        ("email only", "contact_email", "chris.glenn@example.test"),
        ("an existing contact by name", "parent_contact_name", "Known Person"),
    ],
)
async def test_a_person_is_enough_to_identify_a_lead(
    session, seeded_world, admin, channel, label, columns, values,
):
    """Four shapes the org's export actually produces. Each names a human and
    no company, and each used to be refused."""
    subject = f"Person only {uuid.uuid4().hex[:8]}"
    csv = (
        f"subject,source_channel,{columns}" + NL
        + f"{subject},{channel},{values}" + NL
    )
    analysis, _ = await _import(session, admin, csv)

    assert analysis["importable_rows"] == 1, (label, analysis["row_errors"])
    row = (
        await session.execute(
            select(Lead.account_id, Lead.company_name)
            .where(Lead.subject == subject)
        )
    ).one()
    # No company on either side — that is the whole point of this shape.
    assert row.account_id is None
    assert row.company_name is None


async def test_a_row_with_no_party_at_all_is_still_refused(
    session, seeded_world, admin, channel,
):
    """The floor. Without this the rule would mean nothing: any subject would
    create a lead nobody can act on."""
    subject = f"Nothing {uuid.uuid4().hex[:8]}"
    csv = (
        "subject,source_channel,description" + NL
        + f"{subject},{channel},Some notes but nobody named" + NL
    )
    analysis, _ = await _import(session, admin, csv)

    assert analysis["importable_rows"] == 0
    codes = {i["code"] for i in analysis["row_issues"]}
    assert "no_account_or_company" in codes
    # The message names all THREE ways to identify a lead, not just the two
    # company columns — the old one sent the reader looking for a company that
    # the row legitimately does not have.
    msg = analysis["row_errors"][0]["message"].lower()
    assert "account" in msg and "company" in msg and "person" in msg


async def test_the_refusal_is_reported_before_anything_is_created(
    session, seeded_world, admin, channel,
):
    """It has always been a preview refusal and must stay one: the org read
    52 of these off the Preview step, which is where a sheet can still be
    fixed."""
    csv = (
        "subject,source_channel" + NL
        + f"Bare {uuid.uuid4().hex[:6]},{channel}" + NL
    )
    analysis, job = await _import(session, admin, csv)

    assert analysis["importable_rows"] == 0
    assert job.rows_committed == 0


async def test_the_two_company_shapes_are_untouched(
    session, seeded_world, admin, channel,
):
    """A widened rule is only safe if what it widened still holds. Both
    original branches, and the contradiction between them, behave as before."""
    from src.services.bulk_import_service import BulkImportService

    svc = BulkImportService(session, admin)

    # existing account
    assert svc._lead_branch({"account_name": seeded_world.account_a1.name}) == (
        "existing_account"
    )
    # net-new company
    assert svc._lead_branch({"company_name": "Fresh Co"}) == "new_company"
    # the SAME company stated twice is one fact, and the lookup wins
    assert svc._lead_branch({
        "account_name": "Acme Ltd", "company_name": "Acme Ltd",
    }) == "existing_account"
    # two DIFFERENT companies is still a contradiction
    with pytest.raises(Validation):
        svc._lead_branch({"account_name": "Acme Ltd", "company_name": "Beta Ltd"})


async def test_a_person_only_lead_takes_a_contact_and_no_region(
    session, seeded_world, admin, channel,
):
    """The three changes of the last two days meet on this row: no company
    (this file), no region (0076), and a contact allowed without an account
    (the day before). Asserted together because that combination is what the
    org's export actually contains."""
    from src.services.contact_service import ContactService

    known = await ContactService(session, admin).create(
        account_id=seeded_world.account_a1.id,
        first_name="Sole", last_name=f"Trader{uuid.uuid4().hex[:6]}",
        email=f"sole-{uuid.uuid4().hex[:8]}@example.test",
    )
    await session.flush()

    subject = f"All three {uuid.uuid4().hex[:8]}"
    csv = (
        "subject,source_channel,parent_contact_name" + NL
        + f"{subject},{channel},{known.first_name} {known.last_name}" + NL
    )
    await _import(session, admin, csv)

    row = (
        await session.execute(
            select(Lead.account_id, Lead.region_id, Lead.primary_contact_id)
            .where(Lead.subject == subject)
        )
    ).one()
    assert row.account_id is None
    assert row.region_id is None
    assert row.primary_contact_id == known.id
