"""Person research, its switch, the contact and lead triggers, the ambiguity rule.

A person (a contact, or a lead's prospect) is researched from public
professional sources only — LinkedIn is excluded on every search — under its
own org switch. A lead's company is researched too; a company name several
registered companies share, with no website on the lead, ends `ambiguous`
rather than researched against a guess (Review Focus 1).
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select

from src.agents.skill_research import PROMPT_VERSION_PERSON
from src.models.agent_decision import AgentDecision
from src.models.lead_source import LeadSource
from src.models.research import (
    ResearchCost,
    ResearchFact,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
)
from src.schemas.contact import ContactCreate
from src.schemas.lead import LeadCreate
from src.services.contact_service import ContactService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_runner import ResearchRunner
from src.services.research_service import ResearchService
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM, hit, page

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]

PROFILE = "https://northwind-freight.example/about/leadership/jane-okafor"
SPEAKERS = "https://logisticssummit.example/2026/speakers"

_PERSON_PAGES = [
    page(PROFILE, "Jane Okafor — Northwind Freight",
         "Jane Okafor is chief operating officer of Northwind Freight. "
         "She joined as chief operating officer in March 2023. "
         "Jane reports to the chief executive, Tom Hale. "
         "Before Northwind she led network planning at Carrow Logistics from 2018 to 2023.",
         date(2026, 2, 1)),
    page(SPEAKERS, "Logistics Summit 2026 — speakers",
         "Jane Okafor of Northwind Freight speaks on automating pallet networks.",
         date(2026, 9, 10)),
]
PERSON_PAGES = {p.url: p for p in _PERSON_PAGES}

PERSON_PAYLOAD = {
    "facts": [
        {"field": "role", "value": "Chief operating officer", "value_json": None,
         "source_url": PROFILE,
         "quote": "Jane Okafor is chief operating officer of Northwind Freight.",
         "published_at": None},
        {"field": "role_since", "value": "March 2023", "value_json": None,
         "source_url": PROFILE,
         "quote": "She joined as chief operating officer in March 2023.",
         "published_at": "2026-02-01"},
        {"field": "career", "value": "Carrow Logistics, then Northwind Freight",
         "value_json": [
             {"title": "Head of network planning", "org": "Carrow Logistics",
              "from": "2018", "to": "2023", "salary": "never kept"},
             {"title": "Chief operating officer", "org": "Northwind Freight",
              "from": "2023", "to": None},
         ],
         "source_url": PROFILE,
         "quote": "Before Northwind she led network planning at Carrow Logistics "
                  "from 2018 to 2023.",
         "published_at": "2026-02-01"},
        # A company field offered for a person is outside the vocabulary.
        {"field": "revenue", "value": "£412 million", "value_number": 412000000,
         "source_url": PROFILE,
         "quote": "Jane Okafor is chief operating officer of Northwind Freight.",
         "published_at": "2026-02-01"},
    ],
    "items": [
        {"headline": "Jane Okafor speaks on automating pallet networks",
         "summary": "A talk at the Logistics Summit 2026.", "kind": "post", "tone": "good",
         "source_url": SPEAKERS,
         "quote": "Jane Okafor of Northwind Freight speaks on automating pallet networks.",
         "published_at": "2026-09-10"},
    ],
    "reason_for_conversation": None,
}


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)


@pytest.fixture
def recorder(monkeypatch):
    from src.jobs import tasks

    r = _Recorder()
    monkeypatch.setattr(tasks.research_run, "delay", r)
    return r


async def _settings(session, actor, **values):
    await OrgSettingsService(session, actor).update_settings(values)


async def _channel(session, w) -> str:
    code = f"rp-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="Inbound"))
    await session.flush()
    return code


async def _subjects(session, **where):
    stmt = select(ResearchSubject)
    for k, v in where.items():
        stmt = stmt.where(getattr(ResearchSubject, k) == v)
    return (await session.execute(stmt)).scalars().all()


async def _runs(session, subject_id):
    return (
        await session.execute(select(ResearchRun).where(ResearchRun.subject_id == subject_id))
    ).scalars().all()


@pytest.fixture
async def person(session, seeded_world, actor_for):
    """Jane Okafor, a contact at Northwind Freight (account_a1)."""
    w = seeded_world
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    actor = actor_for(w.user_exec_a)
    contact = await ContactService(session, actor).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@northwind-freight.example",
    )
    subject = await ResearchService(session, actor).subject_for(
        "contacts", contact.id, create=True
    )

    class P:
        pass

    p = P()
    p.w, p.actor, p.contact, p.subject = w, actor, contact, subject

    async def run(sources, llm):
        return await ResearchRunner(session, actor, sources=sources, llm=llm).run(
            subject.id, trigger="added"
        )

    p.run = run
    return p


async def test_a_person_run_stores_role_and_career_with_sources(session, person):
    run = await person.run(FakeSources(PERSON_PAGES), StubLLM(PERSON_PAYLOAD))
    assert run.status == "done", run.note
    assert run.subject_kind == "person" and run.prompt_version == PROMPT_VERSION_PERSON
    company = (await _subjects(session, account_id=person.w.account_a1.id))[0]
    assert person.subject.company_subject_id == company.id
    assert run.company_subject_id == company.id

    facts = {
        f.field: f
        for f in (
            await session.execute(
                select(ResearchFact).where(ResearchFact.subject_id == person.subject.id)
            )
        ).scalars()
    }
    assert set(facts) == {"role", "role_since", "career"}  # revenue is not a person field
    assert facts["role"].value == "Chief operating officer"
    assert facts["role"].source_url == PROFILE and facts["role"].published_at == date(2026, 2, 1)
    assert facts["career"].value_json == [
        {"title": "Head of network planning", "org": "Carrow Logistics",
         "from": "2018", "to": "2023"},
        {"title": "Chief operating officer", "org": "Northwind Freight",
         "from": "2023", "to": None},
    ]
    [post] = (
        await session.execute(
            select(ResearchItem).where(ResearchItem.subject_id == person.subject.id)
        )
    ).scalars().all()
    assert post.kind == "post" and post.source_url == SPEAKERS

    decision = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.id == run.agent_decision_id)
        )
    ).scalar_one()
    assert decision.agent_id == "researcher.person"
    assert decision.prompt_version == PROMPT_VERSION_PERSON
    costs = (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id)
            .execution_options(populate_existing=True))
    ).scalars().all()
    assert costs and all(c.company_subject_id == company.id for c in costs)
    assert person.subject.last_run_id == run.id


async def test_linkedin_is_never_searched(session, person):
    sources = FakeSources(PERSON_PAGES)
    await person.run(sources, StubLLM(PERSON_PAYLOAD))
    searches = [(q, kw) for name, q, kw in sources.calls if name == "search"]
    assert [q for q, _ in searches] == [
        '"Jane Okafor" "Northwind Freight"',
        '"Jane Okafor" Northwind Freight interview OR speaker OR keynote OR podcast',
        'site:northwind-freight.example "Jane Okafor"',
    ]
    assert all("linkedin.com" in kw["exclude_domains"] for _, kw in searches)
    assert not any("linkedin" in q.lower() for q, _ in searches)
    assert not [c for c in sources.calls if c[0] in ("company_lookup", "company_pages")]


async def test_person_research_off_skips_with_a_note_and_no_cost(session, person):
    await _settings(session, person.actor, research_enabled=True, person_research_enabled=False)
    sources, llm = FakeSources(PERSON_PAGES), StubLLM(PERSON_PAYLOAD)
    run = await person.run(sources, llm)
    assert run.status == "skipped" and run.note == "person research is off"
    assert sources.calls == [] and llm.prompts == []
    assert (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id)
            .execution_options(populate_existing=True))
    ).first() is None
    assert (
        await session.execute(
            select(ResearchFact).where(ResearchFact.subject_id == person.subject.id)
        )
    ).first() is None


async def test_a_new_contact_queues_a_person_run_with_its_company(
    session, seeded_world, actor_for, recorder
):
    from src.routers import contacts as contacts_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _settings(session, actor, research_enabled=True)
    out = await contacts_router.create_contact(
        actor, session,
        ContactCreate(account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
                      email="jane.okafor@northwind-freight.example"),
    )
    [subject] = await _subjects(session, contact_id=out.id)
    company = (await _subjects(session, account_id=w.account_a1.id))[0]
    assert subject.kind == "person" and subject.display_name == "Jane Okafor"
    assert subject.company_subject_id == company.id
    [run] = await _runs(session, subject.id)
    assert run.status == "queued" and run.trigger == "added"
    assert run.company_subject_id == company.id
    assert run.prompt_version == PROMPT_VERSION_PERSON
    assert recorder.calls == [(str(w.org_a.id), str(subject.id), "added", str(run.id))]

    # Person research switched off: a new contact queues nothing.
    await _settings(session, actor, person_research_enabled=False)
    other = await contacts_router.create_contact(
        actor, session,
        ContactCreate(account_id=w.account_a1.id, first_name="Ade", last_name="Bello",
                      email="ade.bello@northwind-freight.example"),
    )
    assert await _subjects(session, contact_id=other.id) == []
    assert len(recorder.calls) == 1


async def test_a_new_contact_with_research_off_does_nothing(
    session, seeded_world, actor_for, recorder
):
    from src.routers import contacts as contacts_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await contacts_router.create_contact(
        actor, session,
        ContactCreate(account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
                      email="jane.off@northwind-freight.example"),
    )
    assert recorder.calls == []
    assert (await session.execute(select(ResearchSubject))).first() is None


async def test_a_failing_research_trigger_never_fails_the_contact_or_lead_create(
    session, seeded_world, actor_for, monkeypatch
):
    from src.routers import contacts as contacts_router
    from src.routers import leads as leads_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)

    async def _boom(self, record):
        raise RuntimeError("research is down")

    monkeypatch.setattr(ResearchService, "on_contact_created", _boom)
    monkeypatch.setattr(ResearchService, "on_lead_created", _boom)
    contact = await contacts_router.create_contact(
        actor, session,
        ContactCreate(account_id=w.account_a1.id, first_name="Res", last_name="Ilient",
                      email="res@northwind-freight.example"),
    )
    assert contact.first_name == "Res"
    lead = await leads_router.create_lead(
        actor, session,
        LeadCreate(subject="Resilient lead", source_channel=await _channel(session, w),
                   region_id=w.region_a1.id, company_name="Resilient Ltd"),
    )
    assert lead.subject == "Resilient lead"


async def test_a_new_company_lead_queues_a_company_run_and_a_person_run(
    session, seeded_world, actor_for, recorder
):
    from src.routers import leads as leads_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _settings(session, actor, research_enabled=True)
    lead = await leads_router.create_lead(
        actor, session,
        LeadCreate(subject="Pallet automation", source_channel=await _channel(session, w),
                   region_id=w.region_a1.id, company_name="Fenmoor Transport",
                   company_website="https://www.fenmoor.example/",
                   contact_first_name="Sam", contact_last_name="Reed"),
    )
    company = (await _subjects(session, lead_id=lead.id, kind="company"))[0]
    person = (await _subjects(session, lead_id=lead.id, kind="person"))[0]
    assert company.display_name == "Fenmoor Transport" and company.account_id is None
    assert company.website_domain == "fenmoor.example"
    assert person.display_name == "Sam Reed" and person.company_subject_id == company.id
    [company_run] = await _runs(session, company.id)
    [person_run] = await _runs(session, person.id)
    assert company_run.trigger == person_run.trigger == "added"
    assert person_run.company_subject_id == company.id
    assert sorted(c[1] for c in recorder.calls) == sorted([str(company.id), str(person.id)])


async def test_an_account_lead_reuses_the_accounts_subject(
    session, seeded_world, actor_for, recorder
):
    from src.routers import leads as leads_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _settings(session, actor, research_enabled=True)
    account_subject = await ResearchService(session, actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    lead = await leads_router.create_lead(
        actor, session,
        LeadCreate(subject="Expansion", source_channel=await _channel(session, w),
                   region_id=w.region_a1.id, account_id=w.account_a1.id,
                   contact_first_name="Sam", contact_last_name="Reed"),
    )
    assert await _subjects(session, lead_id=lead.id, kind="company") == []
    [person] = await _subjects(session, lead_id=lead.id, kind="person")
    assert person.company_subject_id == account_subject.id
    svc = ResearchService(session, actor)
    assert (await svc.subject_for("leads", lead.id)).id == account_subject.id
    # The account is not researched again because a lead names it.
    assert await _runs(session, account_subject.id) == []
    assert [c[1] for c in recorder.calls] == [str(person.id)]


async def _lead_company(session, w, actor, website=None):
    from src.services.lead_service import LeadService

    lead = await LeadService(session, actor).create(
        subject="Pallets", source_channel=await _channel(session, w),
        region_id=w.region_a1.id, company_name=NORTHWIND.name, company_website=website,
    )
    return await ResearchService(session, actor).subject_for("leads", lead.id, create=True)


_TWO = [
    hit("NORTHWIND FREIGHT INC", "320193", "1 Dock Road, Wilmington DE"),
    hit("NORTHWIND FREIGHT HOLDINGS INC", "1018724", "4 Quay St, Boston MA"),
]


async def test_several_companies_of_one_name_without_a_website_end_ambiguous(
    session, seeded_world, actor_for
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    subject = await _lead_company(session, w, actor)
    assert subject.kind == "company" and subject.lead_id is not None
    sources, llm = FakeSources(NORTHWIND.pages, hits=_TWO), StubLLM(NORTHWIND.payload)
    run = await ResearchRunner(session, actor, sources=sources, llm=llm).run(
        subject.id, trigger="added"
    )
    assert run.status == "ambiguous"
    for part in ("NORTHWIND FREIGHT INC", "320193", "1 Dock Road, Wilmington DE",
                 "NORTHWIND FREIGHT HOLDINGS INC", "1018724", "4 Quay St, Boston MA"):
        assert part in run.note
    assert "website" in run.note
    assert sources.searches() == [] and llm.prompts == []
    assert (
        await session.execute(select(ResearchFact).where(ResearchFact.subject_id == subject.id))
    ).first() is None
    assert subject.last_run_id is None


async def test_the_same_name_with_a_website_is_not_ambiguous(session, seeded_world, actor_for):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    subject = await _lead_company(session, w, actor, website=NORTHWIND.website)
    assert subject.website_domain == "northwind-freight.example"
    sources = FakeSources(NORTHWIND.pages, hits=_TWO)
    run = await ResearchRunner(session, actor, sources=sources, llm=StubLLM(NORTHWIND.payload)).run(
        subject.id, trigger="added"
    )
    assert run.status == "done", run.note
    lookups = [kw for name, _, kw in sources.calls if name == "company_lookup"]
    assert lookups == [{"website_domain": "northwind-freight.example"}]
    assert sources.searches()[0].startswith("site:northwind-freight.example ")
    assert subject.last_run_id == run.id


async def test_a_person_with_no_company_is_not_looked_for_and_says_so(
    session, seeded_world, actor_for
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    contact = await ContactService(session, actor).create(
        first_name="Lone", last_name="Person", email=f"lone.{uuid.uuid4().hex[:6]}@example.com",
    )
    svc = ResearchService(session, actor)
    subject = await svc.subject_for("contacts", contact.id, create=True)
    assert subject.company_subject_id is None
    sources, llm = FakeSources(PERSON_PAGES), StubLLM(PERSON_PAYLOAD)
    run = await ResearchRunner(session, actor, sources=sources, llm=llm).run(
        subject.id, trigger="added"
    )
    assert run.status == "done"
    assert run.note == "Not looked for: no company is known for this person."
    assert "No pages were found" not in run.note
    assert sources.calls == [] and llm.prompts == []
    assert subject.last_run_id is None
    assert (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id)
            .execution_options(populate_existing=True))
    ).first() is None


# ── Research about a person goes when the person goes (spec 8a) ─────────────


async def _admin(session, w):
    from src.models.user import User, UserRole

    u = User(
        org_id=w.org_a.id, email=f"rp-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rp", last_name="Adm", role=UserRole.ORG_ADMIN, region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _researched_run(session, w, subject, *, money: str):
    """One finished run for the subject with a fact, an item and a cost line."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from src.integrations.research_sources import CostLine

    now = datetime.now(UTC)
    run = ResearchRun(
        org_id=w.org_a.id, subject_id=subject.id,
        company_subject_id=subject.company_subject_id, subject_kind=subject.kind,
        subject_label=subject.display_name if subject.kind == "company" else None,
        trigger="added", status="done",
        prompt_version="t", model_name="t",
    )
    session.add(run)
    await session.flush()
    common = dict(
        org_id=w.org_a.id, subject_id=subject.id, run_id=run.id,
        source_title="t", source_url="https://x.example/p", quote="q",
        published_at=date(2026, 1, 1), retrieved_at=now, service="exa",
    )
    session.add(ResearchFact(field="role", value="Chief operating officer", **common))
    session.add(ResearchItem(
        fingerprint=uuid.uuid4().hex, headline="Talk", summary="", kind="post", tone="good",
        material=False, **common,
    ))
    await session.flush()
    return run, [CostLine("exa", 1, "searches", Decimal(money))]


async def _count(session, model, **where) -> int:
    stmt = select(model)
    for k, v in where.items():
        stmt = stmt.where(getattr(model, k) == v)
    return len((await session.execute(stmt)).scalars().all())


async def _bin(session, record):
    record.is_deleted = True
    await session.flush()


async def test_purging_a_contact_removes_their_research_and_keeps_the_money(
    session, person, actor_for
):
    from decimal import Decimal

    from src.services.recycle_bin_service import RecycleBinService
    from src.services.research_ledger_service import ResearchLedgerService

    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    company = await ResearchService(session, person.actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    person.subject.company_subject_id = company.id
    await session.flush()
    queued = await ResearchService(session, person.actor).enqueue_run(
        person.subject.id, trigger="added"
    )
    assert queued.subject_label is None
    run, lines = await _researched_run(session, w, person.subject, money="0.40")
    ledger = ResearchLedgerService(session, person.actor)
    await ledger.record_costs(run, lines)
    before = await ledger.month_spend(subject_id=company.id)
    assert before == {"exa": Decimal("0.40")}
    sid = person.subject.id

    await _bin(session, person.contact)
    admin = await _admin(session, w)
    await RecycleBinService(session, actor_for(admin)).purge(
        entity="contacts", record_id=person.contact.id
    )
    await session.flush()

    assert await _count(session, ResearchSubject, id=sid) == 0
    assert await _count(session, ResearchFact, subject_id=sid) == 0
    assert await _count(session, ResearchItem, subject_id=sid) == 0
    assert await ledger.month_spend(subject_id=company.id) == before
    [cost] = (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id)
            .execution_options(populate_existing=True))
    ).scalars().all()
    assert cost.subject_id is None and cost.company_subject_id == company.id
    assert await _count(session, ResearchSubject, id=company.id) == 1
    # The runs kept for the money carry no name.
    kept = (
        await session.execute(
            select(ResearchRun).where(ResearchRun.id.in_([run.id, queued.id]))
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    assert len(kept) == 2 and all(r.subject_label is None for r in kept)


async def test_purging_a_lead_removes_both_its_subjects(
    session, seeded_world, actor_for, recorder
):
    from src.routers import leads as leads_router
    from src.services.lead_service import LeadService
    from src.services.recycle_bin_service import RecycleBinService
    from src.services.research_ledger_service import ResearchLedgerService

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _settings(session, actor, research_enabled=True)
    out = await leads_router.create_lead(
        actor, session,
        LeadCreate(subject="Pallets", source_channel=await _channel(session, w),
                   region_id=w.region_a1.id, company_name="Fenmoor Transport",
                   company_website="https://www.fenmoor.example/",
                   contact_first_name="Sam", contact_last_name="Reed"),
    )
    company = (await _subjects(session, lead_id=out.id, kind="company"))[0]
    prospect = (await _subjects(session, lead_id=out.id, kind="person"))[0]
    ledger = ResearchLedgerService(session, actor)
    runs = {}
    for s in (company, prospect):
        run, lines = await _researched_run(session, w, s, money="0.25")
        await ledger.record_costs(run, lines)
        runs[s.id] = run
    ids = [company.id, prospect.id]

    lead = await LeadService(session, actor).get(out.id)
    await _bin(session, lead)
    admin = await _admin(session, w)
    await RecycleBinService(session, actor_for(admin)).purge(entity="leads", record_id=out.id)
    await session.flush()

    for sid in ids:
        assert await _count(session, ResearchSubject, id=sid) == 0
        assert await _count(session, ResearchFact, subject_id=sid) == 0
        assert await _count(session, ResearchItem, subject_id=sid) == 0
    costs = (
        await session.execute(
            select(ResearchCost).where(ResearchCost.run_id.in_([r.id for r in runs.values()]))
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    # The money stays, with every subject reference cleared (the lead's company
    # subject goes too, so the person's company link cannot survive it).
    assert len(costs) == 2
    assert all(c.subject_id is None and c.company_subject_id is None for c in costs)


async def _followed_person(session, w, company):
    subject = ResearchSubject(
        org_id=w.org_a.id, kind="person", display_name="Ola Fenn",
        normalized_name="ola fenn", origin="followed", watch=True,
        company_subject_id=company.id, followed_by_user_id=w.user_exec_a.id,
    )
    session.add(subject)
    await session.flush()
    return subject


async def test_unfollowing_a_followed_only_person_removes_their_facts_the_same_call(
    session, person
):
    from decimal import Decimal

    from src.models.audit_log import AuditLog
    from src.services.research_ledger_service import ResearchLedgerService

    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    company = await ResearchService(session, person.actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    followed = await _followed_person(session, w, company)
    sid = followed.id
    run, lines = await _researched_run(session, w, followed, money="0.30")
    ledger = ResearchLedgerService(session, person.actor)
    await ledger.record_costs(run, lines)

    await ResearchService(session, person.actor).unfollow(sid)
    await session.flush()

    assert await _count(session, ResearchSubject, id=sid) == 0
    assert await _count(session, ResearchFact, subject_id=sid) == 0
    assert await _count(session, ResearchItem, subject_id=sid) == 0
    [cost] = (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id)
            .execution_options(populate_existing=True))
    ).scalars().all()
    assert cost.subject_id is None and cost.amount_usd == Decimal("0.30")
    assert await ledger.month_spend(subject_id=company.id) == {"exa": Decimal("0.30")}
    audited = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "research.unfollowed")
            .where(AuditLog.entity_id == sid)
        )
    ).scalars().all()
    assert len(audited) == 1
    # The run kept for the money never named the person.
    assert (await session.get(ResearchRun, run.id, populate_existing=True)).subject_label is None


async def test_unfollowing_a_company_keeps_its_facts_and_stops_the_watch(session, person):
    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    svc = ResearchService(session, person.actor)
    company = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Carrow Logistics",
        normalized_name="carrow logistics", origin="followed", watch=True,
        followed_by_user_id=w.user_exec_a.id,
    )
    session.add(company)
    await session.flush()
    await _researched_run(session, w, company, money="0.10")

    await svc.unfollow(company.id)
    await session.flush()

    kept = await session.get(
        ResearchSubject, company.id, populate_existing=True
    )
    assert kept is not None and kept.watch is False
    assert await _count(session, ResearchFact, subject_id=company.id) == 1


async def test_a_contacts_subject_cannot_be_unfollowed(session, person):
    from src.core.exceptions import Validation

    await _settings(session, person.actor, research_enabled=True)
    with pytest.raises(Validation) as err:
        await ResearchService(session, person.actor).unfollow(person.subject.id)
    assert "remove the contact to remove their research" in str(err.value)
    assert await _count(session, ResearchSubject, id=person.subject.id) == 1


async def test_only_the_follower_or_a_manager_can_unfollow_a_followed_person(
    session, person, actor_for
):
    from src.core.exceptions import PermissionDenied
    from src.models.user import User, UserRole

    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    company = await ResearchService(session, person.actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    followed = await _followed_person(session, w, company)
    sid = followed.id

    with pytest.raises(PermissionDenied) as err:
        await ResearchService(session, actor_for(w.user_rep_a1)).unfollow(sid)
    assert "Only the person who followed them, or a manager" in str(err.value)
    assert await _count(session, ResearchSubject, id=sid) == 1

    manager = User(
        org_id=w.org_a.id, email=f"rp-mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rp", last_name="Mgr", role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
    )
    session.add(manager)
    await session.flush()
    await ResearchService(session, actor_for(manager)).unfollow(sid)
    await session.flush()
    assert await _count(session, ResearchSubject, id=sid) == 0


async def test_unfollow_is_not_found_while_research_is_off(session, person):
    from src.core.exceptions import NotFound

    await _settings(session, person.actor, research_enabled=False)
    with pytest.raises(NotFound):
        await ResearchService(session, person.actor).unfollow(person.subject.id)


async def test_a_user_who_cannot_open_the_company_cannot_unfollow_it(
    session, person, actor_for
):
    from src.core.exceptions import NotFound

    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    company = await ResearchService(session, person.actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    with pytest.raises(NotFound):
        await ResearchService(session, actor_for(w.user_pre_sales_a2)).unfollow(company.id)
    assert await _count(session, ResearchSubject, id=company.id) == 1


async def test_the_unfollow_route_answers_204_and_the_audit_names_no_person(
    session, person
):
    from src.models.audit_log import AuditLog
    from src.routers import research as research_router

    w = person.w
    await _settings(session, person.actor, research_enabled=True)
    company = await ResearchService(session, person.actor).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    followed = await _followed_person(session, w, company)
    sid = followed.id
    assert await research_router.unfollow(person.actor, session, sid) is None
    [row] = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "research.unfollowed")
            .where(AuditLog.entity_id == sid)
        )
    ).scalars().all()
    assert row.context == {"kind": "person"}
    assert "Ola" not in str(row.context)
