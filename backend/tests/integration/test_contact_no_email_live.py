
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from src.core.exceptions import Validation
from src.models.contact import Contact
from src.services.base import ActorContext
from src.services.contact_service import ContactService
from src.services.dynamics_migration import DynamicsMigrationService

pytestmark = pytest.mark.asyncio


def _ops(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


CSV = (
    "first_name,last_name,email,phone,title,account,createdon\n"
    "Ravi,Kalaga,,555-0100,Director,,2022-01-28T19:25:34Z\n"
    "Aggie,Grom,,,,{acct},2022-02-01T22:37:14Z\n"
    "Bad,Row,not-an-email,,,,2022-02-01T22:37:14Z\n"
    ",,,,,,2021-05-09T13:27:38Z\n"
)


async def _import(session, w):
    svc = DynamicsMigrationService(session, _ops(w))
    return await svc.ingest_contacts_csv(csv_text=CSV.format(acct=w.account_a1.name))


async def test_a_person_with_no_address_is_imported(session, seeded_world):
    w = seeded_world
    report = await _import(session, w)
    assert report.contacts_created == 2, report.errors

    ravi = (
        await session.execute(
            select(Contact).where(Contact.org_id == w.org_a.id)
            .where(Contact.first_name == "Ravi").where(Contact.last_name == "Kalaga")
            .limit(1)
        )
    ).scalars().first()
    assert ravi.email is None
    assert ravi.phone == "555-0100"
    assert ravi.title == "Director"


async def test_a_junk_address_is_an_error_not_a_blank(session, seeded_world):
    w = seeded_world
    report = await _import(session, w)
    assert any("not-an-email" in e for e in report.errors), report.errors
    absent = (
        await session.execute(
            select(func.count()).select_from(Contact)
            .where(Contact.first_name == "Bad").where(Contact.last_name == "Row")
        )
    ).scalar_one()
    assert absent == 0


async def test_a_row_with_no_address_and_no_name_imports_nothing(session, seeded_world):
    w = seeded_world
    report = await _import(session, w)
    assert any("nothing to import" in e for e in report.errors), report.errors


async def test_re_importing_does_not_duplicate_address_less_people(session, seeded_world):
    w = seeded_world
    first = await _import(session, w)
    await session.flush()
    assert first.contacts_created == 2

    again = await _import(session, w)
    assert again.contacts_created == 0
    assert again.contacts_dedup_skipped == 2

    assert again.contacts_created == 0


async def test_address_less_contacts_are_visible_in_the_list(session, seeded_world):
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
    assert total == in_db
    ravi = [i for i in items if i["first_name"] == "Ravi"]
    assert ravi and ravi[0]["email"] is None


async def test_nothing_can_be_sent_to_a_contact_with_no_address(session, seeded_world):
    w = seeded_world
    await _import(session, w)
    await session.flush()
    ravi = (
        await session.execute(
            select(Contact).where(Contact.first_name == "Ravi")
            .where(Contact.last_name == "Kalaga")
            .where(Contact.email.is_(None)).limit(1)
        )
    ).scalars().first()

    class _Opp:
        account_id = ravi.account_id
        id = None

    svc = ContactService(session, _ops(w))
    with pytest.raises(Validation) as err:
        await svc.assert_recipient_connected(ravi, _Opp())
    msg = str(err.value)
    assert "Ravi Kalaga" in msg and "no email" in msg.lower()


async def test_the_single_send_exit_also_refuses(session, seeded_world):
    from src.services.email_service import EmailService

    w = seeded_world
    svc = EmailService(session, _ops(w))
    for addr in (None, "", "   "):
        with pytest.raises(Validation) as err:
            await svc.send(
                to_address=addr, subject="s", text_body="b", purpose="test",
            )
        assert "no recipient" in str(err.value).lower()
