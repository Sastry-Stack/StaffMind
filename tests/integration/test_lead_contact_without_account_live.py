"""A lead may name a known person without naming a company.

Org, 2026-09-09: "in leads, if a lead has a primary contact also, allow it with
a blank account."

The refusal that stood here read the whole-scenario rule too strictly. That
rule (CLAUDE.md 11) says a lead is EITHER against an existing account OR a
net-new company — and it does not follow that a lead of the second kind cannot
be attached to somebody we already know. The Dynamics export makes the case
concrete: a lead with a Parent Contact and no Parent Account, or one whose
account has not been migrated yet. Refusing it threw away the single field that
says who to call.

WHAT IS STILL CHECKED, because relaxing a guard is only safe if the part that
mattered survives:

  * WITH an account — the contact must be ON that account. Unchanged. A
    contact from another company corrupts the buying committee and the
    send-recipient logic;
  * WITHOUT one — the contact must be IN THIS ORG. Iron Rule 4 holds, and it
    is 404-shaped so a probe cannot confirm a foreign row exists. What is no
    longer asserted is which company the person works for — because the lead
    does not claim one.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, Validation
from src.models.lead import Lead
from src.models.lead_source import LeadSource
from src.services.base import ActorContext
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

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


@pytest.fixture
async def contact_a1(session, seeded_world, admin):
    """A contact on account A1 — the org's own, so in-org either way."""
    return await ContactService(session, admin).create(
        account_id=seeded_world.account_a1.id,
        first_name="Known", last_name=f"Person{uuid.uuid4().hex[:6]}",
        email=f"known-{uuid.uuid4().hex[:8]}@example.test",
    )


async def test_a_lead_with_no_account_may_still_have_a_contact(
    session, seeded_world, admin, channel, contact_a1,
):
    """The org's request, in one test."""
    subject = f"Contact no account {uuid.uuid4().hex[:8]}"
    lead = await LeadService(session, admin).create(
        subject=subject,
        source_channel=channel,
        region_id=None,
        account_id=None,
        company_name=f"Brand New Co {uuid.uuid4().hex[:6]}",
        primary_contact_id=contact_a1.id,
    )
    await session.flush()

    assert lead.account_id is None
    assert lead.primary_contact_id == contact_a1.id


async def test_the_contact_must_still_be_IN_THIS_ORG(
    session, seeded_world, admin, channel,
):
    """The half of the guard that survives. With no account there is nothing to
    check the company against, so what is left is tenancy — and it is
    404-shaped, so a probe cannot use this route to confirm that a contact in
    another org exists.

    The foreign contact is inserted directly: the fixture roster has no org-B
    user to create one through a service, and this test is about the GUARD, not
    about how the row came to exist.
    """
    from src.models.contact import Contact

    other = Contact(
        org_id=seeded_world.org_b.id,
        account_id=seeded_world.account_b1.id,
        first_name="Foreign",
        last_name=f"Person{uuid.uuid4().hex[:6]}",
        email=f"foreign-{uuid.uuid4().hex[:8]}@example.test",
        owner_user_id=None,
    )
    session.add(other)
    await session.flush()

    with pytest.raises(NotFound):
        await LeadService(session, admin).create(
            subject=f"Cross org {uuid.uuid4().hex[:8]}",
            source_channel=channel,
            region_id=None,
            account_id=None,
            company_name="Somewhere Ltd",
            primary_contact_id=other.id,
        )


async def test_WITH_an_account_the_contact_must_still_be_ON_it(
    session, seeded_world, admin, channel, contact_a1,
):
    """Unchanged, and the reason the relaxation is narrow: when the lead DOES
    claim a company, a contact from a different one is a real defect — it
    misstates the buying committee and can send an email to the wrong
    organisation."""
    with pytest.raises(Validation):
        await LeadService(session, admin).create(
            subject=f"Wrong account {uuid.uuid4().hex[:8]}",
            source_channel=channel,
            region_id=seeded_world.region_a2.id,
            # A2 is a DIFFERENT account from the one the contact is on.
            account_id=seeded_world.account_a2.id,
            primary_contact_id=contact_a1.id,
        )


async def test_the_importer_resolves_a_contact_for_a_company_less_lead(
    session, seeded_world, admin, channel, contact_a1,
):
    """The end-to-end case, through the file. "Parent Contact for lead" is a
    display NAME, so with no account it is matched ORG-WIDE — and still only
    when EXACTLY ONE contact has that name, which is what keeps a wider search
    from becoming a guess."""
    from src.services.bulk_import_service import BulkImportService

    full = f"{contact_a1.first_name} {contact_a1.last_name}"
    subject = f"Imported no account {uuid.uuid4().hex[:8]}"
    raw = (
        "subject,company_name,parent_contact_name,source_channel" + NL
        + f"{subject},Fresh Company {uuid.uuid4().hex[:6]},{full},{channel}" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="c.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    await svc.upload_csv(
        entity_type="lead", file_bytes=raw, file_name="c.csv",
        column_mapping=mapping,
    )
    await session.flush()

    row = (
        await session.execute(
            select(Lead.account_id, Lead.primary_contact_id)
            .where(Lead.subject == subject)
        )
    ).one()
    assert row.account_id is None
    assert row.primary_contact_id == contact_a1.id


async def test_an_ambiguous_name_is_still_left_unset(
    session, seeded_world, admin, channel,
):
    """Two people sharing a name is exactly what an org-wide search makes more
    likely, so the exactly-one rule is what makes the wider match safe. Two
    matches means nobody is attached — and it is audited, because "the name was
    there and we did not use it" is the quiet omission that gets found months
    later as "the import lost our contacts"."""
    from src.services.bulk_import_service import BulkImportService

    shared = f"Twin{uuid.uuid4().hex[:6]}"
    svc_c = ContactService(session, admin)
    for acct in (seeded_world.account_a1.id, seeded_world.account_a2.id):
        await svc_c.create(
            account_id=acct, first_name="Sam", last_name=shared,
            email=f"sam-{uuid.uuid4().hex[:8]}@example.test",
        )
    await session.flush()

    subject = f"Ambiguous {uuid.uuid4().hex[:8]}"
    raw = (
        "subject,company_name,parent_contact_name,source_channel" + NL
        + f"{subject},Fresh Co {uuid.uuid4().hex[:6]},Sam {shared},{channel}" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="amb.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    await svc.upload_csv(
        entity_type="lead", file_bytes=raw, file_name="amb.csv",
        column_mapping=mapping,
    )
    await session.flush()

    got = (
        await session.execute(
            select(Lead.primary_contact_id).where(Lead.subject == subject)
        )
    ).scalar_one()
    assert got is None
