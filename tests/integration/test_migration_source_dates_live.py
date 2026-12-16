"""Live-Postgres integration test — imported records keep their SOURCE date.

Org report 2026-08-20: "for creation date it shows today's date for leads etc.
can't we get the dates from D365?"

They could not, because the date was never asked for: `createdon` was absent
from all four OData `$select` lists and the CSV reader looked for no such
column. So `created_at` was simply the moment of insert, and a five-year-old
account read as though it arrived that morning — which makes lead ageing,
"recently created", and every date sort wrong across the whole imported book.

What these tests hold:
  - a CSV date lands on the record, whichever common header carried it;
  - an ISO-8601 stamp from the API lands too, normalised to UTC;
  - an unreadable or FUTURE date is ignored rather than stored or raised;
  - `created_at` is the only thing backdated — the audit row still carries the
    real import moment, so "how old is this" and "when did we get it" are both
    answerable.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.services.base import ActorContext
from src.services.dynamics_migration import (
    DynamicsMigrationService,
    parse_source_created,
    source_created_from_row,
)

pytestmark = pytest.mark.integration


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


# ── the pure parser ─────────────────────────────────────────────────────────


def test_iso_and_date_only_forms_are_accepted():
    assert parse_source_created("2024-03-11T09:15:00Z") == datetime(
        2024, 3, 11, 9, 15, tzinfo=UTC,
    )
    assert parse_source_created("2023-11-02T14:40:00+00:00") == datetime(
        2023, 11, 2, 14, 40, tzinfo=UTC,
    )
    # A naive CSV value is read as UTC — Dynamics exports UTC, and guessing a
    # local zone would shift every imported date by hours.
    assert parse_source_created("2020-06-01") == datetime(
        2020, 6, 1, tzinfo=UTC,
    )


def test_junk_and_future_dates_are_ignored_not_raised():
    """A record with an unreadable date is still worth importing — it just keeps
    the import timestamp. And nothing was created tomorrow, so a future stamp is
    an export error, not data; storing it would pin the row to the top of every
    newest-first list forever."""
    for bad in ("", "   ", "banana", "11/03/2024", "2099-01-01", None):
        assert parse_source_created(bad) is None


def test_the_csv_header_is_found_however_it_was_spelled():
    for header in ("createdon", "Created On", "created_date", "CREATED"):
        assert source_created_from_row({header: "2021-04-05", "name": "x"}) == (
            datetime(2021, 4, 5, tzinfo=UTC)
        )
    assert source_created_from_row({"name": "x"}) is None


# ── the import, end to end ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_imported_account_keeps_the_date_the_csv_gave_it(
    session, seeded_world
):
    w = seeded_world
    name = f"Backdated {uuid.uuid4().hex[:6]}"
    csv = (
        "name,country,createdon\n"
        f"{name},US,2019-07-15T10:30:00Z\n"
    )

    svc = DynamicsMigrationService(session, _admin(w))
    report = await svc.ingest_accounts_csv(
        csv_text=csv, region_id=w.region_a1.id,
    )
    assert report.accounts_created == 1, report.errors

    acct = (
        await session.execute(select(Account).where(Account.name == name))
    ).scalars().one()
    assert acct.created_at == datetime(2019, 7, 15, 10, 30, tzinfo=UTC)


@pytest.mark.asyncio
async def test_a_csv_without_the_column_still_imports(session, seeded_world):
    """No date is not an error. The record keeps the import timestamp it always
    had — refusing the row would trade a wrong date for no data."""
    w = seeded_world
    name = f"Undated {uuid.uuid4().hex[:6]}"

    svc = DynamicsMigrationService(session, _admin(w))
    report = await svc.ingest_accounts_csv(
        csv_text=f"name,country\n{name},US\n", region_id=w.region_a1.id,
    )
    assert report.accounts_created == 1, report.errors

    acct = (
        await session.execute(select(Account).where(Account.name == name))
    ).scalars().one()
    # Compared by DAY, not against a `datetime.now()` captured in the test:
    # `created_at` defaults to Postgres `now()`, which is TRANSACTION-start
    # time, so it lands microseconds BEFORE any timestamp taken inside the test
    # body — an obvious-looking `>= before` fails for a reason that has nothing
    # to do with the behaviour.
    assert acct.created_at.date() == datetime.now(UTC).date()


@pytest.mark.asyncio
async def test_an_imported_lead_keeps_its_source_date(session, seeded_world):
    w = seeded_world
    subject = f"Old lead {uuid.uuid4().hex[:6]}"
    csv = (
        "subject,company,email,createdon\n"
        f"{subject},Acme Rockets,a@acme.test,2022-02-08\n"
    )

    svc = DynamicsMigrationService(session, _admin(w))
    report = await svc.ingest_leads_csv(csv_text=csv, region_id=w.region_a1.id)
    assert report.leads_created == 1, report.errors

    lead = (
        await session.execute(select(Lead).where(Lead.subject == subject))
    ).scalars().one()
    assert lead.created_at == datetime(2022, 2, 8, tzinfo=UTC)


@pytest.mark.asyncio
async def test_the_audit_row_still_records_when_we_actually_imported(
    session, seeded_world
):
    """Only `created_at` is backdated. The import event keeps its own real
    timestamp, so both questions stay answerable: how old is this record, and
    when did it enter our system."""
    w = seeded_world
    name = f"Traceable {uuid.uuid4().hex[:6]}"

    svc = DynamicsMigrationService(session, _admin(w))
    await svc.ingest_accounts_csv(
        csv_text=f"name,country,createdon\n{name},US,2018-01-02\n",
        region_id=w.region_a1.id,
    )
    acct = (
        await session.execute(select(Account).where(Account.name == name))
    ).scalars().one()
    assert acct.created_at.year == 2018

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == acct.id)
            .where(AuditLog.action == "account.created_via_migration")
        )
    ).scalars().one()
    # TODAY, while the record itself says 2018 — the two dates are meant to
    # differ, and that difference is the whole point.
    assert row.created_at.date() == datetime.now(UTC).date()
    assert acct.created_at.date() != row.created_at.date()
