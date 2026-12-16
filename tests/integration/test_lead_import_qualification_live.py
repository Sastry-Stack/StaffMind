"""Live-Postgres integration test — stage + gate decisions arriving in a file.

Org decision 2026-08-20: "these 3 status also we have to make them applied to
the lead — lets say if SQL is approved in sheet same status should applicable in
lead", plus "it has to be intelligent: if the account is there it will map or
else it will create new account, the same has to be displayed here".

Status / MQL Status / SQL Status were refused outright until now, on the grounds
that "a gate decision needs an approver and a timestamp, so it cannot come from
a file". That is still true of a gate — so both are written, with the importer as
the approver, because they are the one asserting on the record that the gate was
cleared. Who decided it in the SOURCE system is not knowable from a spreadsheet,
so it is not invented; the audit row carries that gap.

The gate RULES are not re-implemented for imports. The file sets the decisions
and then the same two rules every other caller goes through decide the stage, so
these tests are really the org's own rule table, re-asserted for a spreadsheet:

    both gates approved   -> Qualified
    only SQL approved     -> stays New
    either gate rejected  -> lead closed (Disqualified)
"""

from __future__ import annotations

import uuid

import pytest

from tests.integration.conftest import ensure_region
from sqlalchemy import func, select

from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration


def _admin(w, *, region_id=..., user=None):
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id,
        user_id=u.id,
        role="org_admin",
        region_id=u.region_id if region_id is ... else region_id,
        is_restricted_partner=False,
    )


async def _source_channel(session, org_id, code="inbound_marketing"):
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code=code, label="Inbound Marketing", is_active=True,
    )
    session.add(sc)
    await session.flush()
    return sc




def _subject() -> str:
    """A subject nothing else can collide with.

    These tests run against a live database that also carries records from
    manual verification, and a fixed subject like "Only sql" matched two rows —
    so the test failed on its own lookup instead of on the behaviour it exists
    to check.
    """
    return f"Import lead {uuid.uuid4().hex[:8]}"


async def _upload(session, actor, csv_text, name="leads.csv"):
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="lead", file_bytes=csv_text.encode("utf-8"), file_name=name,
    )
    return svc, job


async def _lead(session, subject):
    return (
        await session.execute(select(Lead).where(Lead.subject == subject))
    ).scalars().one()


@pytest.mark.asyncio
async def test_both_gates_approved_in_the_sheet_qualifies_the_lead(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,mql_status,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Approved,Approved\n",
    )
    assert (job.rows_committed, job.rows_failed) == (1, 0)

    lead = await _lead(session, subj)
    assert lead.mql_status == MqlStatus.APPROVED
    assert lead.sql_status == SqlStatus.APPROVED
    # DERIVED, not imported — the file said nothing about the stage.
    assert lead.status == LeadStatus.QUALIFIED
    # A gate decision carries an approver and a timestamp, or it is not one.
    assert lead.mql_approved_by is not None
    assert lead.sql_approved_at is not None


@pytest.mark.asyncio
async def test_only_sql_approved_leaves_the_lead_at_new(session, seeded_world):
    """The rule table verbatim: a single gate approval never moves the stage —
    only the composite condition does."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,mql_status,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Pending,Approved\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW
    # Nothing was approved on the MQL side, so nothing is stamped there.
    assert lead.mql_approved_by is None


@pytest.mark.asyncio
async def test_a_rejected_gate_in_the_sheet_closes_the_lead(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status,mql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Engaged,Rejected\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.mql_status == MqlStatus.REJECTED
    # The gate rule OUTRANKS the stage the file asked for. A file that rejects a
    # gate and also says "Engaged" contradicts itself, and the rule wins.
    assert lead.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_a_stage_alone_imports_without_touching_the_gates(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status\n"
        f"{subj},inbound_marketing,Acme Rockets,Contacted\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.status == LeadStatus.ATTEMPTING_CONTACT
    assert lead.mql_status == MqlStatus.PENDING
    assert lead.sql_status == SqlStatus.PENDING


@pytest.mark.asyncio
async def test_an_imported_gate_is_traceable_as_imported(session, seeded_world):
    """The approver on the record is the importer, because that is who asserted
    it. The audit row says the decision came from a file and that the original
    decider is unknown, so a reader can always tell an imported gate from one
    somebody reviewed here."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    admin_actor = _admin(w)
    subj = _subject()

    _svc, job = await _upload(
        session, admin_actor,
        "subject,source_channel,company_name,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Approved\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.sql_approved_by == admin_actor.user_id

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == lead.id)
            .where(AuditLog.action == "lead.qualification_imported")
        )
    ).scalars().one()
    assert row.context["source"] == "bulk_import"
    assert row.context["decided_in_source_system_by"] == "unknown"
    assert row.context["after"]["sql_status"] == "approved"


@pytest.mark.asyncio
async def test_converted_is_refused_rather_than_faked(session, seeded_world):
    """A converted lead means a real opportunity exists. The row is refused with
    the alternative, not silently downgraded to Qualified — a lead claiming a
    conversion it never had would offer a link to an opportunity that is not
    there. Same call the D365 OData pull already made: it imports OPEN leads
    only, because qualified ones became opportunities."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status\n"
        f"{subj},inbound_marketing,Acme Rockets,Converted\n",
    )
    assert (job.rows_committed, job.rows_rejected) == (0, 1)
    row = (await svc.list_rows(job.id))[0]
    assert "opportunity" in (row.validation_error or "").lower()


@pytest.mark.asyncio
async def test_an_unreadable_gate_value_is_refused_before_anything_is_created(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"
    subj = _subject()

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name,mql_status\n"
        f"{subj},inbound_marketing,{name},banana\n",
    )
    assert (job.rows_committed, job.rows_rejected) == (0, 1)
    assert "banana" in ((await svc.list_rows(job.id))[0].validation_error or "")
    # Refused at UPLOAD, so the account it named was never created either.
    assert (
        await session.execute(
            select(func.count()).select_from(Account).where(Account.name == name)
        )
    ).scalar_one() == 0


# ── What the preview promises about accounts ────────────────────────────────


@pytest.mark.asyncio
async def test_the_preview_says_which_accounts_map_and_which_are_created(
    session, seeded_world
):
    """The mapping step said "Must already exist in the StaffMind" while the importer
    quietly created the missing ones. The preview now answers the question a
    name actually raises: does this land on the account I mean, or make a new
    one?"""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    existing = w.account_a1.name
    fresh = f"Test {uuid.uuid4().hex[:6]}"

    svc = BulkImportService(session, _admin(w))
    plan = (await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,account_name\n"
            f"One,{existing}\n"
            f"Two,{fresh}\n"
            # The same name in a different case is ONE account, so ONE entry.
            f"Three,{fresh.lower()}\n"
        ).encode(),
        file_name="plan.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    ))["account_plan"]

    assert plan["matched"] == [existing]
    assert plan["will_create"] == [fresh]
    # `unmatched_effect`, not the old `creates_supported` boolean. Two states
    # could not tell "refused" apart from "imported without an account", which
    # is what contacts now do — so the preview carries WHICH of the three
    # happens rather than a flag that could only say two things.
    assert plan["unmatched_effect"] == "created"


@pytest.mark.asyncio
async def test_the_preview_does_not_promise_creation_for_opportunities(
    session, seeded_world
):
    """Only the LEAD importer creates a missing account, and the UI must not
    promise otherwise.

    Still true after 0076, and still the point of this test — what changed is
    the alternative. An opportunity naming an unknown account used to be
    REFUSED; now it imports unlinked, carrying the name. Either way it does not
    spawn a company: one typo in a deal file should not create a customer that
    half the pipeline then attaches itself to.

    An explicit mapping is passed because FIELD_CATALOG only carries `lead` so
    far — with nothing auto-mapped there would be nothing to report on, and the
    test would pass without exercising the rule.
    """
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    plan = (await svc.analyze_file(
        entity_type="opportunity",
        file_bytes=b"name,account_name\nDeal,Nowhere Ltd\n",
        file_name="opps.csv",
        column_mapping={"name": "name", "account_name": "account_name"},
    ))["account_plan"]

    assert plan["will_create"] == ["Nowhere Ltd"]
    # IMPORTED UNLINKED since 0076 (was "refused", on the reasoning that
    # `account_id` was NOT NULL — the org then changed the column). The row
    # arrives, the company name is kept on it, and no account is created:
    # contacts import unparented for the same reason, and only leads create.
    assert plan["unmatched_effect"] == "imported_unlinked"

# ── What the preview promises about ROWS ────────────────────────────────────
#
# "This rejected reason can shown in the lead preview itself so user can
# correct it and reupload it" (2026-08-20).
#
# The bug underneath the request: a value-level refusal was invisible until
# AFTER the import. The row went in, failed, and its reason appeared on the Bulk
# Import review page — by which point the rest of the file was committed. And
# because the readiness counter did not know about those refusals, the preview
# claimed "4 of 4 ready" for a file where one row was already doomed.


@pytest.mark.asyncio
async def test_the_preview_names_the_row_and_the_reason(session, seeded_world):
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name,mql_status\n"
            "Fine one,Acme Rockets,Approved\n"
            "Broken,Acme Balloons,new\n"
        ).encode(),
        file_name="rows.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )

    # The count EXCLUDES the doomed row — this is the half that was lying.
    assert result["total_rows"] == 2
    assert result["importable_rows"] == 1

    errors = result["row_errors"]
    assert len(errors) == 1
    assert errors[0]["row"] == 2          # 1-indexed over data rows
    assert errors[0]["field"] == "mql_status"
    assert "new" in errors[0]["message"]
    assert not result["row_errors_truncated"]


@pytest.mark.asyncio
async def test_the_preview_reason_is_the_same_sentence_the_import_gives(
    session, seeded_world
):
    """If the two drifted, a user would fix what the preview said and be
    refused again for a different reason. Same parsers, so same sentence."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()
    csv = (
        "subject,source_channel,company_name,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,maybe\n"
    )

    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="one.csv",
    ))["row_errors"][0]["message"]

    _svc, job = await _upload(session, _admin(w), csv)
    actual = (await _svc.list_rows(job.id))[0].validation_error

    assert predicted == actual


@pytest.mark.asyncio
async def test_a_row_number_in_the_preview_matches_the_review_page(
    session, seeded_world
):
    """A user who imports anyway has to be able to find the same row twice."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    good_a, good_b, bad = _subject(), _subject(), _subject()
    csv = (
        "subject,source_channel,company_name,mql_status\n"
        f"{good_a},inbound_marketing,Acme Rockets,Approved\n"
        f"{bad},inbound_marketing,Acme Balloons,nonsense\n"
        f"{good_b},inbound_marketing,Acme Kites,Pending\n"
    )

    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="three.csv",
    ))["row_errors"]
    assert [e["row"] for e in predicted] == [2]

    _svc, job = await _upload(session, _admin(w), csv)
    refused = [r for r in await _svc.list_rows(job.id) if r.status == "rejected"]
    assert [r.row_number for r in refused] == [2]
    assert (job.rows_committed, job.rows_rejected) == (2, 1)


@pytest.mark.asyncio
async def test_other_refusals_also_carry_their_row_and_reason(
    session, seeded_world
):
    """Not only the new value checks: the rule-11 branch and a missing required
    column were counted before but never located, so "1 row naming both" left
    the user hunting for which one."""
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name,account_name\n"
            "Both branches,Acme Rockets,Northwind Traders\n"
            "Neither,,\n"
            ",Acme Balloons,\n"
        ).encode(),
        file_name="branches.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )
    assert result["importable_rows"] == 0
    by_row = {e["row"]: e for e in result["row_errors"]}
    # The message NAMES both companies now, rather than saying "BOTH".
    #
    # It had to change when `_lead_branch` learned that a Dynamics export
    # states the same company twice for an existing-account lead (the lookup
    # plus a free-text copy) — 543 of the org's 803 real leads. So "both are
    # set" stopped being the refusable condition; "they are two DIFFERENT
    # companies" is. This row still names two different ones and is still
    # refused, and naming them is what lets the operator see the disagreement
    # instead of hunting for it.
    assert "two different" in by_row[1]["message"]
    assert "Acme Rockets" in by_row[1]["message"]
    assert "Northwind Traders" in by_row[1]["message"]
    # Row 2 names no company AND nobody. "neither" was the word when the rule
    # had two shapes; since 2026-09-09 there are three (a person with no
    # company is legitimate), so the message lists all three ways to identify
    # a lead — which is what the reader of this refusal actually needs.
    row2 = by_row[2]["message"].lower()
    assert "person" in row2 and "account" in row2 and "company" in row2
    assert by_row[3]["field"] == "subject"


@pytest.mark.asyncio
async def test_the_list_is_capped_but_the_counts_are_not(session, seeded_world):
    """A screen, not a report. Truncating the list must never make a file look
    cleaner than it is, so the aggregate count stays complete."""
    from src.services.bulk_import_service import _MAX_PREVIEW_ERRORS

    w = seeded_world
    bad_rows = _MAX_PREVIEW_ERRORS + 5
    lines = "".join(
        f"Row {i},Acme Rockets,nonsense\n" for i in range(bad_rows)
    )
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=("subject,company_name,mql_status\n" + lines).encode(),
        file_name="many.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )

    assert result["importable_rows"] == 0
    assert len(result["row_errors"]) == _MAX_PREVIEW_ERRORS
    assert result["row_errors_truncated"] is True
    # The COUNT is honest even though the list is clipped.
    counted = sum(i["count"] for i in result["row_issues"])
    assert counted == bad_rows

# ── Duplicates, predicted BEFORE the import ─────────────────────────────────
#
# "If we keep this in Done it is not useful — we have to keep it in preview"
# (2026-08-20). After the fact there is nothing left to decide: a duplicate is
# fixed in the SHEET, so the user has to hear about it while the sheet is still
# the thing in front of them.
#
# This is only safe to predict because lead dedup was aligned with
# `LeadService._assert_subject_unique` — an exact subject match, org-wide. For
# accounts and contacts dedup is a SIMILARITY judgement and is still not
# predicted, because a number the import then contradicts is worse than none.


@pytest.mark.asyncio
async def test_the_preview_names_rows_already_on_file(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken = _subject()
    fresh = _subject()

    # Land one lead so the next upload has something to collide with.
    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert job.rows_committed == 1

    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{taken},Acme Rockets\n"
            f"{fresh},Acme Rockets\n"
        ).encode(),
        file_name="dupes.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )

    dupes = result["duplicate_rows"]
    assert [d["row"] for d in dupes] == [1]
    assert dupes[0]["value"] == taken
    assert "already exists" in dupes[0]["reason"]
    # And the count reflects it: one of two will arrive. The Import button reads
    # this number, so a wrong one is a promise the import breaks.
    assert result["importable_rows"] == 1


@pytest.mark.asyncio
async def test_the_preview_catches_a_subject_repeated_within_the_file(
    session, seeded_world
):
    w = seeded_world
    subj = _subject()
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{subj},Acme Rockets\n"
            f"{subj},Other Ltd\n"
            f"{subj},Third Co\n"
        ).encode(),
        file_name="repeat.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )
    # ALL THREE import (org, 2026-08-21). This test used to assert rows 2 and
    # 3 were duplicates, and that was the 476-lead wall: three leads about the
    # same topic at THREE DIFFERENT companies are three leads, not one.
    #
    # A repeated topic is now composed with the party it belongs to, so the
    # three become distinct names and the file's own repetition stops being a
    # collision. The genuine-duplicate case — the same topic at the SAME
    # company — is asserted below.
    assert result["duplicate_rows"] == []
    assert result["importable_rows"] == 3


@pytest.mark.asyncio
async def test_the_same_topic_at_the_same_company_is_still_a_duplicate(
    session, seeded_world
):
    """Composing did not disable duplicate detection — it sharpened it.

    Two rows sharing a topic AND a party compose to the SAME name, so the
    second is still caught. That is the duplicate worth catching: the old rule
    flagged three different companies as duplicates of each other while this
    one, a real repeat, was indistinguishable from them.
    """
    w = seeded_world
    subj = _subject()
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{subj},Acme Rockets\n"
            f"{subj},Acme Rockets\n"
        ).encode(),
        file_name="same-party.csv",
        source_channel="inbound_marketing",
    )
    assert [d["row"] for d in result["duplicate_rows"]] == [2]
    assert "earlier row" in result["duplicate_rows"][0]["reason"]
    assert result["importable_rows"] == 1


@pytest.mark.asyncio
async def test_a_row_is_never_counted_against_the_total_twice(
    session, seeded_world
):
    """A row refused for a bad value must not ALSO be reported as a duplicate,
    or `importable_rows` would be decremented twice and could go negative."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken = _subject()
    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert job.rows_committed == 1

    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            # Already on file AND carrying an unreadable gate value.
            "subject,company_name,mql_status\n"
            f"{taken},Acme Rockets,nonsense\n"
        ).encode(),
        file_name="both.csv",
        # The fallback Source the operator picks on the Mapping step. Passed
        # because whether a lead row can import DEPENDS on it, and this test
        # is about a different refusal — without it every row refuses on
        # "no Source" and masks what is actually being asserted.
        source_channel="inbound_marketing",
    )
    reported = len(result["duplicate_rows"]) + len(result["row_errors"])
    assert reported == 1, (result["duplicate_rows"], result["row_errors"])
    assert result["importable_rows"] == 0


@pytest.mark.asyncio
async def test_the_prediction_matches_what_the_import_then_does(
    session, seeded_world
):
    """The preview's promise, checked against the outcome. If these two ever
    drift, the number on the Import button is a lie."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken, fresh = _subject(), _subject()
    _svc, first = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert first.rows_committed == 1

    csv = (
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n"
        f"{fresh},inbound_marketing,Acme Rockets\n"
    )
    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="p.csv",
    ))["importable_rows"]

    _svc2, job = await _upload(session, _admin(w), csv)
    assert job.rows_committed == predicted


@pytest.mark.asyncio
async def test_an_exact_account_match_IS_predicted_and_similarity_is_declared(
    session, seeded_world
):
    """Amended 2026-08-21. This test used to assert the opposite — that accounts
    predict NO duplicates, because their dedup test is a similarity judgement
    and "silence is the honest answer".

    The org reported the consequence: re-uploading an already-imported
    1,000-account file previewed as "1019 of 1019 ready to import" and warned
    about nothing. Silence was not honest, it was just quiet.

    The distinction the fix draws: an EXACT normalised-name match scores 1.000
    against the 0.92 threshold, so the import will always call it a duplicate —
    certain, not guessed. Similar-but-not-identical names remain unpredicted,
    and `duplicate_note` says so instead of leaving it to be found out. Full
    coverage in tests/integration/test_import_duplicate_preview_live.py.
    """
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="account",
        file_bytes=f"name,region\n{w.account_a1.name},US\n".encode(),
        file_name="accts.csv",
        column_mapping={"name": "name", "region": "region"},
    )
    assert len(result["duplicate_rows"]) == 1
    assert result["duplicate_rows"][0]["value"] == w.account_a1.name
    # And the count the Import button reads has come down with it.
    assert result["importable_rows"] == 0
    # The part that is still a judgement is stated, not predicted.
    assert "similar" in (result["duplicate_note"] or "").lower()
