"""Every destination the mapping screen OFFERS is one the importer WRITES.

This is the guardrail for the framework the org asked for on 2026-08-21
("extend Import to Accounts, Contacts and Opportunities as one reusable
framework"). The mapping UI renders `FIELD_CATALOG`, and the commit path is a
separate method per entity, so the two can drift apart in the one direction
that is invisible from either side: a field appears on the mapping screen, a
user maps their column to it, the import reports success, and the value is
never stored. Nothing errors. The data is simply not there.

Filling in the three new catalogues immediately produced four of those
(`revenue_band`, `engagement_type`, and the owner on both accounts and
contacts), which is why this file exists.

HOW IT STAYS TRUE. `EXPECTED` states, per entity, where each catalogue field
lands on the created record. The test asserts the KEY SET equals the catalogue
exactly — so adding a FieldSpec without saying where it lands fails here, and
the fix is either to write the field or not to offer it. That check is the
point of the file; the value assertions are what make it more than a lint.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.account import Account, RevenueBand
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import (
    CloseOutcome,
    EngagementType,
    Opportunity,
    OppHeat,
    OppStage,
)
from src.services.base import ActorContext
from src.services.bulk_import_service import (
    AUTO_COMMIT_ENTITIES,
    BulkImportService,
)
from src.services.import_mapping_rules import FIELD_CATALOG

#: Built, never typed: a literal escape inside a CSV fixture is one
#: round-trip away from becoming a real newline and breaking the file.
NL = chr(10)

pytestmark = pytest.mark.integration


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id,
        user_id=u.id,
        role="org_admin",
        region_id=u.region_id,
        is_restricted_partner=False,
    )


async def _run(session, actor, entity_type: str, csv_text: str, *, source=None):
    """`source` is the per-file Source picked on the upload screen — required
    for leads, and NOT a mappable column (a mapped "Source" once scored 0.80
    against `source_record_id` and would have filed it into the idempotency
    key)."""
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type=entity_type,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"{entity_type}.csv",
        source_channel=source,
    )
    if entity_type in AUTO_COMMIT_ENTITIES:
        return job, {"committed": job.rows_committed, "failed": job.rows_failed}
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    return job, await svc.commit_job(job.id)


def _csv(*lines: str) -> str:
    """A CSV body from a header line and its rows."""
    return "\n".join(lines) + "\n"


async def _row_errors(session, job_id) -> list[str]:
    """The reviewer-facing reason for every row that did not commit — quoted
    into the assertion so a failure here reads as the product would show it."""
    from src.models.bulk_import import BulkImportRow

    rows = (
        (await session.execute(select(BulkImportRow).where(BulkImportRow.job_id == job_id)))
        .scalars()
        .all()
    )
    return [r.validation_error for r in rows if r.status == "failed"]


# ─────────────────────────────────────────────────────────────────────────────
# Accounts
# ─────────────────────────────────────────────────────────────────────────────

# field -> (value written in the CSV, assertion against the created record)
ACCOUNT_EXPECTED: dict[str, tuple[str, object]] = {
    "name": ("Ridgeline Manufacturing", lambda a, w: a.name == "Ridgeline Manufacturing"),
    "domain": ("ridgeline.com", lambda a, w: a.domain == "ridgeline.com"),
    "website": (
        "https://www.ridgeline.com/en",
        lambda a, w: a.website == "https://www.ridgeline.com/en",
    ),
    # DELIBERATELY NOT A REAL COUNTRY. Since 2026-09-09 a blank region is
    # DERIVED from the country when a region of that name exists, and `regions`
    # is a GLOBAL table — so "US" here made this row's region depend on whether
    # the database happened to hold a "United States" region. It passed in CI
    # and failed locally, which is the worst kind of test.
    #
    # "Freedonia" is kept as given (an unrecognised country is never dropped)
    # and can never name a region, so this row asserts one thing at a time:
    # the country is stored, and a blank region falls back to the actor.
    # US -> "United States" normalisation is asserted in
    # `test_country_full_name_live.py`, and the derivation in
    # `test_region_from_country_live.py`.
    "country": ("Freedonia", lambda a, w: a.country == "Freedonia"),
    # A blank region column now means NO REGION (0077), not the importing
    # user's. The org asked twice: "it is auto assigning USA to all the
    # accounts, that should not happen".
    "region": ("", lambda a, w: a.region_id is None),
    # Industry became a catalog FK on 2026-08-25. These lambdas are sync, so
    # "is it stored" is checked here and the resolved NAME is asserted
    # explicitly below (the resolver call needs an await).
    "industry": ("Industrial Manufacturing", lambda a, w: a.industry_type_id is not None),
    "revenue_band": ("250M-1B", lambda a, w: a.revenue_band == RevenueBand.FROM_250M_TO_1B),
    "phone": ("+1 415 555 0100", lambda a, w: a.phone == "+1 415 555 0100"),
    "employee_count": ("1,200", lambda a, w: a.employee_count == 1200),
    "public_revenue_usd": (
        "$640,000,000",
        lambda a, w: a.public_revenue_usd == Decimal("640000000"),
    ),
    "ownership": ("Private", lambda a, w: a.ownership == "Private"),
    "address_street1": ("400 Foundry Way", lambda a, w: a.address_street1 == "400 Foundry Way"),
    "address_street2": ("Building C", lambda a, w: a.address_street2 == "Building C"),
    "address_city": ("Akron", lambda a, w: a.address_city == "Akron"),
    "address_state": ("Ohio", lambda a, w: a.address_state == "Ohio"),
    "address_postal_code": ("44301", lambda a, w: a.address_postal_code == "44301"),
    "description": (
        "Tier-1 supplier, three plants.",
        lambda a, w: a.description == "Tier-1 supplier, three plants.",
    ),
    # Staffing agreement (0098). This session carries no division (the system
    # view), so the values are accepted; the Services refusal and the Staffing
    # path are proven in test_import_staffing_agreement_live.py.
    "agreement_status": ("MSA in place", lambda a, w: a.agreement_status == "msa_active"),
    "agreement_date": (
        "2025-01-15", lambda a, w: a.agreement_date.isoformat() == "2025-01-15",
    ),
    "agreement_end_date": (
        "2027-01-14", lambda a, w: a.agreement_end_date.isoformat() == "2027-01-14",
    ),
    "owner_email": (None, lambda a, w: a.owner_user_id == w.user_rep_a1.id),
    # Covered by its own test below: one row cannot exercise both owner columns,
    # because email deliberately WINS over name.
    # Unassertable HERE: `owner_email` sits in the same row and outranks
    # it. Proven instead by
    # test_import_lead_field_coverage_live.py::test_owner_name_assigns_the_owner_when_no_email_is_given
    # against `_apply_owner`, the one helper all four entities share.
    "owner_name": (None, None),
    # Import provenance (migration 0072). Offered on accounts since the
    # mapping screen could not otherwise expose the one column that makes an
    # account import re-runnable. Stamped BOTH-OR-NEITHER, so this row carries
    # both — a half pair is deliberately NOT stored, which its own test in
    # test_import_source_keys_live.py covers.
    "source_system": ("dynamics", lambda a, w: a.source_system == "dynamics"),
    "source_record_id": (
        "acct-cov-1",
        lambda a, w: a.source_record_id == "acct-cov-1",
    ),
    # WHEN the other system created it (2026-09-09). The date is the point:
    # a five-year-old record importing as created-today makes ageing, staleness
    # and every date sort wrong for the whole migrated book.
    "source_created_at": (
        "2019-04-02",
        lambda a, w: a.created_at.date().isoformat() == "2019-04-02",
    ),
}


@pytest.mark.asyncio
async def test_every_account_field_the_mapper_offers_is_actually_stored(session, seeded_world):
    w = seeded_world
    catalogue = {f.field for f in FIELD_CATALOG["account"]}
    assert set(ACCOUNT_EXPECTED) == catalogue, (
        "A field was added to (or removed from) the account catalogue without "
        "saying where it lands. Missing here: "
        f"{sorted(catalogue - set(ACCOUNT_EXPECTED))}; stale here: "
        f"{sorted(set(ACCOUNT_EXPECTED) - catalogue)}."
    )

    fields = [f for f in ACCOUNT_EXPECTED if f != "owner_name"]
    values = {f: ACCOUNT_EXPECTED[f][0] for f in fields}
    values["owner_email"] = w.user_rep_a1.email

    header = ",".join(fields)
    row = ",".join(f'"{values[f]}"' for f in fields)
    job, counts = await _run(session, _admin(w), "account", f"{header}\n{row}\n")
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    acct = (
        (
            await session.execute(
                # NEWEST first, not `.one()`. The assertion is about the row THIS
                # test just imported, never "only one account has this name in the
                # whole database" — and the moment anybody imports a company by
                # the same name into the dev org (a sample file, a demo, a real
                # customer) `.one()` raises MultipleResultsFound and this reads as
                # a broken importer rather than a name clash.
                select(Account)
                .where(Account.name == "Ridgeline Manufacturing")
                .order_by(Account.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )

    unstored = [
        f
        for f in fields
        if ACCOUNT_EXPECTED[f][1] is not None and not ACCOUNT_EXPECTED[f][1](acct, w)
    ]
    assert not unstored, (
        f"Offered on the mapping screen, mapped by the user, imported without "
        f"error — and not stored: {unstored}."
    )

    # The industry column carries a NAME; the importer resolves it to a catalog
    # row (find-or-create — an industry the shared list doesn't have yet is
    # added rather than failing the row). Assert the value, not just the link.
    from src.services.industry_type_resolver import industry_name

    assert await industry_name(session, acct.industry_type_id) == "Industrial Manufacturing"


@pytest.mark.asyncio
async def test_one_web_column_fills_both_the_match_key_and_the_display_url(session, seeded_world):
    """`Account.domain` is not decoration: `LeadService` resolves an inbound
    email to its account by comparing the sender's domain against it
    (lead_service.py). A D365 export writes a full URL, so importing it
    verbatim produced a domain that could never match an address — and every
    lead from that customer arrived unattached.

    So whichever web column the file carries fills both fields: the bare host
    where the match needs it, the value as given where a person reads it.
    """
    w = seeded_world
    csv_text = _csv(
        "name,website",
        '"Ridgeline Manufacturing","https://www.ridgeline.com/en/contact"',
    )
    job, counts = await _run(session, _admin(w), "account", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    acct = (
        (
            await session.execute(
                # NEWEST first, not `.one()`. The assertion is about the row THIS
                # test just imported, never "only one account has this name in the
                # whole database" — and the moment anybody imports a company by
                # the same name into the dev org (a sample file, a demo, a real
                # customer) `.one()` raises MultipleResultsFound and this reads as
                # a broken importer rather than a name clash.
                select(Account)
                .where(Account.name == "Ridgeline Manufacturing")
                .order_by(Account.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )
    assert acct.domain == "ridgeline.com", (
        f"{acct.domain!r} cannot match an email domain, so leads from this "
        "customer will never find their account."
    )
    assert (
        acct.website == "https://www.ridgeline.com/en/contact"
    ), "The URL the file gave must survive for a person to click."


@pytest.mark.asyncio
async def test_a_web_value_that_is_not_a_host_is_not_stored_as_the_match_key(session, seeded_world):
    """ "call reception" in a website column must not become the org's match key
    — a junk domain breaks account resolution for every lead, not just this
    row. The row still imports; only the unusable value is dropped."""
    w = seeded_world
    csv_text = _csv("name,domain", '"Foundry Partners","call reception"')
    job, counts = await _run(session, _admin(w), "account", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    acct = (
        (await session.execute(select(Account).where(Account.name == "Foundry Partners")))
        .scalars()
        .one()
    )
    assert acct.domain is None
    # Not silently discarded either: it is still readable on the record.
    assert acct.website == "call reception"


@pytest.mark.asyncio
async def test_an_account_owner_can_arrive_as_a_NAME_not_only_an_address(session, seeded_world):
    """Exports from Dynamics carry "Account Owner Name", not an address — the
    exact reason 732 real leads landed owned by the importing admin."""
    w = seeded_world
    rep = w.user_rep_a1
    csv_text = "name,owner_name\n" f'"Foundry Partners","{rep.first_name} {rep.last_name}"\n'
    job, counts = await _run(session, _admin(w), "account", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    acct = (
        (await session.execute(select(Account).where(Account.name == "Foundry Partners")))
        .scalars()
        .one()
    )
    assert acct.owner_user_id == rep.id, (
        "The row named an owner and the account still belongs to whoever " "uploaded the file."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Contacts
# ─────────────────────────────────────────────────────────────────────────────

CONTACT_EXPECTED: dict[str, tuple[str, object]] = {
    "first_name": ("Dana", lambda c, w: c.first_name == "Dana"),
    "last_name": ("Whitfield", lambda c, w: c.last_name == "Whitfield"),
    "email": (
        "dana.whitfield@ridgeline.com",
        lambda c, w: c.email == "dana.whitfield@ridgeline.com",
    ),
    "account_name": ("Ridgeline Manufacturing", lambda c, w: c.account_id is not None),
    "phone": ("+1 415 555 0177", lambda c, w: c.phone == "+1 415 555 0177"),
    "title": ("VP Operations", lambda c, w: c.title == "VP Operations"),
    "linkedin_url": (
        "https://linkedin.com/in/danawhitfield",
        lambda c, w: c.linkedin_url == "https://linkedin.com/in/danawhitfield",
    ),
    # Standing context (migration 0096). Imported as given — a notes column is
    # usually the richest thing in a migrated contacts file, and dropping it
    # silently is how a decade of account knowledge fails to arrive.
    "notes": (
        "Reports to the CFO. Hates morning slots.",
        lambda c, w: c.notes == "Reports to the CFO. Hates morning slots.",
    ),
    "owner_email": (None, lambda c, w: c.owner_user_id == w.user_rep_a1.id),
    # Unassertable HERE: `owner_email` sits in the same row and outranks
    # it. Proven instead by
    # test_import_lead_field_coverage_live.py::test_owner_name_assigns_the_owner_when_no_email_is_given
    # against `_apply_owner`, the one helper all four entities share.
    "owner_name": (None, None),
    # Import provenance (migration 0072) — what 0066 asked for and left
    # undone. Contact dedup keyed on EMAIL, which 0066 made optional, so two
    # genuinely different "John Smith" at one account collapsed into one row.
    "source_system": ("dynamics", lambda c, w: c.source_system == "dynamics"),
    "source_record_id": (
        "cont-cov-1",
        lambda c, w: c.source_record_id == "cont-cov-1",
    ),
    # WHEN the other system created it (2026-09-09). The date is the point:
    # a five-year-old record importing as created-today makes ageing, staleness
    # and every date sort wrong for the whole migrated book.
    "source_created_at": (
        "2019-04-02",
        lambda c, w: c.created_at.date().isoformat() == "2019-04-02",
    ),
}


@pytest.mark.asyncio
async def test_every_contact_field_the_mapper_offers_is_actually_stored(session, seeded_world):
    from src.services.account_service import normalize_name

    w = seeded_world
    catalogue = {f.field for f in FIELD_CATALOG["contact"]}
    assert set(CONTACT_EXPECTED) == catalogue, (
        f"Missing here: {sorted(catalogue - set(CONTACT_EXPECTED))}; "
        f"stale here: {sorted(set(CONTACT_EXPECTED) - catalogue)}."
    )

    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    await session.flush()

    fields = [f for f in CONTACT_EXPECTED if f != "owner_name"]
    values = {f: CONTACT_EXPECTED[f][0] for f in fields}
    values["owner_email"] = w.user_rep_a1.email

    header = ",".join(fields)
    row = ",".join(f'"{values[f]}"' for f in fields)
    job, counts = await _run(session, _admin(w), "contact", f"{header}\n{row}\n")
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    c = (
        (
            await session.execute(
                # NEWEST first, for the same reason as the account lookups above:
                # the assertion is about the contact THIS test just imported, and
                # a namesake anywhere else in the dev org must not turn a passing
                # test into MultipleResultsFound.
                select(Contact)
                .where(Contact.last_name == "Whitfield")
                .order_by(Contact.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )

    unstored = [
        f for f in fields if CONTACT_EXPECTED[f][1] is not None and not CONTACT_EXPECTED[f][1](c, w)
    ]
    assert not unstored, f"Offered, mapped, imported — and not stored: {unstored}."


@pytest.mark.asyncio
async def test_a_contact_with_no_email_imports_rather_than_failing_the_row(session, seeded_world):
    """310 real contacts arrived with a name, a company and a phone number and
    no address (migration 0066 made the column nullable for them). The commit
    path still read `data["email"]`, so an unmapped email column failed the row
    with a bare KeyError."""
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    await session.flush()

    csv_text = (
        "first_name,last_name,account_name,phone\n"
        '"Ray","Okonkwo","Ridgeline Manufacturing","+1 216 555 0110"\n'
    )
    job, counts = await _run(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    c = (
        (await session.execute(select(Contact).where(Contact.last_name == "Okonkwo")))
        .scalars()
        .one()
    )
    assert c.email is None, "A missing email must store as absent, not as ''."
    assert c.phone == "+1 216 555 0110"


@pytest.mark.asyncio
async def test_re_uploading_email_less_contacts_does_not_duplicate_them(session, seeded_world):
    """The email-less branch keeps a dedup key — (account, first, last) —
    because the alternative is that every re-upload of a supplier list adds
    another copy of everyone on it."""
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    await session.flush()

    csv_text = _csv(
        "first_name,last_name,account_name,phone",
        '"Ray","Okonkwo","Ridgeline Manufacturing","+1 216 555 0110"',
    )
    _, first_run = await _run(session, _admin(w), "contact", csv_text)
    assert first_run["committed"] == 1

    job, second_run = await _run(session, _admin(w), "contact", csv_text)
    assert (
        second_run["committed"] == 0
    ), "The same person imported twice — an email-less contact has no key."
    # A repeat must read as a DUPLICATE held for review, not as a FAILURE:
    # nothing went wrong, the record is simply already here. (There is no
    # `rows_duplicate` counter on the job — duplicates surface as rows whose
    # status says so, which is what the review screen reads.)
    from src.models.bulk_import import BulkImportRow

    statuses = (
        await session.execute(
            select(BulkImportRow.status, BulkImportRow.matched_entity_id).where(
                BulkImportRow.job_id == job.id
            )
        )
    ).all()
    assert [s for s, _ in statuses] == ["duplicate"], statuses
    assert statuses[0][1] is not None, (
        "A duplicate must name the record it matched, or the reviewer cannot "
        "tell what it collided with."
    )
    assert job.rows_failed == 0

    from sqlalchemy import func as sa_func

    n = (
        await session.execute(
            select(sa_func.count())
            .select_from(Contact)
            .where(Contact.org_id == w.org_a.id)
            .where(Contact.last_name == "Okonkwo")
        )
    ).scalar_one()
    assert n == 1, f"{n} copies of one contact."


@pytest.mark.asyncio
async def test_a_namesake_who_DOES_have_an_email_is_a_different_person(session, seeded_world):
    """The fallback key must not swallow a real second person. Two Ray Okonkwos
    at one company, one with an address and one without, are two records — the
    email-less key only matches other email-less contacts."""
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    await session.flush()

    with_email = _csv(
        "first_name,last_name,email,account_name",
        '"Ray","Okonkwo","ray.okonkwo@ridgeline.com","Ridgeline Manufacturing"',
    )
    _, r1 = await _run(session, _admin(w), "contact", with_email)
    assert r1["committed"] == 1

    without_email = _csv(
        "first_name,last_name,account_name,phone",
        '"Ray","Okonkwo","Ridgeline Manufacturing","+1 216 555 0110"',
    )
    _, r2 = await _run(session, _admin(w), "contact", without_email)
    assert r2["committed"] == 1, "A namesake we can tell apart by address was silently dropped."


# ─────────────────────────────────────────────────────────────────────────────
# Opportunities
# ─────────────────────────────────────────────────────────────────────────────

OPPORTUNITY_EXPECTED: dict[str, tuple[str, object]] = {
    "name": (
        "Ridgeline Plant Modernisation",
        lambda o, w: o.name == "Ridgeline Plant Modernisation",
    ),
    "account_name": ("Ridgeline Manufacturing", lambda o, w: o.account_id is not None),
    "amount": ("$1,250,000.00", lambda o, w: o.tcv_amount == Decimal("1250000.00")),
    "currency": ("USD", lambda o, w: o.tcv_currency == "USD"),
    "stage": ("Develop", lambda o, w: o.stage == OppStage.DEVELOPING),
    "expected_close_date": ("2026-11-30", lambda o, w: str(o.expected_close_date) == "2026-11-30"),
    "probability": ("45", lambda o, w: o.probability_pct == 45),
    "region": ("", lambda o, w: o.region_id == w.region_a1.id),
    # Offered, never STORED: `opportunities` has no country column. It exists
    # only to derive the region when neither a Region column nor the account
    # supplies one (2026-11-17). Deliberately an unrecognised country, so this
    # row asserts one thing at a time - the blank region still falls back to
    # the account's, and the country cannot quietly win it.
    "country": ("Freedonia", None),
    "service_offering": ("Cloud", lambda o, w: o.service_offering_id is not None),
    "engagement_type": ("Fixed Price", lambda o, w: o.engagement_type == EngagementType.FIXED_BID),
    "owner_email": (None, lambda o, w: o.owner_user_id == w.user_rep_a1.id),
    # Unassertable HERE: `owner_email` sits in the same row and outranks
    # it. Proven instead by
    # test_import_lead_field_coverage_live.py::test_owner_name_assigns_the_owner_when_no_email_is_given
    # against `_apply_owner`, the one helper all four entities share.
    "owner_name": (None, None),
    # The pair the DATABASE holds a partial unique index on. Both or neither:
    # one alone identifies nothing, so `_stamp_source` writes neither.
    "source_system": ("dynamics", lambda o, w: o.source_system == "dynamics"),
    "source_record_id": ("D365-9001", lambda o, w: o.source_record_id == "D365-9001"),
    # D365's "Rating". The committer read `heat` all along; the field was
    # simply missing from the catalogue, so the column was silently dropped.
    "heat": ("Warm", lambda o, w: o.heat == OppHeat.WARM),
    # The three CLOSED-deal fields cannot ride in this row: an outcome forces
    # stage to CLOSING and probability to 100/0, which would contradict the
    # open-deal assertions above. They get their own test below, where the
    # interactions are the point rather than an obstacle.
    # The three closed-deal columns. Proven in
    # test_import_closed_opportunity_live.py — they need a WON row and a
    # LOST row, which one shared single-row fixture cannot express.
    "close_outcome": (None, None),
    "actual_close_date": (None, None),
    "won_amount": (None, None),
    # WHEN the other system created it (2026-09-09). The date is the point:
    # a five-year-old record importing as created-today makes ageing, staleness
    # and every date sort wrong for the whole migrated book.
    "source_created_at": (
        "2019-04-02",
        lambda o, w: o.created_at.date().isoformat() == "2019-04-02",
    ),
}

#: Fields covered by a dedicated test instead of the composed row above,
#: because their value CHANGES another field the row asserts on.
_OPPORTUNITY_SEPARATE = {
    "owner_name",  # email deliberately wins over name
    "close_outcome",  # forces stage + probability
    "actual_close_date",  # only meaningful on a closed row
    "won_amount",  # only accepted on a closed row
}


@pytest.mark.asyncio
async def test_every_opportunity_field_the_mapper_offers_is_actually_stored(session, seeded_world):
    from src.models.service_offering import ServiceOffering
    from src.services.account_service import normalize_name

    w = seeded_world
    catalogue = {f.field for f in FIELD_CATALOG["opportunity"]}
    assert set(OPPORTUNITY_EXPECTED) == catalogue, (
        f"Missing here: {sorted(catalogue - set(OPPORTUNITY_EXPECTED))}; "
        f"stale here: {sorted(set(OPPORTUNITY_EXPECTED) - catalogue)}."
    )

    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    session.add(
        ServiceOffering(
            org_id=w.org_a.id,
            name="Cloud",
            code=f"C-{uuid.uuid4().hex[:6]}",
        )
    )
    await session.flush()

    fields = [f for f in OPPORTUNITY_EXPECTED if f not in _OPPORTUNITY_SEPARATE]
    values = {f: OPPORTUNITY_EXPECTED[f][0] for f in fields}
    values["owner_email"] = w.user_rep_a1.email

    header = ",".join(fields)
    row = ",".join(f'"{values[f]}"' for f in fields)
    job, counts = await _run(session, _admin(w), "opportunity", f"{header}\n{row}\n")
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = (
        (
            await session.execute(
                select(Opportunity).where(Opportunity.name == "Ridgeline Plant Modernisation")
            )
        )
        .scalars()
        .one()
    )

    unstored = [
        f
        for f in fields
        if OPPORTUNITY_EXPECTED[f][1] is not None and not OPPORTUNITY_EXPECTED[f][1](opp, w)
    ]
    assert not unstored, f"Offered, mapped, imported — and not stored: {unstored}."


@pytest.mark.asyncio
async def test_a_closed_won_row_stores_its_outcome_date_and_closed_amount(session, seeded_world):
    """The three closed-deal columns of the real D365 export, together.

    They interact, which is why they are here and not in the composed row:

      * `close_outcome` = Won sets the outcome, forces stage to CLOSING (a won
        deal cannot sit at "qualifying", which is what happened when the file
        carried no Sales Stage column), zeroes `has_promise` and pins
        probability to 100;
      * `actual_close_date` dates the outcome. Without it a closed deal was
        dated from its EXPECTED close, so a deal expected in Q2 and won in Q3
        filed its revenue in Q2 — the attribution bug BoB number #2 exists to
        prevent;
      * `won_amount` (D365 "Actual Revenue") is what it actually closed at, and
        `tcv_amount` must SURVIVE as the pursuit estimate.
    """
    from src.models.service_offering import ServiceOffering
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    session.add(
        ServiceOffering(
            org_id=w.org_a.id,
            name="Cloud",
            code=f"C-{uuid.uuid4().hex[:6]}",
        )
    )
    await session.flush()

    csv_text = NL.join(
        [
            "name,account_name,amount,currency,expected_close_date,"
            "close_outcome,actual_close_date,won_amount",
            '"Ridgeline Retrofit","Ridgeline Manufacturing","$250,000.00",'
            '"USD","2026-06-30","Won","2026-09-15","$220,000.00"',
            "",
        ]
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = (
        (await session.execute(select(Opportunity).where(Opportunity.name == "Ridgeline Retrofit")))
        .scalars()
        .one()
    )

    assert opp.close_outcome == CloseOutcome.WON
    # Dated from the ACTUAL close, not the expected one.
    assert opp.close_outcome_at is not None
    assert opp.close_outcome_at.date().isoformat() == "2026-09-15"
    # The booked figure, with its provenance so it can be told apart from a
    # human's typed number later.
    assert opp.won_amount == Decimal("220000.00")
    assert opp.won_amount_source == "d365_import"
    # ...and the pursuit estimate SURVIVED.
    assert opp.tcv_amount == Decimal("250000.00")
    # Coherent closed state: no live-pipeline residue.
    assert opp.stage == OppStage.CLOSING
    assert opp.has_promise is False
    assert opp.probability_pct == 100


@pytest.mark.asyncio
async def test_an_imported_open_deal_is_not_promised_into_the_forecast(session, seeded_world):
    """An import does not manufacture a rep's commitment.

    `OpportunityService.create` defaults `has_promise=True` and the importer
    never overrode it, so every imported OPEN deal landed PROMISED — putting
    the export's own Probability straight into weighted pipeline, gap and
    coverage with nobody having called a single deal. RD §G makes has_promise
    the rep's promise (H-8), and "has promise" is already in NOT_IMPORTABLE
    for exactly that reason, so a file cannot set it either.
    """
    from src.models.service_offering import ServiceOffering
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    session.add(
        ServiceOffering(
            org_id=w.org_a.id,
            name="Cloud",
            code=f"C-{uuid.uuid4().hex[:6]}",
        )
    )
    await session.flush()

    csv_text = NL.join(
        [
            "name,account_name,amount,currency,expected_close_date,probability",
            '"Ridgeline Open","Ridgeline Manufacturing","$500,000.00","USD",' '"2026-12-31","75"',
            "",
        ]
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = (
        (await session.execute(select(Opportunity).where(Opportunity.name == "Ridgeline Open")))
        .scalars()
        .one()
    )
    assert opp.close_outcome is None
    # The probability the file stated is KEPT — it is a real fact about the
    # deal. What is not manufactured is the promise that would let it count.
    assert opp.probability_pct == 75
    assert opp.has_promise is False


@pytest.mark.asyncio
async def test_an_unreadable_commercial_model_refuses_the_row_by_name(session, seeded_world):
    """A model we cannot map must not import as a deal with no commercial
    model at all — that gap surfaces a quarter later, on the deal it mattered
    on. The refusal names the value and what is accepted."""
    from src.models.service_offering import ServiceOffering
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    session.add(
        ServiceOffering(
            org_id=w.org_a.id,
            name="Cloud",
            code=f"C-{uuid.uuid4().hex[:6]}",
        )
    )
    await session.flush()

    csv_text = (
        "name,account_name,engagement_type\n"
        '"Ridgeline Odd Model","Ridgeline Manufacturing","cost plus award fee"\n'
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 0
    errors = await _row_errors(session, job.id)
    assert errors and "cost plus award fee" in errors[0]
    assert "engagement type" in errors[0]


# ─────────────────────────────────────────────────────────────────────────────
# The framework itself
# ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_all_four_importable_entities_have_a_mapping_catalogue():
    """The mapping screen is driven by FIELD_CATALOG. An importable entity with
    no catalogue renders an empty mapping table, which reads as "this file has
    no recognisable columns" — the bug the org reported as "import only works
    for Leads"."""
    from src.models.bulk_import import JOB_ENTITY_TYPES

    # CONTACT is deliberately exempt from the "something must be required"
    # rule since 0075, and the exemption is stated rather than the rule
    # weakened. Its requirement is a per-ROW DISJUNCTION — a first name, a last
    # name or an email — which `FieldSpec.required` cannot express, because
    # marking any one of the three required would make it a FILE-level demand
    # and refuse an export that identifies every person by surname and address.
    #
    # The floor still exists, in two places, both tested:
    #   * the preview refuses a row with none of the three
    #     (`no_contact_handle`), and
    #   * `ContactService.create` raises on the same condition, so no caller
    #     can create a contact nothing can identify.
    # Tombstone: tests/integration/test_import_currency_and_nameless_contact_live.py
    ROW_LEVEL_REQUIREMENT = {"contact"}

    for entity in JOB_ENTITY_TYPES:
        specs = FIELD_CATALOG.get(entity)
        assert specs, f"{entity} is importable but offers no fields to map."
        if entity in ROW_LEVEL_REQUIREMENT:
            continue
        assert any(f.required for f in specs), (
            f"{entity} declares nothing required, so an empty file would pass "
            "review and commit zero rows without saying why."
        )


@pytest.mark.asyncio
async def test_a_lead_still_imports_after_the_framework_widened(session, seeded_world):
    """Leads are the reference implementation and the one entity that
    auto-commits. The three new catalogues share its code, so this is the
    regression that proves sharing did not cost the original."""
    from src.models.lead_source import LeadSource

    w = seeded_world
    session.add(
        LeadSource(
            org_id=w.org_a.id,
            code="inbound_marketing",
            label="Inbound",
            is_active=True,
        )
    )
    await session.flush()

    csv_text = (
        "subject,company_name,contact_first_name,contact_last_name,"
        "contact_email,estimated_value,owner_name\n"
        '"Plant automation RFI","Cascade Metals","Priya","Raman",'
        f'"priya.raman@cascademetals.com","$180,000",'
        f'"{w.user_rep_a1.first_name} {w.user_rep_a1.last_name}"\n'
    )
    job, counts = await _run(
        session,
        _admin(w),
        "lead",
        csv_text,
        source="inbound_marketing",
    )
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    lead = (
        (await session.execute(select(Lead).where(Lead.company_name == "Cascade Metals")))
        .scalars()
        .one()
    )
    assert lead.estimated_value == Decimal("180000")
    assert lead.owner_user_id == w.user_rep_a1.id
