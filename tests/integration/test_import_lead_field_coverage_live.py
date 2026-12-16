"""Every LEAD column the import template offers must actually be stored.

Accounts, contacts and opportunities each had one of these in
`test_import_field_coverage_live.py`; leads did not. The entity with the MOST
importable columns — 24 — was the one nothing proved. The blank template now
ships every one of them, so a column that is offered, mapped, imported and
then quietly dropped is a column somebody fills in for three thousand rows for
nothing.

It lives beside that file rather than inside it, and reuses its helpers: leads
need four separate runs where the other three entities need one, and threading
those through the shared single-row shape would have made all four harder to
read.

WHY FOUR RUNS, AND WHY THAT IS THE DOMAIN TALKING
-------------------------------------------------
A lead is EITHER against an existing account OR a net-new company (rule 14),
and the commit path enforces it: once an account resolves, `company_name` is
dropped. One row cannot cover both columns, and a test that tried would be
asserting a state the product refuses to hold.

The gates split for a similar reason. Approving MQL and SQL together
auto-advances `status` to qualified — so a row setting all three cannot also
prove `status` was read, because the value it supplied is legitimately
overwritten on the way in.

And `owner_name` is the fallback that `owner_email` outranks, so it is only
observable in a row that offers no email. That one was carried unasserted on
all three pre-existing tombstones.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.models.lead import Lead
from src.services.import_mapping_rules import FIELD_CATALOG
from tests.integration.test_import_field_coverage_live import (
    _admin,
    _row_errors,
    _run,
)

pytestmark = pytest.mark.integration


#: field -> (cell value, assertion). A `None` assertion means the column is
#: resolved into something else rather than stored verbatim, or is proven by
#: its own test further down — each one says which.
LEAD_EXPECTED: dict[str, tuple[object, object]] = {
    "subject": ("Replace the WMS", lambda l, w: l.subject == "Replace the WMS"),
    # Resolve-only: Lead carries no `country` column. It chooses the region for
    # an account this file may cause to be created.
    "country": ("India", None),
    # Branch B of rule 14 — proven by its own test, because an account
    # resolving in this run deliberately drops it.
    "company_name": ("Brightwater Logistics", None),
    "account_name": ("Ridgeline Manufacturing", lambda l, w: l.account_id is not None),
    "status": ("Engaged", lambda l, w: l.status.value == "engaged"),
    # Both gates — proven by their own test, where they are the only thing set.
    "mql_status": ("Approved", None),
    "sql_status": ("Approved", None),
    "contact_first_name": ("Dana", lambda l, w: l.contact_first_name == "Dana"),
    "contact_last_name": ("Whitfield", lambda l, w: l.contact_last_name == "Whitfield"),
    "contact_email": (
        "dana@ridgeline.com",
        lambda l, w: l.contact_email == "dana@ridgeline.com",
    ),
    "contact_phone": (
        "+1 415 555 0177",
        lambda l, w: l.contact_phone == "+1 415 555 0177",
    ),
    "contact_title": ("VP Operations", lambda l, w: l.contact_title == "VP Operations"),
    # Resolves to an existing contact on the account, or stays unset. Left
    # blank here: inventing a namesake would prove the resolver, not the column.
    "parent_contact_name": ("", None),
    "source_channel": ("referral", lambda l, w: (l.source_channel or "") != ""),
    "source_sub_channel": (
        "Partner intro",
        lambda l, w: l.source_sub_channel == "Partner intro",
    ),
    "region": ("A-Region-1", lambda l, w: l.region_id == w.region_a1.id),
    "estimated_value": ("125000", lambda l, w: l.estimated_value == Decimal("125000")),
    "currency": ("USD", lambda l, w: l.currency == "USD"),
    "description": (
        "Rip and replace, 9 sites.",
        lambda l, w: l.description == "Rip and replace, 9 sites.",
    ),
    "owner_email": (None, lambda l, w: l.owner_user_id == w.user_rep_a1.id),
    # Proven by its own test below — see the module docstring.
    "owner_name": (None, None),
    "source_system": ("dynamics", lambda l, w: l.source_system == "dynamics"),
    "source_record_id": ("lead-cov-1", lambda l, w: l.source_record_id == "lead-cov-1"),
    # WHEN the other system created it. A five-year-old lead importing as
    # created-today makes ageing and every date sort wrong for the whole book.
    "source_created_at": (
        "2019-04-02",
        lambda l, w: l.created_at.date().isoformat() == "2019-04-02",
    ),
}


async def _seed_ridgeline(session, w) -> None:
    from src.services.account_service import normalize_name

    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    await session.flush()


async def _newest_lead(session, subject: str) -> Lead:
    # NEWEST first: the assertion is about the lead THIS test imported, and a
    # namesake left by another test must not turn a pass into MultipleResults.
    return (
        (
            await session.execute(
                select(Lead)
                .where(Lead.subject == subject)
                .order_by(Lead.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )


def _csv(headers: list[str], values: dict[str, object]) -> str:
    head = ",".join(headers)
    row = ",".join('"{}"'.format(values[h]) for h in headers)
    return head + "\n" + row + "\n"


@pytest.mark.asyncio
async def test_every_lead_field_the_mapper_offers_is_actually_stored(session, seeded_world):
    """The catalogue and this table must agree, and then every entry in it
    must survive a real import."""
    w = seeded_world
    catalogue = {f.field for f in FIELD_CATALOG["lead"]}
    assert set(LEAD_EXPECTED) == catalogue, (
        f"Missing here: {sorted(catalogue - set(LEAD_EXPECTED))}; "
        f"stale here: {sorted(set(LEAD_EXPECTED) - catalogue)}."
    )

    await _seed_ridgeline(session, w)

    # Everything the existing-account branch can carry in one row.
    skip = {"company_name", "mql_status", "sql_status", "owner_name"}
    fields = [f for f in LEAD_EXPECTED if f not in skip]
    values: dict[str, object] = {f: LEAD_EXPECTED[f][0] for f in fields}
    values["owner_email"] = w.user_rep_a1.email

    job, counts = await _run(session, _admin(w), "lead", _csv(fields, values))
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    lead = await _newest_lead(session, "Replace the WMS")
    unstored = [
        f for f in fields if LEAD_EXPECTED[f][1] is not None and not LEAD_EXPECTED[f][1](lead, w)
    ]
    assert not unstored, f"Offered, mapped, imported — and not stored: {unstored}."


@pytest.mark.asyncio
async def test_the_net_new_company_branch_keeps_the_company_it_was_given(session, seeded_world):
    """Branch B of rule 14. `company_name` is dropped once an account
    resolves, so a row with no account is the only place it is observable."""
    w = seeded_world
    headers = ["subject", "company_name", "source_channel", "region"]
    values = {
        "subject": "Net-new WMS",
        "company_name": "Brightwater Logistics",
        "source_channel": "referral",
        "region": "A-Region-1",
    }

    job, counts = await _run(session, _admin(w), "lead", _csv(headers, values))
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    lead = await _newest_lead(session, "Net-new WMS")
    assert lead.company_name == "Brightwater Logistics"
    assert lead.account_id is None


@pytest.mark.asyncio
async def test_the_qualification_gates_arrive_from_the_file(session, seeded_world):
    """Both gates together. Clearing them auto-advances the lead, so the
    advance is the proof: it shows the values were read and ACTED ON, not
    written straight onto the row behind the gate logic."""
    w = seeded_world
    await _seed_ridgeline(session, w)
    headers = [
        "subject",
        "account_name",
        "source_channel",
        "mql_status",
        "sql_status",
    ]
    values = {
        "subject": "Gated WMS",
        "account_name": "Ridgeline Manufacturing",
        "source_channel": "referral",
        "mql_status": "Approved",
        "sql_status": "Approved",
    }

    job, counts = await _run(session, _admin(w), "lead", _csv(headers, values))
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    lead = await _newest_lead(session, "Gated WMS")
    assert lead.mql_status.value == "approved"
    assert lead.sql_status.value == "approved"
    assert lead.status.value == "qualified", (
        "both gates approved should advance the lead — if this fails, the "
        "columns were stored but the gate logic was bypassed"
    )


@pytest.mark.asyncio
async def test_owner_name_assigns_the_owner_when_no_email_is_given(session, seeded_world):
    """The fallback nothing asserted. `owner_email` outranks `owner_name`, so
    the only row that can prove the column is one that offers no email."""
    w = seeded_world
    await _seed_ridgeline(session, w)
    full_name = f"{w.user_rep_a1.first_name} {w.user_rep_a1.last_name}".strip()
    headers = ["subject", "account_name", "source_channel", "owner_name"]
    values = {
        "subject": "Owned by name",
        "account_name": "Ridgeline Manufacturing",
        "source_channel": "referral",
        "owner_name": full_name,
    }

    job, counts = await _run(session, _admin(w), "lead", _csv(headers, values))
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    lead = await _newest_lead(session, "Owned by name")
    assert lead.owner_user_id == w.user_rep_a1.id
