
from __future__ import annotations

import uuid

import pytest

from src.schemas.account import AccountCreate, AccountUpdate
from src.services.account_service import AccountService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def actor(seeded_world, actor_for):
    return actor_for(seeded_world.user_exec_a)


def _payload(w, **over) -> AccountCreate:
    return AccountCreate(
        name=f"Country Co {uuid.uuid4().hex[:8]}",
        region_id=w.region_a1.id,
        **over,
    )


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("United States", "United States"),
        ("US", "United States"),
        ("USA", "United States"),
        ("England", "United Kingdom"),
        ("Freedonia", "Freedonia"),
    ],
)
async def test_the_form_path_stores_one_canonical_name(
    session, seeded_world, actor, given: str, stored: str,
):
    svc = AccountService(session, actor)
    acct = await svc.create(_payload(seeded_world, country=given))
    await session.flush()
    assert acct.country == stored


async def test_the_column_holds_the_longest_real_country_name(
    session, seeded_world, actor,
):
    longest = "South Georgia and the South Sandwich Islands"
    acct = await AccountService(session, actor).create(
        _payload(seeded_world, country=longest),
    )
    await session.flush()
    assert acct.country == longest
    assert len(acct.country) > 2


async def test_respelling_a_country_is_not_recorded_as_a_change(
    session, seeded_world, actor,
):
    svc = AccountService(session, actor)
    acct = await svc.create(_payload(seeded_world, country="United States"))
    await session.flush()

    updated = await svc.update(acct.id, AccountUpdate(country="USA"))
    await session.flush()
    assert updated.country == "United States"


async def test_a_real_change_of_country_still_lands(
    session, seeded_world, actor,
):
    svc = AccountService(session, actor)
    acct = await svc.create(_payload(seeded_world, country="United States"))
    await session.flush()

    updated = await svc.update(acct.id, AccountUpdate(country="Germany"))
    await session.flush()
    assert updated.country == "Germany"


async def test_a_blank_country_is_null_not_an_empty_string(
    session, seeded_world, actor,
):
    acct = await AccountService(session, actor).create(
        _payload(seeded_world, country="   "),
    )
    await session.flush()
    assert acct.country is None


async def test_every_write_path_normalises_the_same_way(session):
    import inspect

    from src.services import account_service, bulk_import_service, dynamics_migration

    for mod in (account_service, bulk_import_service, dynamics_migration):
        src = inspect.getsource(mod)
        assert "canonical_country(" in src, mod.__name__
        assert "[:2] or None" not in src, mod.__name__

async def test_the_IMPORT_path_normalises_a_code_to_the_name(
    session, seeded_world, actor,
):
    from src.services.base import ActorContext
    from src.services.bulk_import_service import BulkImportService

    u = seeded_world.user_exec_a
    importer = ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )
    name = f"Coded Co {uuid.uuid4().hex[:8]}"
    raw = (
        "Account Name,Address 1: Country/Region" + NL + f"{name},US" + NL
    ).encode()
    svc = BulkImportService(session, importer)
    analysis = await svc.analyze_file(
        entity_type="account", file_bytes=raw, file_name="coded.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="account", file_bytes=raw, file_name="coded.csv",
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    from sqlalchemy import select

    from src.models.account import Account

    got = (
        await session.execute(select(Account.country).where(Account.name == name))
    ).scalar_one()
    assert got == "United States"
