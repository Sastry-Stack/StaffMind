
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
    "Aaron,Chen,aaron.chen@nowhere.example,,,,2022-05-11T10:09:55Z\n"
    ",,mark.solterbeck@tcatelizabethton.example,,,,2021-01-02T00:00:00Z\n"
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
    assert unparented["account_name"] is None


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

    with pytest.raises(NotFound):
        await svc.assert_contact_on_account(uuid.uuid4(), w.account_a1.id)
