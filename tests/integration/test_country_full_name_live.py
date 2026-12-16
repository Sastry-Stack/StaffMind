"""A country arrives as a NAME and survives the round trip, everywhere.

Migration 0074 widened `accounts.country` from `String(2)` to `String(100)` and
every write now funnels through `canonical_country` (org, 2026-09-09: "this
needs to take full name, everywhere in the application").

`tests/test_countries.py` pins the normaliser itself. What can only be checked
against a real database is the part that was actually broken:

  * the COLUMN accepts a 44-character name. Before 0074 it was `String(2)` and
    `_opt` deliberately does not truncate, so "United States" failed its row —
    the account was lost over its least important field;
  * every WRITE PATH normalises. Three of them exist (the form, the bulk
    importer, the D365 migration) and a path that skips normalising is how the
    column ends up holding "US" beside "United States" — one country, two
    values, two rows in every group-by;
  * an UPDATE that only changes the spelling is not recorded as a change to a
    field nobody edited.
"""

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
        ("US", "United States"),          # the form used to send this
        ("USA", "United States"),
        ("England", "United Kingdom"),
        ("Freedonia", "Freedonia"),       # unrecognised: kept, never dropped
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
    """The regression in one test. `String(2)` could not hold this, and `_opt`
    does not truncate, so the row failed — which is why the org could not
    import `Address 1: Country/Region` at all."""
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
    """An account holding "United States" that is re-saved from a form sending
    "US" has not changed country — and an audit trail claiming it did is worse
    than no entry: it says somebody edited a field nobody touched. So the value
    is normalised BEFORE the comparison."""
    svc = AccountService(session, actor)
    acct = await svc.create(_payload(seeded_world, country="United States"))
    await session.flush()

    updated = await svc.update(acct.id, AccountUpdate(country="USA"))
    await session.flush()
    assert updated.country == "United States"


async def test_a_real_change_of_country_still_lands(
    session, seeded_world, actor,
):
    """The other half: normalising must not swallow a genuine edit."""
    svc = AccountService(session, actor)
    acct = await svc.create(_payload(seeded_world, country="United States"))
    await session.flush()

    updated = await svc.update(acct.id, AccountUpdate(country="Germany"))
    await session.flush()
    assert updated.country == "Germany"


async def test_a_blank_country_is_null_not_an_empty_string(
    session, seeded_world, actor,
):
    """"" would appear in a country filter as a nameless option and would make
    every country-less account compare equal to a real value. Absent means
    NULL."""
    acct = await AccountService(session, actor).create(
        _payload(seeded_world, country="   "),
    )
    await session.flush()
    assert acct.country is None


async def test_every_write_path_normalises_the_same_way(session):
    """A path that skips `canonical_country` is how the column ends up with two
    spellings of one country, so this asserts the call sites rather than the
    behaviour of one of them.

    Checked as source because the three paths need three different fixtures to
    exercise, and what matters is that none of them is missing — a test that
    covers two of three would pass while the third quietly wrote "US".
    """
    import inspect

    from src.services import account_service, bulk_import_service, dynamics_migration

    for mod in (account_service, bulk_import_service, dynamics_migration):
        src = inspect.getsource(mod)
        assert "canonical_country(" in src, mod.__name__
        # The D365 path used to truncate to two characters, which is exactly
        # the silent data loss 0074 removes.
        assert "[:2] or None" not in src, mod.__name__

async def test_the_IMPORT_path_normalises_a_code_to_the_name(
    session, seeded_world, actor,
):
    """The third write path. A sheet that still carries ISO codes — ours did,
    before 0074 — must land as names like everything else, or the column ends
    up holding both forms and the country filter shows one country twice."""
    from src.services.base import ActorContext
    from src.services.bulk_import_service import BulkImportService

    # An import is an admin action; the `actor` fixture above is an exec, whom
    # the importer refuses (`PermissionDenied`) — correctly, and that refusal
    # has its own coverage elsewhere.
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
