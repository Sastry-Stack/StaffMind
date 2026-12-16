"""A contact with no account: imported, visible, and correctly fenced (0065).

The org's decision (2026-08-20) was to import the 1,648 Dynamics contacts that
carry an email but no company, with a blank account. The DANGER in granting that
was not the nullable column — it was the INNER JOIN in `ContactService.list`,
which would have imported 1,648 people and then hidden every one of them behind
the region-scope join. Records that exist but cannot be seen are worse than
records that were refused, because nothing tells you they are missing.

So these tests pin visibility first, then the fences that must still hold.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.core.exceptions import NotFound, Validation
from src.models.contact import Contact
from src.services.contact_service import ContactService
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.asyncio


def _ops(w):
    from src.services.base import ActorContext
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


CSV = (
    "first_name,last_name,email,phone,title,account,createdon\n"
    # 1. no company at all -> imported UNPARENTED
    "Aaron,Chen,aaron.chen@nowhere.example,,,,2022-05-11T10:09:55Z\n"
    # 2. no company AND no name -> name derived from the local-part
    ",,mark.solterbeck@tcatelizabethton.example,,,,2021-01-02T00:00:00Z\n"
    # 3. a NAMED company we do not hold -> still an ERROR, never unparented
    "Zoe,Ghost,zoe@ghost.example,,,Nonexistent Holdings,2021-01-02T00:00:00Z\n"
)


async def _import(session, w):
    svc = DynamicsMigrationService(session, _ops(w))
    return await svc.ingest_contacts_csv(csv_text=CSV)


async def test_a_contact_with_no_company_is_imported_not_refused(session, seeded_world):
    w = seeded_world
    report = await _import(session, w)

    assert report.contacts_created == 2, report.errors
    got = (
        await session.execute(
            select(Contact).where(Contact.org_id == w.org_a.id)
            .where(Contact.email == "aaron.chen@nowhere.example")
        )
    ).scalars().one()
    assert got.account_id is None


async def test_a_nameless_row_takes_its_name_from_the_email(session, seeded_world):
    """The org's example, end to end."""
    w = seeded_world
    await _import(session, w)
    got = (
        await session.execute(
            select(Contact).where(Contact.org_id == w.org_a.id)
            .where(Contact.email == "mark.solterbeck@tcatelizabethton.example")
        )
    ).scalars().one()
    assert (got.first_name, got.last_name) == ("Mark", "Solterbeck")


async def test_a_named_company_we_do_not_hold_is_still_an_error(session, seeded_world):
    """The source TOLD us the company. Quietly unparenting the contact would
    discard a fact we were given — that is a different thing from a row that
    never had a company, and it stays an error."""
    w = seeded_world
    report = await _import(session, w)
    assert any("Nonexistent Holdings" in e for e in report.errors), report.errors
    missing = (
        await session.execute(
            select(func.count()).select_from(Contact)
            .where(Contact.email == "zoe@ghost.example")
        )
    ).scalar_one()
    assert missing == 0


async def test_unparented_contacts_are_VISIBLE_in_the_list(session, seeded_world):
    """The regression that mattered. An INNER join to accounts drops every
    unparented row, so the import looks successful and the contacts are gone."""
    w = seeded_world
    await _import(session, w)
    await session.flush()

    svc = ContactService(session, _ops(w))
    items, total = await svc.list(limit=200)

    in_db = (
        await session.execute(
            select(func.count()).select_from(Contact)
            .where(Contact.org_id == w.org_a.id).where(Contact.is_deleted.is_(False))
        )
    ).scalar_one()
    assert total == in_db, "list() total hides rows that exist in the table"

    emails = {i["email"] for i in items}
    assert "aaron.chen@nowhere.example" in emails
    unparented = [i for i in items if i["email"] == "aaron.chen@nowhere.example"][0]
    assert unparented["account_id"] is None
    assert unparented["account_name"] is None  # rendered as "no account", not crashed


async def test_a_single_unparented_contact_can_still_be_read(session, seeded_world):
    w = seeded_world
    await _import(session, w)
    await session.flush()
    c = (
        await session.execute(
            select(Contact).where(Contact.email == "aaron.chen@nowhere.example")
        )
    ).scalars().one()
    svc = ContactService(session, _ops(w))
    assert (await svc.get(c.id)).id == c.id


async def test_region_scoped_actors_cannot_see_an_unparented_contact(session, seeded_world):
    """Deliberate fail-closed: a contact inherits its region from its account,
    so one with no account has no region to check. Showing it to a region-scoped
    actor would put a record in front of someone the scope rules exclude."""
    from src.services.base import ActorContext

    w = seeded_world
    await _import(session, w)
    await session.flush()

    scoped = ActorContext(
        org_id=w.org_a.id, user_id=w.user_pre_sales_a1.id, role="pre_sales",
        region_id=w.region_a1.id, is_restricted_partner=False,
    )
    svc = ContactService(session, scoped)
    items, _ = await svc.list(limit=200)
    assert "aaron.chen@nowhere.example" not in {i["email"] for i in items}

    c = (
        await session.execute(
            select(Contact).where(Contact.email == "aaron.chen@nowhere.example")
        )
    ).scalars().one()
    with pytest.raises(NotFound):
        await svc.get(c.id)


async def test_linking_an_unparented_contact_to_a_deal_says_why_it_cannot(
    session, seeded_world
):
    """The FK guard used to collapse "no such contact" and "contact with no
    account" into one NotFound, which would report a real person as missing."""
    w = seeded_world
    await _import(session, w)
    await session.flush()
    c = (
        await session.execute(
            select(Contact).where(Contact.email == "aaron.chen@nowhere.example")
        )
    ).scalars().one()

    svc = ContactService(session, _ops(w))
    with pytest.raises(Validation) as err:
        await svc.assert_contact_on_account(c.id, w.account_a1.id)
    assert "no account" in str(err.value).lower()

    # A contact that genuinely does not exist still reads as not found.
    with pytest.raises(NotFound):
        await svc.assert_contact_on_account(uuid.uuid4(), w.account_a1.id)
