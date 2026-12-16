"""The brief for a lead and a contact: one composer, one layout, three cases.

A lead's brief reads the lead through `LeadService.get` (the 404 gate), its
company side from the lead's own company subject (a new company) or the
account's (a lead against an account), and its person side from the lead's
person subject. A contact's company side is its account's. Use this on a lead
writes the lead's company details through `LeadService.update`, audited like
an account. The prospect card carries only rows that have something in them,
and "In common" names only our active customers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound
from src.models.account import AccountStatus
from src.models.activity_transcript import ActivityType
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.models.lead_source import LeadSource
from src.models.research import ResearchFact, ResearchRun, ResearchView
from src.services import research_rules
from src.services.activity_service import ActivityService
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_brief_service import ResearchBriefService
from src.services.research_runner import ResearchRunner
from src.services.research_service import ResearchService
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM, hit, page

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]

PROFILE = "https://northwind-freight.example/about/leadership/jane-okafor"
_PERSON_PAGES = {
    PROFILE: page(
        PROFILE, "Jane Okafor — Northwind Freight",
        "Jane Okafor is chief operating officer of Northwind Freight.",
        date(2026, 2, 1),
    ),
}
ROLE_ONLY = {
    "facts": [
        {"field": "role", "value": "Chief operating officer", "value_json": None,
         "source_url": PROFILE,
         "quote": "Jane Okafor is chief operating officer of Northwind Freight.",
         "published_at": None},
    ],
    "items": [],
    "reason_for_conversation": None,
}


@pytest.fixture(autouse=True)
def recorder(monkeypatch):
    from src.jobs import tasks

    calls: list[tuple] = []
    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: calls.append(a))
    return calls


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    from src.integrations import research_sources

    async def _live(_session, _org_id):
        return FakeSources({}, services=("exa", "sec"))

    monkeypatch.setattr(research_sources, "live_sources_for_org", _live)


async def _on(session, actor):
    await OrgSettingsService(session, actor).update_settings({"research_enabled": True})


async def _channel(session, w) -> str:
    code = f"lc-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="Inbound"))
    await session.flush()
    return code


async def _new_company_lead(session, w, actor, *, website=NORTHWIND.website, **extra) -> Lead:
    return await LeadService(session, actor).create(
        subject=f"Pallets {uuid.uuid4().hex[:6]}", source_channel=await _channel(session, w),
        region_id=w.region_a1.id, company_name=NORTHWIND.name, company_website=website,
        **extra,
    )


async def _run(session, actor, subject_id, sources, llm) -> ResearchRun:
    return await ResearchRunner(session, actor, sources=sources, llm=llm).run(
        subject_id, trigger="added"
    )


async def _fact(session, run: ResearchRun, field: str, value: str, value_json=None):
    session.add(
        ResearchFact(
            org_id=run.org_id, subject_id=run.subject_id, run_id=run.id, field=field,
            value=value, value_json=value_json, source_title="Annual report 2026",
            source_url="https://northwind-freight.example/annual-report-2026.pdf",
            quote=f"{value}.", published_at=date(2026, 4, 30),
            retrieved_at=datetime(2026, 11, 2, tzinfo=UTC), service="exa",
        )
    )
    await session.flush()


async def test_a_leads_brief_shows_record_above_research(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    lead = await _new_company_lead(
        session, w, exec_a, company_employee_count=900,
        contact_first_name="Jane", contact_last_name="Okafor",
        contact_title="Operations director",
    )
    store = ResearchService(session, exec_a)
    company = await store.subject_for("leads", lead.id, create=True)
    run = await _run(
        session, exec_a, company.id,
        FakeSources(NORTHWIND.pages, competitor_pages=NORTHWIND.competitor_pages),
        StubLLM(NORTHWIND.payload),
    )
    assert run.status == "done", run.note

    b = await ResearchBriefService(session, exec_a).brief("leads", lead.id)
    assert b["kind"] == "leads"
    assert b["record"]["id"] == lead.id and b["record"]["name"] == "Jane Okafor"
    assert b["record"]["account_id"] is None  # a new company: the rows are the lead's own
    assert b["record"]["company"] == NORTHWIND.name
    assert [s["label"] for s in b["at_a_glance"]] == [
        "Reason for the conversation", "Who you are meeting", "Company size and results",
        "Worth knowing", "Competitor activity",
    ]
    rows = {r["field"]: r for r in b["about_company"]["rows"]}
    assert [r["label"] for r in b["about_company"]["rows"]] == [
        label for _, label in research_rules.ABOUT_COMPANY_ROWS
    ]
    staff = rows["staff"]
    assert staff["record_value"] == "900" and staff["research"]["value"] == "1,340"
    assert staff["record_by"] == "typed at intake by Exec A"
    assert staff["use_this"] is True
    # Revenue has no field on a lead: research shows, no button.
    assert rows["revenue"]["research"] is not None and rows["revenue"]["use_this"] is False
    assert b["about_company"]["ask_for_website"] is False
    assert b["researched"]["run_id"] == run.id
    assert b["researched"]["counts_toward"] == NORTHWIND.name
    assert b["run"]["id"] == run.id and b["run"]["status"] == "done"
    assert b["news"]["total"] == 1
    assert [c["name"] for c in b["competitors"]["items"]] == ["Carrow Logistics"]
    # The person was never researched: opening the brief queued their first run.
    assert b["person_run"]["status"] == "queued"
    assert "about_prospect" in b and "people" not in b
    # The Likely reason names the news item it rests on, by its headline.
    reason = b["about_prospect"]["reason"]
    assert reason["likely"] is True
    assert reason["rests_on_headlines"] == ["Northwind in talks to sell its pallet network"]
    # The meeting slot falls back to the title typed on the lead, with no source.
    meeting = next(s for s in b["at_a_glance"] if s["key"] == "meeting")
    assert meeting["value"] == "Operations director" and meeting["source"] is None

    # Check again now, viewed marks and news paging work on a lead brief.
    queued = await store.check_now("leads", lead.id)
    assert queued.subject_id == company.id and queued.trigger == "on_demand"
    await store.mark_viewed("leads", lead.id)
    viewed = (
        await session.execute(
            select(ResearchView.subject_id).where(ResearchView.user_id == w.user_exec_a.id)
        )
    ).scalars().all()
    assert company.id in viewed
    page_ = await store.items(lead_id=lead.id)
    assert page_["total"] == 1


async def test_an_account_lead_uses_the_accounts_company_subject(
    session, seeded_world, actor_for
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    store = ResearchService(session, exec_a)
    account_subject = await store.subject_for("accounts", w.account_a1.id, create=True)
    run = await _run(
        session, exec_a, account_subject.id, FakeSources(NORTHWIND.pages),
        StubLLM(NORTHWIND.payload),
    )
    lead = await LeadService(session, exec_a).create(
        subject="Expansion", source_channel=await _channel(session, w),
        region_id=w.region_a1.id, account_id=w.account_a1.id,
        contact_first_name="Sam", contact_last_name="Reed",
    )
    b = await ResearchBriefService(session, exec_a).brief("leads", lead.id)
    assert b["researched"]["run_id"] == run.id
    assert b["run"]["id"] == run.id  # the account is not researched again
    assert b["record"]["company"] == NORTHWIND.name
    rows = {r["field"]: r for r in b["about_company"]["rows"]}
    # The account's own record sits above the research; it is copied on the
    # account's brief, not from a lead.
    assert rows["website"]["record_value"] == NORTHWIND.website
    assert all(r["use_this"] is False for r in b["about_company"]["rows"])

    # A contact at the account: the same company side.
    contact = await ContactService(session, exec_a).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@northwind-freight.example", title="COO",
    )
    c = await ResearchBriefService(session, exec_a).brief("contacts", contact.id)
    assert c["researched"]["run_id"] == run.id and c["record"]["name"] == "Jane Okafor"
    assert c["record"]["company"] == NORTHWIND.name
    # The company rows are the account's: the page names and links the account.
    assert c["record"]["account_id"] == w.account_a1.id
    assert b["record"]["account_id"] == w.account_a1.id
    assert c["person_run"]["status"] == "queued"
    assert all(r["use_this"] is False for r in c["about_company"]["rows"])
    assert (await store.items(contact_id=contact.id))["total"] == 1


async def test_in_common_lists_only_our_active_customers(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    w.account_a2.name, w.account_a2.normalized_name = "Orinoco Foods", "orinoco foods"
    w.account_a2.account_status = AccountStatus.ACTIVE_CUSTOMER
    w.account_a1.name, w.account_a1.normalized_name = "Fenmoor Transport", "fenmoor transport"
    w.account_a1.account_status = AccountStatus.PROSPECT
    await session.flush()
    lead = await _new_company_lead(
        session, w, exec_a, contact_first_name="Jane", contact_last_name="Okafor"
    )
    store = ResearchService(session, exec_a)
    company = await store.subject_for("leads", lead.id, create=True)
    run = await _run(
        session, exec_a, company.id, FakeSources(NORTHWIND.pages), StubLLM(NORTHWIND.payload)
    )
    await _fact(
        session, run, "customers", "Orinoco Foods; Fenmoor Transport; Someone Else Ltd",
    )
    common = await store.in_common_customers(company.id)
    assert [c["name"] for c in common] == ["Orinoco Foods"]
    assert common[0]["account_id"] == w.account_a2.id

    b = await ResearchBriefService(session, exec_a).brief("leads", lead.id)
    assert b["about_prospect"]["in_common"] == {"customers": common}


async def test_in_common_matches_a_customer_by_its_website(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    w.account_a2.name, w.account_a2.normalized_name = "Halden", "halden"
    w.account_a2.website = "https://www.halden.example/"
    w.account_a2.account_status = AccountStatus.ACTIVE_CUSTOMER
    await session.flush()
    lead = await _new_company_lead(session, w, exec_a)
    store = ResearchService(session, exec_a)
    company = await store.subject_for("leads", lead.id, create=True)
    run = await _run(
        session, exec_a, company.id, FakeSources(NORTHWIND.pages), StubLLM(NORTHWIND.payload)
    )
    await _fact(
        session, run, "customers", "Halden Group plc",
        value_json=[{"name": "Halden Group plc", "website": "halden.example"}],
    )
    assert [c["account_id"] for c in await store.in_common_customers(company.id)] == [
        w.account_a2.id
    ]


async def test_a_pre_sales_actor_cannot_see_another_regions_lead_brief(
    session, seeded_world, actor_for
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    lead = await _new_company_lead(
        session, w, exec_a, contact_first_name="Jane", contact_last_name="Okafor"
    )  # region_a1
    company = await ResearchService(session, exec_a).subject_for("leads", lead.id, create=True)
    # Someone in the lead's region can open it, so the refusals below are the region.
    inside = actor_for(w.user_pre_sales_a1)
    assert (await ResearchBriefService(session, inside).brief("leads", lead.id))["kind"] == "leads"
    await ResearchService(session, inside).items(subject_id=company.id)

    outsider = actor_for(w.user_pre_sales_a2)
    store = ResearchService(session, outsider)
    with pytest.raises(NotFound):
        await ResearchBriefService(session, outsider).brief("leads", lead.id)
    with pytest.raises(NotFound):
        await store.check_now("leads", lead.id)
    with pytest.raises(NotFound):
        await store.mark_viewed("leads", lead.id)
    with pytest.raises(NotFound):
        await store.items(lead_id=lead.id)
    with pytest.raises(NotFound):
        await store.items(subject_id=company.id)
    with pytest.raises(NotFound):
        await ResearchBriefService(session, outsider).use_this("leads", lead.id, uuid.uuid4())


async def test_use_this_on_a_lead_writes_company_employee_count_with_an_audit_row(
    session, seeded_world, actor_for
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    lead = await _new_company_lead(session, w, exec_a, company_employee_count=900)
    company = await ResearchService(session, exec_a).subject_for("leads", lead.id, create=True)
    run = await _run(
        session, exec_a, company.id, FakeSources(NORTHWIND.pages), StubLLM(NORTHWIND.payload)
    )
    staff = (
        await session.execute(
            select(ResearchFact)
            .where(ResearchFact.subject_id == company.id)
            .where(ResearchFact.field == "staff")
        )
    ).scalar_one()

    out = await ResearchBriefService(session, exec_a).use_this("leads", lead.id, staff.id)
    assert out["field"] == "staff" and out["record"]["company_employee_count"] == 1340
    await session.refresh(lead)
    assert lead.company_employee_count == 1340

    used = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == lead.id)
            .where(AuditLog.action == "research.fact_used")
        )
    ).scalar_one()
    assert used.entity_type == "leads"
    assert used.context["field"] == "staff" and used.context["fact_id"] == str(staff.id)
    assert used.context["run_id"] == str(run.id)
    assert used.context["prior"] == {"company_employee_count": 900}
    assert used.context["new"] == {"company_employee_count": 1340}
    # The lead's own audit row records the change, through its own service.
    updated = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == lead.id)
            .where(AuditLog.action == "lead.updated")
        )
    ).scalar_one()
    assert updated.context["changed"] == {"company_employee_count": 1340}

    b = await ResearchBriefService(session, exec_a).brief("leads", lead.id)
    row = next(r for r in b["about_company"]["rows"] if r["field"] == "staff")
    assert row["same"] is True and row["use_this"] is False
    assert row["record_by"] == "set on the lead by Exec A"


async def test_an_ambiguous_company_asks_for_a_website(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    lead = await _new_company_lead(session, w, exec_a, website=None)
    company = await ResearchService(session, exec_a).subject_for("leads", lead.id, create=True)
    two = [
        hit("NORTHWIND FREIGHT INC", "320193", "1 Dock Road, Wilmington DE"),
        hit("NORTHWIND FREIGHT HOLDINGS INC", "1018724", "4 Quay St, Boston MA"),
    ]
    run = await _run(
        session, exec_a, company.id, FakeSources(NORTHWIND.pages, hits=two),
        StubLLM(NORTHWIND.payload),
    )
    assert run.status == "ambiguous"

    b = await ResearchBriefService(session, exec_a).brief("leads", lead.id)
    assert b["run"]["status"] == "ambiguous" and b["run"]["note"] == run.note
    assert "1018724" in b["run"]["note"]
    assert b["about_company"]["ask_for_website"] is True
    # Nothing was researched against a guess: no research, and nothing claimed
    # as looked for and not found.
    assert all(r["research"] is None for r in b["about_company"]["rows"])
    assert b["about_company"]["not_found"] == []
    assert b["researched"] is None and b["news"]["not_found"] is None
    assert all(s["looked_for"] is None for s in b["at_a_glance"])
    # Opening the brief does not re-run the ambiguous company against a guess.
    runs = (
        await session.execute(select(ResearchRun).where(ResearchRun.subject_id == company.id))
    ).scalars().all()
    assert [r.id for r in runs] == [run.id]


async def test_people_found_by_research_exclude_known_contacts(
    session, seeded_world, actor_for
):
    """A real run (fake sources, stub model): the leaders it names, less the
    contacts we already hold."""
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    w.account_a1.name = NORTHWIND.name
    await session.flush()
    await ContactService(session, exec_a).create(
        account_id=w.account_a1.id, first_name="tom", last_name="HALE",
        email=f"tom.{uuid.uuid4().hex[:6]}@northwind-freight.example",
    )
    store = ResearchService(session, exec_a)
    subject = await store.subject_for("accounts", w.account_a1.id, create=True)
    run = await _run(
        session, exec_a, subject.id, FakeSources(NORTHWIND.pages), StubLLM(NORTHWIND.payload)
    )
    assert run.status == "done", run.note
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert [p["name"] for p in b["people"]["known"]] == ["tom HALE"]
    found = b["people"]["found"]
    assert [(p["name"], p["title"]) for p in found] == [("Priya Shah", "Finance director")]
    assert found[0]["source"]["url"].endswith("annual-report-2026.pdf")
    assert found[0]["run_id"] == run.id


async def _own_scoped(session, user, actor_for):
    from dataclasses import replace

    from src.core.access_policy import OWN, AccessPolicy

    return replace(actor_for(user), access_policy=AccessPolicy(data_scope=OWN))


async def test_an_own_scoped_rep_reads_their_lead_at_another_owners_account(
    session, seeded_world, actor_for
):
    """Ownership gates lists, not foreign keys: a rep confined to their own
    records opens the brief of THEIR lead even though the account belongs to
    someone else — and Check again now and the news agree with the brief."""
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    rep = await _own_scoped(session, w.user_rep_a1, actor_for)
    lead = await LeadService(session, rep).create(
        subject="Own lead", source_channel=await _channel(session, w),
        region_id=w.region_a2.id, account_id=w.account_a2.id,  # owned by rep_a2
        contact_first_name="Sam", contact_last_name="Reed",
    )
    from src.services.account_service import AccountService

    with pytest.raises(NotFound):  # the account itself is not in their lists
        await AccountService(session, rep).get(w.account_a2.id)
    b = await ResearchBriefService(session, rep).brief("leads", lead.id)
    assert b["record"]["company"] == w.account_a2.name
    rows = {r["field"]: r for r in b["about_company"]["rows"]}
    assert rows["with_us"]["record_value"] is not None  # the account's record is shown
    store = ResearchService(session, rep)
    run = await store.check_now("leads", lead.id)
    assert run.status == "queued"
    assert (await store.items(lead_id=lead.id))["total"] == 0
    await store.mark_viewed("leads", lead.id)

    # Someone else's lead at the same account stays out of reach, everywhere.
    other = await LeadService(session, exec_a).create(
        subject="Not theirs", source_channel=await _channel(session, w),
        region_id=w.region_a2.id, account_id=w.account_a2.id,
    )
    with pytest.raises(NotFound):
        await ResearchBriefService(session, rep).brief("leads", other.id)
    with pytest.raises(NotFound):
        await store.check_now("leads", other.id)
    with pytest.raises(NotFound):
        await store.items(lead_id=other.id)


async def test_a_lead_whose_account_is_out_of_region_is_refused_everywhere(
    session, seeded_world, actor_for
):
    """The lead is in the actor's region; its account is not. The account is a
    foreign key gated once, so the brief, Check again now, the news and the
    viewed mark all refuse alike."""
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    lead = await LeadService(session, exec_a).create(
        subject="Split", source_channel=await _channel(session, w),
        region_id=w.region_a1.id, account_id=w.account_a2.id,
    )
    pre_sales = actor_for(w.user_pre_sales_a1)
    await LeadService(session, pre_sales).get(lead.id)  # the lead itself is visible
    store = ResearchService(session, pre_sales)
    for call in (
        ResearchBriefService(session, pre_sales).brief("leads", lead.id),
        store.check_now("leads", lead.id),
        store.items(lead_id=lead.id),
        store.mark_viewed("leads", lead.id),
    ):
        with pytest.raises(NotFound):
            await call


async def test_a_pre_sales_actor_cannot_see_another_regions_contact_brief(
    session, seeded_world, actor_for
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    contact = await ContactService(session, exec_a).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@northwind-freight.example",
    )  # account_a1 sits in region_a1
    inside = actor_for(w.user_pre_sales_a1)
    assert (await ResearchBriefService(session, inside).brief("contacts", contact.id))[
        "kind"
    ] == "contacts"
    person = await ResearchService(session, exec_a).subject_for("contacts", contact.id)
    await ResearchService(session, inside).items(subject_id=person.id)

    outsider = actor_for(w.user_pre_sales_a2)
    store = ResearchService(session, outsider)
    for call in (
        ResearchBriefService(session, outsider).brief("contacts", contact.id),
        store.check_now("contacts", contact.id),
        store.mark_viewed("contacts", contact.id),
        store.items(contact_id=contact.id),
        store.items(subject_id=person.id),
    ):
        with pytest.raises(NotFound):
            await call


async def test_check_again_now_on_a_person_only_lead_with_person_research_off_says_so(
    session, seeded_world, actor_for
):
    from src.core.exceptions import Validation

    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await OrgSettingsService(session, exec_a).update_settings(
        {"research_enabled": True, "person_research_enabled": False}
    )
    lead = await LeadService(session, exec_a).create(
        subject="Person only", source_channel=await _channel(session, w),
        region_id=w.region_a1.id, contact_first_name="Sam", contact_last_name="Reed",
    )
    with pytest.raises(Validation, match="Person research is off."):
        await ResearchService(session, exec_a).check_now("leads", lead.id)


async def test_absent_person_rows_are_absent_not_placeholders(
    session, seeded_world, actor_for
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _on(session, exec_a)
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    contact = await ContactService(session, exec_a).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@northwind-freight.example",
    )
    store = ResearchService(session, exec_a)
    person = await store.subject_for("contacts", contact.id, create=True)
    run = await _run(
        session, exec_a, person.id, FakeSources(_PERSON_PAGES), StubLLM(ROLE_ONLY)
    )
    assert run.status == "done", run.note

    b = await ResearchBriefService(session, exec_a).brief("contacts", contact.id)
    card = b["about_prospect"]
    # Only the role was found; nothing else gets a row, an empty list or a dash.
    assert set(card) == {"role"}
    assert card["role"]["value"] == "Chief operating officer"
    assert card["role"]["source"]["url"] == PROFILE
    assert "linkedin" not in str(card).lower()
    assert b["person_run"]["id"] == run.id

    # A logged call is our own record: it appears, with the count.
    await ActivityService(session, exec_a).create(
        activity_type=ActivityType.CALL, occurred_at=datetime.now(UTC),
        subject="Intro call", contact_id=contact.id,
    )
    again = await ResearchBriefService(session, exec_a).brief("contacts", contact.id)
    so_far = again["about_prospect"]["contact_so_far"]
    assert so_far["count"] == 1 and [a["subject"] for a in so_far["last"]] == ["Intro call"]
