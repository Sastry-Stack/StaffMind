
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Validation
from src.models.account import Account
from src.models.contact import Contact
from src.models.region import Region
from src.routers.accounts import create_account, list_accounts
from src.schemas.account import AccountCreate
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


async def _import_accounts(svc, csv: str, name="acc.csv"):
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


async def test_an_account_with_no_region_column_imports_blank(
    session, seeded_world, admin,
):
    name = f"No Region Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import_accounts(
        BulkImportService(session, admin),
        "Account Name" + NL + name + NL,
    )
    await session.flush()

    assert counts["committed"] == 1
    got = (
        await session.execute(
            select(Account.region_id).where(Account.name == name)
        )
    ).scalar_one()
    assert got is None
    assert got != admin.region_id


async def test_a_country_that_names_no_region_leaves_it_blank(
    session, seeded_world, admin,
):
    name = f"Brazil Co {uuid.uuid4().hex[:8]}"
    _, counts = await _import_accounts(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Brazil" + NL,
    )
    await session.flush()

    row = (
        await session.execute(
            select(Account.country, Account.region_id).where(Account.name == name)
        )
    ).one()
    assert row.country == "Brazil"
    assert row.region_id is None


async def test_a_country_that_DOES_name_a_region_still_resolves(
    session, seeded_world, admin,
):
    region = Region(
        org_id=seeded_world.org_a.id,
        code="ZBR", name="Testbrazil", default_currency="BRL", is_active=True,
    )
    session.add(region)
    await session.flush()

    name = f"Matched Co {uuid.uuid4().hex[:8]}"
    await _import_accounts(
        BulkImportService(session, admin),
        "Account Name,Address 1: Country/Region" + NL + f"{name},Testbrazil" + NL,
    )
    await session.flush()

    got = (
        await session.execute(
            select(Account.region_id).where(Account.name == name)
        )
    ).scalar_one()
    assert got == region.id


async def test_the_preview_says_how_many_will_be_blank(
    session, seeded_world, admin,
):
    tag = uuid.uuid4().hex[:6]
    analysis = (
        await BulkImportService(session, admin).analyze_file(
            entity_type="account",
            file_bytes=(
                "Account Name,Address 1: Country/Region" + NL
                + f"A {tag},Brazil" + NL
                + f"B {tag}," + NL
            ).encode(),
            file_name="plan.csv",
        )
    )
    plan = analysis["region_plan"]

    assert plan["left_blank"] == 2
    assert plan["from_country"] == 0
    assert "from_actor" not in plan


async def test_the_create_ROUTE_refuses_an_account_with_no_region(
    session, seeded_world, admin,
):
    with pytest.raises(Validation) as exc:
        await create_account(
            admin, session,
            AccountCreate(name=f"Human Co {uuid.uuid4().hex[:8]}"),
        )

    assert "region" in str(exc.value).lower()


async def test_the_create_route_still_works_with_a_region(
    session, seeded_world, admin,
):
    name = f"Human OK {uuid.uuid4().hex[:8]}"
    got = await create_account(
        admin, session,
        AccountCreate(name=name, region_id=seeded_world.region_a1.id),
    )
    assert got.region_id == seeded_world.region_a1.id


async def test_a_blank_region_account_still_READS_BACK(
    session, seeded_world, admin,
):
    name = f"Reads Back {uuid.uuid4().hex[:8]}"
    await _import_accounts(
        BulkImportService(session, admin),
        "Account Name" + NL + name + NL,
    )
    await session.flush()

    page = await list_accounts(admin, session, page=1, page_size=200)

    got = {a.name: a for a in page.items}
    assert name in got, "the region-less account is missing from the list"
    assert got[name].region_id is None
    assert got[name].region_name is None


async def test_a_region_scoped_actor_cannot_see_a_region_less_account(
    session, seeded_world, admin, actor_for,
):
    name = f"Invisible Co {uuid.uuid4().hex[:8]}"
    await _import_accounts(
        BulkImportService(session, admin),
        "Account Name" + NL + name + NL,
    )
    await session.flush()

    scoped = actor_for(seeded_world.user_pre_sales_a1)
    page = await list_accounts(scoped, session, page=1, page_size=200)

    assert name not in {a.name for a in page.items}


async def test_a_contact_on_a_region_less_account_is_also_scoped_out(
    session, seeded_world, admin, actor_for,
):
    from src.routers.contacts import list_contacts
    from src.services.contact_service import ContactService

    name = f"Invisible Parent {uuid.uuid4().hex[:8]}"
    await _import_accounts(
        BulkImportService(session, admin),
        "Account Name" + NL + name + NL,
    )
    await session.flush()
    acct_id = (
        await session.execute(select(Account.id).where(Account.name == name))
    ).scalar_one()
    surname = f"Hidden{uuid.uuid4().hex[:6]}"
    await ContactService(session, admin).create(
        account_id=acct_id, first_name="Scoped", last_name=surname,
        email=f"{surname.lower()}@example.test",
    )
    await session.flush()

    scoped = actor_for(seeded_world.user_pre_sales_a1)
    page = await list_contacts(scoped, session, page=1, page_size=200)

    assert surname not in {c.last_name for c in page.items}
    assert (
        await session.execute(
            select(Contact.id).where(Contact.last_name == surname)
        )
    ).scalar_one_or_none() is not None
