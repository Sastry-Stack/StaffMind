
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
    return "\n".join(lines) + "\n"


async def _row_errors(session, job_id) -> list[str]:
    from src.models.bulk_import import BulkImportRow

    rows = (
        (await session.execute(select(BulkImportRow).where(BulkImportRow.job_id == job_id)))
        .scalars()
        .all()
    )
    return [r.validation_error for r in rows if r.status == "failed"]


ACCOUNT_EXPECTED: dict[str, tuple[str, object]] = {
    "name": ("Ridgeline Manufacturing", lambda a, w: a.name == "Ridgeline Manufacturing"),
    "domain": ("ridgeline.com", lambda a, w: a.domain == "ridgeline.com"),
    "website": (
        "https://www.ridgeline.com/en",
        lambda a, w: a.website == "https://www.ridgeline.com/en",
    ),
    "country": ("Freedonia", lambda a, w: a.country == "Freedonia"),
    "region": ("", lambda a, w: a.region_id is None),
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
    "agreement_status": ("MSA in place", lambda a, w: a.agreement_status == "msa_active"),
    "agreement_date": (
        "2025-01-15", lambda a, w: a.agreement_date.isoformat() == "2025-01-15",
    ),
    "agreement_end_date": (
        "2027-01-14", lambda a, w: a.agreement_end_date.isoformat() == "2027-01-14",
    ),
    "owner_email": (None, lambda a, w: a.owner_user_id == w.user_rep_a1.id),
    "owner_name": (None, None),
    "source_system": ("dynamics", lambda a, w: a.source_system == "dynamics"),
    "source_record_id": (
        "acct-cov-1",
        lambda a, w: a.source_record_id == "acct-cov-1",
    ),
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

    from src.services.industry_type_resolver import industry_name

    assert await industry_name(session, acct.industry_type_id) == "Industrial Manufacturing"


@pytest.mark.asyncio
async def test_one_web_column_fills_both_the_match_key_and_the_display_url(session, seeded_world):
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
    assert acct.website == "call reception"


@pytest.mark.asyncio
async def test_an_account_owner_can_arrive_as_a_NAME_not_only_an_address(session, seeded_world):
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
    "notes": (
        "Reports to the CFO. Hates morning slots.",
        lambda c, w: c.notes == "Reports to the CFO. Hates morning slots.",
    ),
    "owner_email": (None, lambda c, w: c.owner_user_id == w.user_rep_a1.id),
    "owner_name": (None, None),
    "source_system": ("dynamics", lambda c, w: c.source_system == "dynamics"),
    "source_record_id": (
        "cont-cov-1",
        lambda c, w: c.source_record_id == "cont-cov-1",
    ),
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
    "country": ("Freedonia", None),
    "service_offering": ("Cloud", lambda o, w: o.service_offering_id is not None),
    "engagement_type": ("Fixed Price", lambda o, w: o.engagement_type == EngagementType.FIXED_BID),
    "owner_email": (None, lambda o, w: o.owner_user_id == w.user_rep_a1.id),
    "owner_name": (None, None),
    "source_system": ("dynamics", lambda o, w: o.source_system == "dynamics"),
    "source_record_id": ("D365-9001", lambda o, w: o.source_record_id == "D365-9001"),
    "heat": ("Warm", lambda o, w: o.heat == OppHeat.WARM),
    "close_outcome": (None, None),
    "actual_close_date": (None, None),
    "won_amount": (None, None),
    "source_created_at": (
        "2019-04-02",
        lambda o, w: o.created_at.date().isoformat() == "2019-04-02",
    ),
}

_OPPORTUNITY_SEPARATE = {
    "owner_name",
    "close_outcome",
    "actual_close_date",
    "won_amount",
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
    assert opp.close_outcome_at is not None
    assert opp.close_outcome_at.date().isoformat() == "2026-09-15"
    assert opp.won_amount == Decimal("220000.00")
    assert opp.won_amount_source == "d365_import"
    assert opp.tcv_amount == Decimal("250000.00")
    assert opp.stage == OppStage.CLOSING
    assert opp.has_promise is False
    assert opp.probability_pct == 100


@pytest.mark.asyncio
async def test_an_imported_open_deal_is_not_promised_into_the_forecast(session, seeded_world):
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
    assert opp.probability_pct == 75
    assert opp.has_promise is False


@pytest.mark.asyncio
async def test_an_unreadable_commercial_model_refuses_the_row_by_name(session, seeded_world):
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


@pytest.mark.asyncio
async def test_all_four_importable_entities_have_a_mapping_catalogue():
    from src.models.bulk_import import JOB_ENTITY_TYPES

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
