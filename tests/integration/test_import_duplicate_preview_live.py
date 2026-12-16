"""Re-uploading a file you have already imported must SAY so, before you import.

Reported 2026-08-21: the 1,000-account file the org had already imported
previewed as "1019 of 1019 accounts ready to import" and warned about nothing.
Nothing would in fact have been duplicated — the rows are caught at upload and
held for review — but the screen made a promise the import then contradicts,
and a duplicate is something you fix in the SHEET. Afterwards it is too late for
the fix to matter.

The rule these pin: the preview predicts each entity's EXACT dedup test, so
what it says is what the import does. Where the real test is WIDER than the
exact one (accounts also match on pg_trgm SIMILARITY ≥ 0.92), the preview says
so out loud rather than guessing at it or leaving it to be discovered.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.models.account import Account
from src.models.contact import Contact
from src.models.opportunity import Opportunity, OppStage
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


def _csv(*lines: str) -> str:
    return "\n".join(lines) + "\n"


async def _analyze(session, actor, entity_type, csv_text, mapping=None):
    return await BulkImportService(session, actor).analyze_file(
        entity_type=entity_type,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"{entity_type}.csv",
        column_mapping=mapping,
    )


async def _account(session, w, name):
    from src.services.account_service import normalize_name

    a = Account(
        org_id=w.org_a.id, name=name, normalized_name=normalize_name(name),
        region_id=w.region_a1.id,
    )
    session.add(a)
    await session.flush()
    return a


# ── Accounts — the reported case ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_re_uploading_the_same_accounts_previews_as_nothing_new(
    session, seeded_world
):
    w = seeded_world
    for name in ("AtOS", "CAREFIRST", "RNDC"):
        await _account(session, w, name)

    res = await _analyze(session, _admin(w), "account", _csv(
        "Company Name", "AtOS", "CAREFIRST", "RNDC", "Brand New Co",
    ))

    assert res["total_rows"] == 4
    # The number the button reads. Before this fix it said 4.
    assert res["importable_rows"] == 1, res["importable_rows"]
    assert len(res["duplicate_rows"]) == 3

    reported = {d["value"] for d in res["duplicate_rows"]}
    assert reported == {"AtOS", "CAREFIRST", "RNDC"}
    assert "already exists" in res["duplicate_rows"][0]["reason"]
    assert res["duplicate_rows"][0]["row"] == 1


@pytest.mark.asyncio
async def test_the_preview_matches_what_the_import_actually_does(
    session, seeded_world
):
    """The point of the whole exercise: predicted duplicates must equal held
    ones. A preview that over- or under-claims is worse than none."""
    w = seeded_world
    actor = _admin(w)
    await _account(session, w, "AtOS")

    text = _csv("Company Name", "AtOS", "Brand New Co")
    mapping = {"Company Name": "name"}
    res = await _analyze(session, actor, "account", text, mapping)

    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="account", file_bytes=text.encode("utf-8"),
        file_name="a.csv", column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    counts = await svc.commit_job(job.id)

    assert res["importable_rows"] == counts["committed"] == 1
    assert len(res["duplicate_rows"]) == 1


@pytest.mark.asyncio
async def test_a_name_repeated_inside_one_file_is_named_as_that(
    session, seeded_world
):
    """Two rows for one new company is a different fact from a row we already
    hold — the fix differs, so the sentence does."""
    w = seeded_world
    res = await _analyze(session, _admin(w), "account", _csv(
        "Company Name", "Ridgeline Manufacturing", "Ridgeline Manufacturing",
    ))

    assert res["importable_rows"] == 1
    assert len(res["duplicate_rows"]) == 1
    assert "earlier row in this file" in res["duplicate_rows"][0]["reason"]
    # The SECOND occurrence is the one skipped; the first still imports.
    assert res["duplicate_rows"][0]["row"] == 2


@pytest.mark.asyncio
async def test_the_preview_declares_what_it_cannot_promise(session, seeded_world):
    """Accounts also match on SIMILAR names ("Mr Cooper" / "Mr. Cooper"), which
    is a judgement made at upload. The preview does not guess it — and does not
    hide it either."""
    w = seeded_world
    res = await _analyze(session, _admin(w), "account", _csv("Company Name", "AtOS"))

    note = res["duplicate_note"]
    assert note and "similar" in note.lower()
    # And it says which way the number can move, which is the actionable part.
    assert "only go down" in note

    # The entities whose dedup test IS the exact one carry no such caveat.
    for entity, text in (
        ("lead", _csv("subject", "Plant RFI")),
        ("opportunity", _csv("name,account_name", "Deal,AtOS")),
    ):
        other = await _analyze(session, _admin(w), entity, text)
        assert other["duplicate_note"] is None, entity


@pytest.mark.asyncio
async def test_a_soft_deleted_account_is_not_reported_as_a_duplicate(
    session, seeded_world
):
    """A deleted record is not on file. Reporting it would tell the user to fix
    a collision with something they cannot see."""
    w = seeded_world
    acct = await _account(session, w, "Gone Industries")
    acct.is_deleted = True
    await session.flush()

    res = await _analyze(session, _admin(w), "account", _csv(
        "Company Name", "Gone Industries",
    ))
    assert res["duplicate_rows"] == []
    assert res["importable_rows"] == 1


# ── Contacts ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_contact_already_at_that_account_is_previewed(session, seeded_world):
    w = seeded_world
    acct = await _account(session, w, "Ridgeline Manufacturing")
    session.add(Contact(
        org_id=w.org_a.id, account_id=acct.id, first_name="Dana",
        last_name="Whitfield", email="dana.whitfield@ridgeline.com",
    ))
    await session.flush()

    res = await _analyze(session, _admin(w), "contact", _csv(
        "first_name,last_name,email,account_name",
        '"Dana","Whitfield","dana.whitfield@ridgeline.com","Ridgeline Manufacturing"',
        '"Ray","Okonkwo","ray@ridgeline.com","Ridgeline Manufacturing"',
    ))
    assert len(res["duplicate_rows"]) == 1
    assert res["duplicate_rows"][0]["value"] == "dana.whitfield@ridgeline.com"
    assert res["importable_rows"] == 1


@pytest.mark.asyncio
async def test_an_email_less_contact_is_previewed_on_its_own_key(
    session, seeded_world
):
    """The (account, first, last) branch — the one 310 real contacts arrived
    on — gets the same preview as the email branch."""
    w = seeded_world
    acct = await _account(session, w, "Ridgeline Manufacturing")
    session.add(Contact(
        org_id=w.org_a.id, account_id=acct.id, first_name="Ray",
        last_name="Okonkwo", email=None,
    ))
    await session.flush()

    res = await _analyze(session, _admin(w), "contact", _csv(
        "first_name,last_name,account_name",
        '"Ray","Okonkwo","Ridgeline Manufacturing"',
    ))
    assert len(res["duplicate_rows"]) == 1
    assert res["duplicate_rows"][0]["value"] == "Ray Okonkwo"


@pytest.mark.asyncio
async def test_a_contact_at_a_NEW_account_is_never_a_duplicate(
    session, seeded_world
):
    """An account we do not hold cannot already hold this person. Matching on
    the name alone, across companies, would flag two different people."""
    w = seeded_world
    acct = await _account(session, w, "Ridgeline Manufacturing")
    session.add(Contact(
        org_id=w.org_a.id, account_id=acct.id, first_name="Dana",
        last_name="Whitfield", email="dana@ridgeline.com",
    ))
    await session.flush()

    res = await _analyze(session, _admin(w), "contact", _csv(
        "first_name,last_name,email,account_name",
        '"Dana","Whitfield","dana@ridgeline.com","Some Other Company"',
    ))
    assert res["duplicate_rows"] == []


# ── Opportunities ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_an_open_deal_of_the_same_name_is_previewed(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    acct = await _account(session, w, "Ridgeline Manufacturing")
    off = ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    session.add(Opportunity(
        org_id=w.org_a.id, short_id=f"OPP-{uuid.uuid4().hex[:6]}",
        name="Plant Modernisation", account_id=acct.id, region_id=w.region_a1.id,
        service_offering_id=off.id, stage=OppStage.QUALIFYING,
        stage_changed_at=datetime.now(UTC),
        tcv_currency="USD", owner_user_id=w.user_rep_a1.id,
    ))
    await session.flush()

    res = await _analyze(session, _admin(w), "opportunity", _csv(
        "name,account_name",
        '"Plant Modernisation","Ridgeline Manufacturing"',
        '"Second Phase","Ridgeline Manufacturing"',
    ))
    assert len(res["duplicate_rows"]) == 1
    assert res["duplicate_rows"][0]["value"] == "Plant Modernisation"
    # Double-counted pipeline is a revenue bug, and the reason says so.
    assert "pipeline" in res["duplicate_rows"][0]["reason"]


@pytest.mark.asyncio
async def test_a_CLOSED_deal_of_the_same_name_is_not_a_duplicate(
    session, seeded_world
):
    """Mirrors `_dedup_opportunity`: "Managed Services renewal" won in FY25 and
    open again in FY26 is real pipeline, not a dupe. The preview must draw the
    line in the same place the import does."""
    from src.models.opportunity import CloseOutcome
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    acct = await _account(session, w, "Ridgeline Manufacturing")
    off = ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    session.add(Opportunity(
        org_id=w.org_a.id, short_id=f"OPP-{uuid.uuid4().hex[:6]}",
        name="Managed Services renewal", account_id=acct.id,
        region_id=w.region_a1.id, service_offering_id=off.id,
        stage=OppStage.CLOSING, close_outcome=CloseOutcome.WON,
        stage_changed_at=datetime.now(UTC),
        tcv_currency="USD", owner_user_id=w.user_rep_a1.id,
    ))
    await session.flush()

    res = await _analyze(session, _admin(w), "opportunity", _csv(
        "name,account_name",
        '"Managed Services renewal","Ridgeline Manufacturing"',
    ))
    assert res["duplicate_rows"] == []


# ── The count the button reads ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_broken_row_is_not_counted_twice(session, seeded_world):
    """A row already refused for a bad value must not ALSO be reported as a
    duplicate, or one row would be subtracted from the total twice and the
    count could go negative."""
    w = seeded_world
    await _account(session, w, "AtOS")

    res = await _analyze(session, _admin(w), "account", _csv(
        "Company Name,Annual Revenue",
        '"AtOS","250M-1B"',
        '"Broken Co","massive"',
    ))
    assert res["total_rows"] == 2
    assert len(res["duplicate_rows"]) == 1
    assert len(res["row_errors"]) == 1
    assert res["importable_rows"] == 0
