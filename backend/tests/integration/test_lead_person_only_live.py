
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
    assert row.account_id is None
    assert row.company_name is None


async def test_a_row_with_no_party_at_all_is_still_refused(
    session, seeded_world, admin, channel,
):
    subject = f"Nothing {uuid.uuid4().hex[:8]}"
    csv = (
        "subject,source_channel,description" + NL
        + f"{subject},{channel},Some notes but nobody named" + NL
    )
    analysis, _ = await _import(session, admin, csv)

    assert analysis["importable_rows"] == 0
    codes = {i["code"] for i in analysis["row_issues"]}
    assert "no_account_or_company" in codes
    msg = analysis["row_errors"][0]["message"].lower()
    assert "account" in msg and "company" in msg and "person" in msg


async def test_the_refusal_is_reported_before_anything_is_created(
    session, seeded_world, admin, channel,
):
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
    from src.services.bulk_import_service import BulkImportService

    svc = BulkImportService(session, admin)

    assert svc._lead_branch({"account_name": seeded_world.account_a1.name}) == (
        "existing_account"
    )
    assert svc._lead_branch({"company_name": "Fresh Co"}) == "new_company"
    assert svc._lead_branch({
        "account_name": "Acme Ltd", "company_name": "Acme Ltd",
    }) == "existing_account"
    with pytest.raises(Validation):
        svc._lead_branch({"account_name": "Acme Ltd", "company_name": "Beta Ltd"})


async def test_a_person_only_lead_takes_a_contact_and_no_region(
    session, seeded_world, admin, channel,
):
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
