"""Following: anyone types a company or a person and follows it; a match joins
the record (its runs, facts, items and spend come with it), otherwise it stays
followed-only until someone adds the record (spec decision 10). The watchlist
is derived from open pipeline plus what people follow by hand, never a person.
Lead conversion carries a lead's research onto its account and contact, so a
converted lead's company is not researched (and paid for) twice (Ruling R11).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, Validation
from src.integrations.research_sources import CostLine
from src.models.audit_log import AuditLog
from src.models.lead import LeadStatus, SqlStatus
from src.models.lead_source import LeadSource
from src.models.opportunity import CloseOutcome
from src.models.research import (
    ResearchCompetitor,
    ResearchFact,
    ResearchRun,
    ResearchSubject,
)
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_service import ResearchService
from src.services.research_watch_service import ResearchWatchService
from tests.integration.research_doubles import FakeSources, StubLLM, page

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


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


@pytest.fixture
def on(session, seeded_world, actor_for):
    """Switch research on for org A (an admin's call), then hand back the world."""

    async def _on(**extra):
        await OrgSettingsService(session, actor_for(seeded_world.user_exec_a)).update_settings(
            {"research_enabled": True, **extra}
        )
        return seeded_world

    return _on


async def _channel(session, org_id) -> str:
    code = f"fl-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=org_id, code=code, label="Inbound"))
    await session.flush()
    return code


async def _subjects(session, **where):
    stmt = select(ResearchSubject)
    for k, v in where.items():
        stmt = stmt.where(getattr(ResearchSubject, k) == v)
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalars().all()


async def _runs(session, subject_id):
    return (
        await session.execute(select(ResearchRun).where(ResearchRun.subject_id == subject_id))
    ).scalars().all()


async def _audits(session, action, entity_id):
    return (
        await session.execute(
            select(AuditLog).where(AuditLog.action == action).where(AuditLog.entity_id == entity_id)
        )
    ).scalars().all()


async def _researched(session, subject, *, money: str) -> tuple[ResearchRun, list[CostLine]]:
    """One finished run for the subject with a fact and a cost line to record."""
    run = ResearchRun(
        org_id=subject.org_id, subject_id=subject.id,
        company_subject_id=subject.company_subject_id, subject_kind=subject.kind,
        subject_label=subject.display_name if subject.kind == "company" else None,
        trigger="followed", status="done", prompt_version="t", model_name="t",
    )
    session.add(run)
    await session.flush()
    session.add(ResearchFact(
        org_id=subject.org_id, subject_id=subject.id, run_id=run.id, field="industry",
        value="Road haulage", source_title="t", source_url="https://x.example/p", quote="q",
        published_at=date(2026, 1, 1), retrieved_at=datetime.now(UTC), service="exa",
    ))
    await session.flush()
    return run, [CostLine("exa", 1, "searches", Decimal(money))]


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _opportunity(session, actor, w, account, *, closed: bool = False):
    opp = await OpportunityService(session, actor).create(
        name=f"Deal {uuid.uuid4().hex[:6]}", account_id=account.id,
        service_offering_id=(await _offering(session, w.org_a.id)).id,
        region_id=account.region_id, tcv_currency="USD",
    )
    if closed:
        opp.close_outcome = CloseOutcome.LOST
        await session.flush()
    return opp


# ── following ──


async def test_following_a_website_creates_a_followed_only_company_and_queues_a_run(
    session, on, actor_for, recorder
):
    w = await on()
    rep = actor_for(w.user_rep_a1)
    subject = await ResearchService(session, rep).follow("https://www.fenmoor.example/about")

    assert subject.kind == "company" and subject.origin == "followed"
    assert subject.website_domain == "fenmoor.example"
    assert subject.account_id is None and subject.lead_id is None and subject.contact_id is None
    assert subject.watch is True
    assert subject.followed_by_user_id == w.user_rep_a1.id and subject.followed_at is not None
    [run] = await _runs(session, subject.id)
    assert run.trigger == "followed" and run.status == "queued"
    assert recorder.calls == [(str(w.org_a.id), str(subject.id), "followed", str(run.id))]
    assert len(await _audits(session, "research.followed", subject.id)) == 1

    # Following it again, typed differently, finds the same subject; no second run.
    again = await ResearchService(session, rep).follow("fenmoor.example")
    assert again.id == subject.id
    assert len(await _subjects(session, org_id=w.org_a.id, website_domain="fenmoor.example")) == 1
    assert len(recorder.calls) == 1


async def test_following_matches_website_then_company_number_then_name(
    session, on, actor_for, recorder
):
    w = await on()
    svc = ResearchService(session, actor_for(w.user_rep_a1))
    parent = await svc.subject_for("accounts", w.account_a1.id, create=True)
    # A competitor research named for an account the rep can open.
    by_number = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Carrow Logistics Inc",
        normalized_name="carrow logistics", company_number="1018724", registry="sec",
        origin="competitor", company_subject_id=parent.id,
    )
    session.add(by_number)
    await session.flush()

    assert (await svc.follow("1018724")).id == by_number.id
    assert (await svc.follow("Carrow Logistics")).id == by_number.id
    assert by_number.watch is True and by_number.followed_by_user_id == w.user_rep_a1.id
    assert len(await _subjects(session, org_id=w.org_a.id, normalized_name="carrow logistics")) == 1


async def test_following_a_name_with_an_account_of_that_name_joins_the_account(
    session, on, actor_for, recorder
):
    w = await on()
    # The account exists but was never researched: following it makes its own subject.
    subject = await ResearchService(session, actor_for(w.user_rep_a1)).follow("A1 Inc")
    assert subject.account_id == w.account_a1.id and subject.origin == "record"
    assert subject.watch is True
    assert [r.trigger for r in await _runs(session, subject.id)] == ["followed"]


async def test_following_what_the_actor_cannot_open_answers_as_no_match(
    session, on, actor_for, recorder
):
    """R16: following is not an existence oracle. A record (or its subject) the
    actor cannot open is answered exactly as no match, and never joined."""
    from src.services.research_service import subject_dict

    w = await on()
    hidden = await ResearchService(session, actor_for(w.user_exec_a)).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    # account_a2 moves out of pre_sales_a2's region and gets a website; no subject.
    w.account_a2.website = "https://a2-hidden.example"
    w.account_a2.region_id = w.region_a1.id
    await session.flush()
    outsider = ResearchService(session, actor_for(w.user_pre_sales_a2))

    unseen = await outsider.follow("Nobody Has This Ltd")
    answers = [
        await outsider.follow("A1 Inc"),  # a hidden account's subject, by name
        await outsider.follow("a2-hidden.example"),  # a hidden account, by website
    ]
    for got in answers:
        assert got.origin == "followed" and got.account_id is None and got.id != hidden.id
        assert subject_dict(got).keys() == subject_dict(unseen).keys()
        assert subject_dict(got)["record"] is None
    [kept] = await _subjects(session, id=hidden.id)
    assert kept.watch is False and kept.followed_by_user_id is None
    assert await ResearchService(session, actor_for(w.user_exec_a)).subject_for(
        "accounts", w.account_a2.id
    ) is None
    # Each is researched like any new follow, as it would be with no match.
    assert sorted(c[1] for c in recorder.calls) == sorted(
        str(s.id) for s in (unseen, *answers)
    )


async def test_a_name_several_companies_share_asks_for_the_website(
    session, on, actor_for, recorder
):
    """R17: a name-only follow never picks one of several companies."""
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    await AccountService(session, exec_).create(
        AccountCreate(name="Harbour Line", region_id=w.region_a1.id)
    )
    # Another company of that name, followed by its website before.
    other = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Harbour Line",
        normalized_name="harbour line", website_domain="harbourline.example",
        origin="followed", watch=True,
    )
    session.add(other)
    await session.flush()
    with pytest.raises(Validation, match="Type the company's website to tell them apart"):
        await ResearchService(session, exec_).follow("Harbour Line")
    assert [s.id for s in await _subjects(
        session, org_id=w.org_a.id, normalized_name="harbour line"
    )] == [other.id]
    assert recorder.calls == []
    # The website settles it.
    assert (await ResearchService(session, exec_).follow("harbourline.example")).id == other.id


async def test_following_a_linkedin_page_follows_a_person(session, on, actor_for, recorder):
    w = await on()
    svc = ResearchService(session, actor_for(w.user_rep_a1))
    person = await svc.follow("https://www.linkedin.com/in/ola-fenn-4a1b9c/?trk=x")
    assert person.kind == "person" and person.origin == "followed"
    assert person.linkedin_url == "https://www.linkedin.com/in/ola-fenn-4a1b9c"
    assert person.display_name == "Ola Fenn"
    assert [r.trigger for r in await _runs(session, person.id)] == ["followed"]
    audit = (await _audits(session, "research.followed", person.id))[0]
    assert "Ola" not in str(audit.context)

    second = await svc.follow("linkedin.com/in/Ola-Fenn-4a1b9c")
    assert second.id == person.id
    assert len(await _runs(session, person.id)) == 1


async def test_following_a_person_while_person_research_is_off_is_refused(
    session, on, actor_for, recorder
):
    w = await on(person_research_enabled=False)
    with pytest.raises(Validation, match="Person research is off"):
        await ResearchService(session, actor_for(w.user_rep_a1)).follow(
            "https://www.linkedin.com/in/ola-fenn"
        )
    assert await _subjects(session, org_id=w.org_a.id, kind="person") == []
    assert recorder.calls == []


async def test_a_linkedin_company_page_or_an_empty_query_is_refused(
    session, on, actor_for, recorder
):
    w = await on()
    svc = ResearchService(session, actor_for(w.user_rep_a1))
    with pytest.raises(Validation, match="LinkedIn company page"):
        await svc.follow("https://www.linkedin.com/company/fenmoor")
    with pytest.raises(Validation):
        await svc.follow("   ")
    assert await _subjects(session, org_id=w.org_a.id) == []


# ── joining ──


async def test_creating_an_account_with_that_website_joins_the_subject_and_its_spend(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    followed = await svc.follow("https://fenmoor.example")
    run, lines = await _researched(session, followed, money="0.40")
    ledger = ResearchLedgerService(session, exec_)
    await ledger.record_costs(run, lines)
    recorder.calls.clear()

    account = await AccountService(session, exec_).create(
        AccountCreate(name="Fenmoor Transport", region_id=w.region_a1.id,
                      website="https://www.fenmoor.example/")
    )
    await svc.on_account_created(account)

    [subject] = await _subjects(session, org_id=w.org_a.id, website_domain="fenmoor.example")
    assert subject.id == followed.id and subject.account_id == account.id
    assert subject.display_name == "Fenmoor Transport"
    assert (await svc.subject_for("accounts", account.id)).id == followed.id
    assert await ledger.month_spend(subject_id=followed.id) == {"exa": Decimal("0.40")}
    assert len((await session.execute(
        select(ResearchFact).where(ResearchFact.subject_id == followed.id)
    )).scalars().all()) == 1
    # Its research came with it, so the new account is not researched again.
    assert recorder.calls == []
    assert len(await _audits(session, "research.joined", followed.id)) == 1


async def test_an_account_of_the_same_name_joins_but_a_different_website_does_not(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    by_name = await svc.follow("Harlow Cold Store")
    other_site = await svc.follow("https://harlow-cold.example")
    other_site.normalized_name = "harlow cold chain"
    await session.flush()

    plain = await AccountService(session, exec_).create(
        AccountCreate(name="Harlow Cold Store", region_id=w.region_a1.id)
    )
    await svc.on_account_created(plain)
    assert (await svc.subject_for("accounts", plain.id)).id == by_name.id

    clash = await AccountService(session, exec_).create(
        AccountCreate(name="Harlow Cold Chain", region_id=w.region_a1.id,
                      website="https://harlow-chain.example")
    )
    await svc.on_account_created(clash)
    made = await svc.subject_for("accounts", clash.id)
    assert made.id != other_site.id and made.origin == "record"
    assert (await _subjects(session, id=other_site.id))[0].account_id is None


async def test_a_new_contact_with_that_linkedin_page_joins_the_followed_person(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    person = await svc.follow("https://www.linkedin.com/in/ola-fenn-4a1b9c")
    recorder.calls.clear()
    contact = await ContactService(session, exec_).create(
        account_id=w.account_a1.id, first_name="Ola", last_name="Fenn",
        email=f"ola.{uuid.uuid4().hex[:6]}@a1.example",
        linkedin_url="linkedin.com/in/ola-fenn-4a1b9c/",
    )
    await svc.on_contact_created(contact)

    [joined] = await _subjects(session, org_id=w.org_a.id, kind="person")
    assert joined.id == person.id and joined.contact_id == contact.id
    company = await svc.subject_for("accounts", w.account_a1.id)
    assert company is not None and joined.company_subject_id == company.id
    # The followed person already had a run queued; no second one.
    assert recorder.calls == []


async def test_add_as_an_account_joins_the_followed_company_and_skips_the_fresh_run(
    session, on, actor_for, recorder
):
    """R22: the quick-create carries no website, so the create trigger makes the
    account its own subject and queues a run; the join replaces that subject
    before the run starts — one subject, one paid run."""
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    followed = await svc.follow("https://fenmoor.example")
    await _researched(session, followed, money="0.40")
    account = await AccountService(session, exec_).create(
        AccountCreate(name="Fenmoor Transport Group", region_id=w.region_a1.id)
    )
    recorder.calls.clear()
    await svc.on_account_created(account)
    fresh = await svc.subject_for("accounts", account.id)
    assert fresh is not None and fresh.id != followed.id and len(recorder.calls) == 1
    [fresh_run] = await _runs(session, fresh.id)
    fresh_id = fresh.id

    out = await svc.join_subject(followed.id, "accounts", account.id)

    assert out["joined"] is True and out["reason"] is None
    assert (await svc.subject_for("accounts", account.id)).id == followed.id
    assert await _subjects(session, id=fresh_id) == []
    await session.refresh(fresh_run)
    assert fresh_run.status == "skipped"
    # It already holds a finished run: nothing new is queued.
    assert len(recorder.calls) == 1
    assert len(await _audits(session, "research.joined", followed.id)) == 1
    joined = (await _subjects(session, id=followed.id))[0]
    assert joined.account_id == account.id and joined.company_subject_id is None


async def test_add_as_a_contact_joins_the_followed_person_under_the_account(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    person = await svc.follow("https://www.linkedin.com/in/ola-fenn-4a1b9c")
    await _researched(session, person, money="0.10")
    contact = await ContactService(session, exec_).create(
        account_id=w.account_a1.id, first_name="Ola", last_name="Fenn",
        email=f"ola.{uuid.uuid4().hex[:6]}@a1.example",
    )
    await svc.on_contact_created(contact)
    fresh = await svc.subject_for("contacts", contact.id)
    assert fresh is not None and fresh.id != person.id
    [fresh_run] = await _runs(session, fresh.id)
    recorder.calls.clear()

    out = await svc.join_subject(person.id, "contacts", contact.id)

    assert out["joined"] is True
    joined = await svc.subject_for("contacts", contact.id)
    assert joined.id == person.id
    company = await svc.subject_for("accounts", w.account_a1.id)
    assert company is not None and joined.company_subject_id == company.id
    await session.refresh(fresh_run)
    assert fresh_run.status == "skipped"
    assert recorder.calls == []


async def test_a_join_that_does_not_fit_says_why_and_changes_nothing(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    company = await svc.follow("https://fenmoor.example")
    contact = await ContactService(session, exec_).create(
        account_id=w.account_a1.id, first_name="Kit", last_name="Moor",
        email=f"kit.{uuid.uuid4().hex[:6]}@a1.example",
    )
    wrong_kind = await svc.join_subject(company.id, "contacts", contact.id)
    assert wrong_kind["joined"] is False and "account" in wrong_kind["reason"]

    # The account already has research of its own that has run: the two stay apart.
    own = await svc.subject_for("accounts", w.account_a1.id, create=True)
    await _researched(session, own, money="0.20")
    taken = await svc.join_subject(company.id, "accounts", w.account_a1.id)
    assert taken["joined"] is False and taken["reason"]
    assert (await _subjects(session, id=company.id))[0].account_id is None
    assert (await svc.subject_for("accounts", w.account_a1.id)).id == own.id

    with pytest.raises(NotFound):
        await svc.join_subject(company.id, "accounts", uuid.uuid4())


async def test_the_join_route(session, on, actor_for, recorder):
    from src.routers import research as research_router

    w = await on()
    exec_ = actor_for(w.user_exec_a)
    followed = await ResearchService(session, exec_).follow("https://fenmoor.example")
    account = await AccountService(session, exec_).create(
        AccountCreate(name="Fenmoor Holdings", region_id=w.region_a1.id)
    )
    body = await research_router.join_subject(
        exec_, session, followed.id,
        research_router.JoinRequest(kind="accounts", record_id=account.id),
    )
    assert body["joined"] is True and body["subject"]["record"] == {
        "kind": "accounts", "id": str(account.id),
    }
    # Asking again (or after the create-time join already matched) is a yes.
    again = await research_router.join_subject(
        exec_, session, followed.id,
        research_router.JoinRequest(kind="accounts", record_id=account.id),
    )
    assert again["joined"] is True


async def test_a_hand_followed_competitor_joins_its_account_when_one_is_added(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    parent = await svc.subject_for("accounts", w.account_a1.id, create=True)
    rival = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Rival Freight",
        normalized_name="rival freight", website_domain="rival.example",
        origin="competitor", company_subject_id=parent.id,
    )
    session.add(rival)
    await session.flush()
    session.add(ResearchCompetitor(
        org_id=w.org_a.id, subject_id=parent.id, competitor_subject_id=rival.id,
        added_by="research",
    ))
    await session.flush()

    assert (await svc.follow("rival.example")).id == rival.id
    account = await AccountService(session, exec_).create(
        AccountCreate(name="Rival Freight", region_id=w.region_a1.id,
                      website="https://rival.example")
    )
    await svc.on_account_created(account)

    [one] = await _subjects(session, org_id=w.org_a.id, website_domain="rival.example")
    assert one.id == rival.id and one.account_id == account.id
    assert one.company_subject_id is None  # its own company now
    assert len(await _runs(session, rival.id)) == 1  # the follow's run; no second
    link = (await session.execute(
        select(ResearchCompetitor).where(ResearchCompetitor.competitor_subject_id == rival.id)
    )).scalar_one()
    assert link.subject_id == parent.id  # still that account's competitor


async def test_unfollowing_a_followed_account_takes_it_off_the_hand_watch(
    session, on, actor_for, recorder
):
    w = await on()
    svc = ResearchService(session, actor_for(w.user_rep_a1))
    subject = await svc.follow("A1 Inc")
    await svc.unfollow(subject.id)
    kept = (await _subjects(session, id=subject.id))[0]
    assert kept.watch is False and kept.account_id == w.account_a1.id


# ── lead conversion carries the lead's research (Ruling R11) ──


async def _approved_lead(session, w, actor, *, name, website=None):
    lead = await LeadService(session, actor).create(
        subject=f"Pallets {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w.org_a.id),
        region_id=w.region_a1.id, company_name=name, company_website=website,
        contact_first_name="Sam", contact_last_name="Reed",
        contact_email=f"sam.{uuid.uuid4().hex[:6]}@lead.example",
    )
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    return lead


async def _convert(session, w, actor, lead):
    return await OpportunityService(session, actor).convert_lead(
        lead_notes="Fixture notes for conversion.", lead_id=lead.id,
        name=f"Deal {uuid.uuid4().hex[:6]}",
        service_offering_id=(await _offering(session, w.org_a.id)).id, tcv_currency="USD",
    )


async def test_converting_a_lead_moves_its_research_onto_the_new_account_and_contact(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    name = f"Quayside Haulage {uuid.uuid4().hex[:6]}"
    lead = await _approved_lead(session, w, exec_, name=name, website="https://quayside.example")
    await svc.on_lead_created(lead)
    company = await svc.subject_for("leads", lead.id)
    person = await svc.subject_for("leads", lead.id, subject_kind="person")
    calls = len(recorder.calls)

    await _convert(session, w, exec_, lead)

    assert lead.account_id is not None and lead.primary_contact_id is not None
    [moved_company] = await _subjects(session, id=company.id)
    [moved_person] = await _subjects(session, id=person.id)
    assert moved_company.account_id == lead.account_id and moved_company.lead_id is None
    assert moved_person.contact_id == lead.primary_contact_id and moved_person.lead_id is None
    assert moved_person.company_subject_id == company.id
    assert (await svc.subject_for("accounts", lead.account_id)).id == company.id
    assert (await svc.subject_for("contacts", lead.primary_contact_id)).id == person.id
    assert len(await _subjects(session, org_id=w.org_a.id, website_domain="quayside.example")) == 1
    assert len(recorder.calls) == calls  # nothing researched twice
    assert len(await _audits(session, "research.joined", company.id)) == 1


async def test_converting_onto_an_account_with_its_own_research_keeps_the_accounts(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    name = f"Dockline Freight {uuid.uuid4().hex[:6]}"
    account = await AccountService(session, exec_).create(
        AccountCreate(name=name, region_id=w.region_a1.id)
    )
    account_subject = await svc.subject_for("accounts", account.id, create=True)
    lead = await _approved_lead(session, w, exec_, name=name)
    await svc.on_lead_created(lead)
    lead_company = await svc.subject_for("leads", lead.id)
    person = await svc.subject_for("leads", lead.id, subject_kind="person")

    await _convert(session, w, exec_, lead)

    assert lead.account_id == account.id  # attached by the dedup check
    [left] = await _subjects(session, id=lead_company.id)
    assert left.account_id is None and left.lead_id == lead.id  # goes with the lead
    assert (await svc.subject_for("accounts", account.id)).id == account_subject.id
    [moved_person] = await _subjects(session, id=person.id)
    assert moved_person.company_subject_id == account_subject.id
    assert moved_person.contact_id == lead.primary_contact_id
    # A hand-watched lead-keyed company left behind by conversion is not watched.
    left.watch = True
    await session.flush()
    assert left.id not in await _ids(session, exec_)


async def test_a_failing_research_join_never_fails_the_conversion(
    session, on, actor_for, recorder, monkeypatch
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    lead = await _approved_lead(session, w, exec_, name=f"Brittle Co {uuid.uuid4().hex[:6]}")

    async def _boom(self, *_a, **_k):
        raise RuntimeError("research is down")

    monkeypatch.setattr(ResearchService, "on_lead_converted", _boom)
    opp = await _convert(session, w, exec_, lead)
    assert opp.originating_lead_id == lead.id and lead.status == LeadStatus.CONVERTED


# ── the watchlist ──


async def _ids(session, actor) -> set[uuid.UUID]:
    return {s.id for s in await ResearchWatchService(session, actor).watchlist()}


async def test_the_watchlist_holds_open_pipeline_companies_and_not_closed_ones(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    await _opportunity(session, exec_, w, w.account_a1)
    open_deal = await svc.subject_for("accounts", w.account_a1.id, create=True)
    await _opportunity(session, exec_, w, w.account_a2, closed=True)
    closed_deal = await svc.subject_for("accounts", w.account_a2.id, create=True)

    lead_account = await AccountService(session, exec_).create(
        AccountCreate(name=f"Lead Only {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    await LeadService(session, exec_).create(
        subject="Open on account", source_channel=await _channel(session, w.org_a.id),
        region_id=w.region_a1.id, account_id=lead_account.id,
    )
    open_lead_account = await svc.subject_for("accounts", lead_account.id, create=True)

    async def _lead_company(name, status=None):
        lead = await LeadService(session, exec_).create(
            subject=name, source_channel=await _channel(session, w.org_a.id),
            region_id=w.region_a1.id, company_name=name,
        )
        if status is not None:
            lead.status = status
            await session.flush()
        return await svc.subject_for("leads", lead.id, create=True)

    open_lead = await _lead_company(f"Open Lead {uuid.uuid4().hex[:6]}")
    dead_lead = await _lead_company(f"Dead Lead {uuid.uuid4().hex[:6]}", LeadStatus.DISQUALIFIED)
    idle = await AccountService(session, exec_).create(
        AccountCreate(name=f"Idle {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    idle_subject = await svc.subject_for("accounts", idle.id, create=True)
    followed = await svc.follow("https://followed-by-hand.example")

    watched = await _ids(session, exec_)
    assert {open_deal.id, open_lead_account.id, open_lead.id, followed.id} <= watched
    assert closed_deal.id not in watched
    assert dead_lead.id not in watched
    assert idle_subject.id not in watched


async def test_a_followed_person_is_never_on_the_watchlist(session, on, actor_for, recorder):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    await _opportunity(session, exec_, w, w.account_a1)
    contact = await ContactService(session, exec_).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@a1.example",
    )
    contact_person = await svc.subject_for("contacts", contact.id, create=True)
    followed_person = await svc.follow("https://www.linkedin.com/in/ola-fenn")
    assert followed_person.watch is True

    watched = await ResearchWatchService(session, exec_).watchlist()
    assert watched and all(s.kind == "company" for s in watched)
    assert {contact_person.id, followed_person.id}.isdisjoint({s.id for s in watched})


async def test_competitors_are_watched_only_when_the_flag_is_on(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    await _opportunity(session, exec_, w, w.account_a1)
    parent = await svc.subject_for("accounts", w.account_a1.id, create=True)
    idle = await svc.subject_for("accounts", w.account_a2.id, create=True)  # nothing open

    def _rival(name, of, removed=False):
        rival = ResearchSubject(
            org_id=w.org_a.id, kind="company", display_name=name,
            normalized_name=name.lower(), origin="competitor", company_subject_id=of.id,
        )
        session.add(rival)
        return rival, removed

    rivals = [_rival("Rival One", parent), _rival("Rival Gone", parent, True),
              _rival("Idle Rival", idle)]
    await session.flush()
    for (rival, removed), of in zip(rivals, (parent, parent, idle), strict=True):
        session.add(ResearchCompetitor(
            org_id=w.org_a.id, subject_id=of.id, competitor_subject_id=rival.id,
            added_by="research", removed_by_user=removed,
        ))
    await session.flush()
    one, gone, idle_rival = (r for r, _ in rivals)

    assert one.id not in await _ids(session, exec_)

    updated = await svc.set_follow_competitors(parent.id, True)
    assert updated.follow_competitors is True
    await svc.set_follow_competitors(idle.id, True)
    watched = await _ids(session, exec_)
    assert one.id in watched
    assert gone.id not in watched  # a competitor the user removed stays removed
    assert idle_rival.id not in watched  # its company is not watched
    assert len(await _audits(session, "research.follow_competitors_changed", parent.id)) == 1

    await svc.set_follow_competitors(parent.id, False)
    assert one.id not in await _ids(session, exec_)

    person = await svc.follow("https://www.linkedin.com/in/ola-fenn")
    with pytest.raises(Validation):
        await svc.set_follow_competitors(person.id, True)


# ── tenancy and the switch ──


async def test_a_cross_org_subject_is_invisible(session, on, actor_for, recorder):
    w = await on()
    a_subject = await ResearchService(session, actor_for(w.user_rep_a1)).follow(
        "https://fenmoor.example"
    )
    b_admin = User(
        org_id=w.org_b.id, email=f"admin-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Admin", last_name="B", role=UserRole.ORG_ADMIN, region_id=w.region_b1.id,
    )
    session.add(b_admin)
    await session.flush()
    b = actor_for(b_admin)
    await OrgSettingsService(session, b).update_settings({"research_enabled": True})
    b_svc = ResearchService(session, b)

    with pytest.raises(NotFound):
        await b_svc.set_follow_competitors(a_subject.id, True)
    with pytest.raises(NotFound):
        await b_svc.unfollow(a_subject.id)
    b_subject = await b_svc.follow("fenmoor.example")
    assert b_subject.id != a_subject.id and b_subject.org_id == w.org_b.id
    assert a_subject.id not in await _ids(session, b)
    assert b_subject.id not in await _ids(session, actor_for(w.user_exec_a))


async def test_the_switch_off_hides_follow(session, seeded_world, actor_for, recorder):
    w = seeded_world
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    watched = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Kept", normalized_name="kept",
        origin="followed", watch=True,
    )
    session.add(watched)
    await session.flush()

    with pytest.raises(NotFound):
        await svc.follow("https://fenmoor.example")
    with pytest.raises(NotFound):
        await svc.set_follow_competitors(watched.id, True)
    assert await ResearchWatchService(session, exec_).watchlist() == []
    assert await _subjects(session, org_id=w.org_a.id, website_domain="fenmoor.example") == []
    assert recorder.calls == []


async def test_the_follow_routes(session, on, actor_for, recorder):
    from src.routers import research as research_router

    w = await on()
    rep = actor_for(w.user_rep_a1)
    body = await research_router.follow(
        rep, session, research_router.FollowRequest(query="https://fenmoor.example")
    )
    assert body["kind"] == "company" and body["origin"] == "followed"
    assert body["website_domain"] == "fenmoor.example" and body["record"] is None
    patched = await research_router.patch_subject(
        rep, session, uuid.UUID(body["id"]),
        research_router.SubjectPatch(follow_competitors=True),
    )
    assert patched["follow_competitors"] is True


# ── the sweep (Task 19) ──

_SINCE = datetime(2026, 10, 1, tzinfo=UTC)
_FEED = "https://newsroom.a1.example/feed.xml"
_FCA = "https://www.fca.org.uk/news/rss.xml"
_FILINGS = "https://www.sec.gov/Archives/edgar/data/1018724"


def _sweep_world(name: str):
    """A newsroom entry also found by the news search (one story, two services),
    a second news page, an old feed entry, and two filings (one in the table)."""
    rail_text = f"{name} has won a five-year rail contract with Network North."
    rail_url = "https://newsroom.a1.example/news/rail"
    other_url = "https://tradepress.example/a1-new-depot"
    other_text = f"{name} is opening a depot in Leeds next spring."
    feed = [
        page(rail_url, "Rail contract", rail_text, date(2026, 10, 20), service="newsroom_feed"),
        page("https://newsroom.a1.example/news/old", "Old news",
             f"{name} old announcement.", date(2026, 8, 1), service="newsroom_feed"),
    ]
    news = [
        page(rail_url, "Rail contract", rail_text, date(2026, 10, 20)),
        page(other_url, "New depot", other_text, date(2026, 10, 22)),
    ]
    filings = [
        page(f"{_FILINGS}/000101872426000041/a8k.htm", "form 8-K filed 2026-10-05",
             "2026-10-05: filed form 8-K. Current report. Items 1.01,9.01.", date(2026, 10, 5),
             service="sec", form="8-K"),
        page(f"{_FILINGS}/000101872426000042/b8k.htm", "form 8-K filed 2026-10-06",
             "2026-10-06: filed form 8-K. Current report. Items 5.07.", date(2026, 10, 6),
             service="sec", form="8-K"),
    ]
    payload = {"items": [
        {"headline": f"{name} wins a rail contract", "summary": "Five years with Network North.",
         "kind": "contract", "tone": "good", "source_url": rail_url, "quote": rail_text,
         "published_at": "2026-10-20"},
        {"headline": f"{name} opens a Leeds depot", "summary": "Opening next spring.",
         "kind": "operations", "tone": "good", "source_url": other_url, "quote": other_text,
         "published_at": "2026-10-22"},
    ]}
    return feed, news, filings, payload, rail_url


async def _watched(session, actor, account, **fields):
    subject = await ResearchService(session, actor).subject_for(
        "accounts", account.id, create=True
    )
    for k, v in fields.items():
        setattr(subject, k, v)
    await session.flush()
    return subject


async def _items(session, subject_id):
    from src.models.research import ResearchItem

    return (
        await session.execute(
            select(ResearchItem).where(ResearchItem.subject_id == subject_id)
            .execution_options(populate_existing=True)
        )
    ).scalars().all()


async def test_a_sweep_adds_only_new_items_and_merges_duplicates_across_services(
    session, on, actor_for, recorder
):
    from src.models.agent_decision import AgentDecision
    from src.models.research import ResearchCost

    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(
        session, exec_, w.account_a1, newsroom_feed_url=_FEED,
        company_number="1018724", registry="sec",
    )
    feed, news, filings, payload, rail_url = _sweep_world(name)
    sources = FakeSources({}, competitor_pages={name: news}, feeds={_FEED: feed},
                          filings={"1018724": filings})
    llm = StubLLM(payload)
    watch = ResearchWatchService(session, exec_)

    assert await watch.sweep_subject(subject, sources=sources, llm=llm, since=_SINCE) == 3

    items = await _items(session, subject.id)
    assert len(items) == 3  # rail (feed + news), the depot, the 8-K agreement
    [rail] = [i for i in items if i.source_url == rail_url]
    assert rail.source_count == 2
    assert {rail.service, *(s["service"] for s in rail.extra_sources)} == {"newsroom_feed", "exa"}
    [agreement] = [i for i in items if i.service == "sec"]  # the 5.07 8-K is skipped
    assert agreement.headline == "Material agreement entered into"
    assert agreement.kind == "contract"
    # Only what is new: the search starts at `since`, the old entry never reaches the model.
    [query] = sources.searches()
    assert query == f'"{name}"'
    [(_, _, kw)] = [c for c in sources.calls if c[0] == "search"]
    assert kw["start_published"] == _SINCE.date() and kw["category"] == "news"
    assert "old announcement" not in llm.prompts[0]
    assert f'<untrusted-content source="{rail_url}">' in llm.prompts[0]  # pages are fenced

    [run] = await _runs(session, subject.id)
    assert run.trigger == "watch" and run.status == "done"
    assert run.prompt_version == "researcher.items.v4"
    decision = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.id == run.agent_decision_id)
        )
    ).scalar_one()
    assert decision.agent_id == "researcher.items"
    assert decision.prompt_version == "researcher.items.v4" and decision.input_hash
    costs = (
        await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id))
    ).scalars().all()
    assert {c.service for c in costs} >= {"exa", "claude", "sec"}
    assert subject.last_sweep_at is not None

    # The same sources again: nothing new, no second row, no second read.
    again = await watch.sweep_subject(subject, sources=sources, llm=llm, since=_SINCE)
    assert again == 0
    items = await _items(session, subject.id)
    assert len(items) == 3
    assert [i.source_count for i in items if i.source_url == rail_url] == [2]
    assert len(llm.prompts) == 1


async def _restated_sweep(session, on, actor_for, same_as):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, rail_url = _sweep_world(name)
    watch = ResearchWatchService(session, exec_)
    await watch.sweep_subject(
        subject, sources=FakeSources({}, competitor_pages={name: news}, feeds={_FEED: feed}),
        llm=StubLLM(payload), since=_SINCE,
    )
    [rail] = [i for i in await _items(session, subject.id) if i.source_url == rail_url]
    rail_text = f"{name} has won a five-year rail contract with Network North."
    fresh_url = "https://tradepress.example/a1-network-north-win"
    restated = page(fresh_url, "Network North win", rail_text, date(2026, 10, 25))
    llm = StubLLM({"items": [{
        "headline": f"{name} lands Network North rail work", "summary": "Five years.",
        "kind": "contract", "tone": "good", "source_url": fresh_url, "quote": rail_text,
        "published_at": "2026-10-25", "same_as": same_as(rail),
    }]})
    added = await watch.sweep_subject(
        subject, sources=FakeSources({}, competitor_pages={name: [restated]}),
        llm=llm, since=_SINCE,
    )
    return rail, added, llm, await _items(session, subject.id)


async def test_a_sweep_merges_a_restated_story_named_by_same_as(
    session, on, actor_for, recorder
):
    rail, added, llm, items = await _restated_sweep(
        session, on, actor_for, lambda r: r.fingerprint
    )
    assert added == 0 and len(items) == 2
    assert "News already held" in llm.prompts[0] and rail.fingerprint in llm.prompts[0]
    [merged] = [i for i in items if i.fingerprint == rail.fingerprint]
    assert merged.source_count == 3  # feed + news + the restated page


async def test_a_sweep_same_as_naming_no_held_story_is_a_new_item(
    session, on, actor_for, recorder
):
    _, added, _, items = await _restated_sweep(session, on, actor_for, lambda r: "0" * 64)
    assert added == 1 and len(items) == 3


async def test_a_sweep_drops_a_company_item_of_the_person_kind_post(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, rail_url = _sweep_world(name)
    # The depot opening comes back as a "post": dropped, never remapped.
    payload["items"][1] = {**payload["items"][1], "kind": "post"}
    sources = FakeSources({}, competitor_pages={name: news}, feeds={_FEED: feed})
    watch = ResearchWatchService(session, exec_)

    await watch.sweep_subject(subject, sources=sources, llm=StubLLM(payload), since=_SINCE)

    items = await _items(session, subject.id)
    assert [i.source_url for i in items] == [rail_url]
    assert all(i.kind != "post" for i in items)


async def test_a_sweep_keeps_one_item_per_page(session, on, actor_for, recorder):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, rail_url = _sweep_world(name)
    rail = payload["items"][0]
    payload["items"].append({**rail, "headline": f"{name} signs a five-year rail deal"})
    sources = FakeSources({}, competitor_pages={name: news}, feeds={_FEED: feed})
    watch = ResearchWatchService(session, exec_)

    await watch.sweep_subject(subject, sources=sources, llm=StubLLM(payload), since=_SINCE)

    items = await _items(session, subject.id)
    assert len(items) == 2  # the rail story once (feed + news), and the depot
    [held] = [i for i in items if i.source_url == rail_url]
    assert held.headline == rail["headline"] and held.source_count == 2


async def test_a_page_already_held_from_another_service_adds_a_source_not_an_item(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, rail_url = _sweep_world(name)
    watch = ResearchWatchService(session, exec_)
    # The feed brings the rail story first...
    await watch.sweep_subject(
        subject, sources=FakeSources({}, feeds={_FEED: feed[:1]}, services=()),
        llm=StubLLM(payload), since=_SINCE,
    )
    # ...the news search brings the same page a day later: no model call.
    llm = StubLLM({"items": [{**payload["items"][0], "headline": "A different headline"}]})
    added = await watch.sweep_subject(
        subject, sources=FakeSources({}, competitor_pages={name: news[:1]}),
        llm=llm, since=_SINCE,
    )
    assert added == 0 and llm.prompts == []
    [rail] = await _items(session, subject.id)
    assert rail.source_url == rail_url and rail.source_count == 2


async def test_filings_never_call_the_model(session, on, actor_for, recorder):
    from src.models.research import ResearchCost

    w = await on()
    exec_ = actor_for(w.user_exec_a)
    current = await _watched(session, exec_, w.account_a1, company_number="1018724",
                             registry="sec")
    annual_filer = await _watched(session, exec_, w.account_a2, company_number="320193",
                                  registry="sec")
    _, _, filings, _, _ = _sweep_world(w.account_a1.name)
    ten_k = page("https://www.sec.gov/Archives/edgar/data/320193/1/a.htm", "form 10-K",
                 "2026-10-30: filed form 10-K.", date(2026, 10, 30), service="sec", form="10-K")
    sources = FakeSources({}, filings={"1018724": filings, "320193": [ten_k]}, services=())
    llm = StubLLM({"items": []})
    watch = ResearchWatchService(session, exec_)

    assert await watch.sweep_subject(current, sources=sources, llm=llm, since=_SINCE) == 1
    assert await watch.sweep_subject(annual_filer, sources=sources, llm=llm, since=_SINCE) == 1
    assert llm.prompts == []
    [agreement] = await _items(session, current.id)  # 1.01 kept, 5.07 skipped
    assert agreement.headline == "Material agreement entered into"
    assert agreement.kind == "contract"
    [annual] = await _items(session, annual_filer.id)
    assert annual.headline == "Annual accounts filed" and annual.service == "sec"
    assert annual.kind == "results"
    for subject in (current, annual_filer):
        [run] = await _runs(session, subject.id)
        assert run.status == "done" and run.agent_decision_id is None
        costs = (
            await session.execute(select(ResearchCost).where(ResearchCost.run_id == run.id))
        ).scalars().all()
        assert sum(c.amount_usd for c in costs) == 0
        assert all(c.service != "claude" for c in costs)


async def test_a_sweep_on_a_person_is_refused(session, on, actor_for, recorder):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    person = await ResearchService(session, exec_).follow("https://www.linkedin.com/in/ola-fenn")
    sources = FakeSources({})
    with pytest.raises(Validation, match="People are never swept."):
        await ResearchWatchService(session, exec_).sweep_subject(
            person, sources=sources, llm=StubLLM({}), since=_SINCE
        )
    assert sources.calls == []


async def test_a_capped_subject_is_not_searched(session, on, actor_for, recorder):
    w = await on(research_subject_cap_usd_month=1)
    exec_ = actor_for(w.user_exec_a)
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED,
                             company_number="1018724", registry="sec")
    run, lines = await _researched(session, subject, money="2")
    await ResearchLedgerService(session, exec_).record_costs(run, lines)
    feed, news, filings, payload, _ = _sweep_world(w.account_a1.name)
    sources = FakeSources({}, competitor_pages={w.account_a1.name: news},
                          feeds={_FEED: feed}, filings={"1018724": filings})
    llm = StubLLM(payload)

    added = await ResearchWatchService(session, exec_).sweep_subject(
        subject, sources=sources, llm=llm, since=_SINCE
    )
    assert sources.searches() == [] and llm.prompts == []
    assert added == 1  # the free filing is still kept
    sweep = [r for r in await _runs(session, subject.id) if r.trigger == "watch"]
    assert [r.status for r in sweep] == ["capped"] and sweep[0].note
    assert subject.last_sweep_at is None  # the news is looked at next time


async def test_a_regulator_entry_naming_the_company_becomes_a_compliance_item_and_others_are_ignored(  # noqa: E501
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    w.account_a1.country = "United Kingdom"
    w.account_a2.country = "United Kingdom"
    await session.flush()
    subject = await _watched(session, exec_, w.account_a1)
    other_subject = await _watched(session, exec_, w.account_a2)
    fine_text = f"The FCA has fined {name} for failings in its complaint handling."
    fine_url = "https://www.fca.org.uk/news/press-releases/fca-fines-a1"
    fca = [
        page(fine_url, f"FCA fines {name}", fine_text, date(2026, 10, 15),
             service="newsroom_feed"),
        page("https://www.fca.org.uk/news/press-releases/someone-else", "FCA warns Blue Moor",
             "The FCA has warned Blue Moor Capital about cold calling.", date(2026, 10, 16),
             service="newsroom_feed"),
    ]
    sources = FakeSources({}, feeds={_FCA: fca}, services=())
    llm = StubLLM({"items": [
        {"headline": f"FCA fines {name}", "summary": "Complaint handling failings.",
         "kind": "compliance", "tone": "watch", "source_url": fine_url, "quote": fine_text,
         "published_at": "2026-10-15"},
    ]})
    watch = ResearchWatchService(session, exec_)
    cache: dict = {}

    assert await watch.sweep_subject(
        subject, sources=sources, llm=llm, since=_SINCE, feed_cache=cache
    ) == 1
    [item] = await _items(session, subject.id)
    assert item.kind == "compliance" and item.service == "regulator_feed"
    assert "Blue Moor" not in llm.prompts[0]
    # The second company's sweep reuses the task's read of the feed.
    await watch.sweep_subject(other_subject, sources=sources, llm=llm, since=_SINCE,
                              feed_cache=cache)
    assert [c[1] for c in sources.calls if c[0] == "feed"] == [_FCA]
    assert await _items(session, other_subject.id) == []

    # No regulator feed for the country: nothing is read, never a substitute.
    w.account_a1.country = "France"
    await session.flush()
    fresh = FakeSources({}, feeds={_FCA: fca}, services=())
    await watch.sweep_subject(subject, sources=fresh, llm=llm, since=_SINCE)
    assert [c for c in fresh.calls if c[0] == "feed"] == []


async def test_a_source_down_fails_the_sweep_and_writes_nothing(session, on, actor_for, recorder):
    from src.core.exceptions import DegradedMode

    w = await on()
    exec_ = actor_for(w.user_exec_a)
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    down = DegradedMode("The feed at newsroom.a1.example returned 503.")
    sources = FakeSources({}, fail_with=down)
    added = await ResearchWatchService(session, exec_).sweep_subject(
        subject, sources=sources, llm=StubLLM({}), since=_SINCE
    )
    assert added == 0 and await _items(session, subject.id) == []
    [run] = await _runs(session, subject.id)
    assert run.status == "failed" and "503" in run.note
    assert subject.last_sweep_at is None


async def test_a_tracked_feed_link_and_the_clean_search_url_are_one_item(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, rail_url = _sweep_world(name)
    tracked = replace(feed[0], url=rail_url + "?utm_source=rss&utm_medium=feed#top")
    sources = FakeSources({}, competitor_pages={name: news[:1]}, feeds={_FEED: [tracked]})
    llm = StubLLM({"items": payload["items"][:1]})

    added = await ResearchWatchService(session, exec_).sweep_subject(
        subject, sources=sources, llm=llm, since=_SINCE
    )
    assert added == 1
    [rail] = await _items(session, subject.id)
    assert rail.source_count == 2
    assert {rail.service, *(s["service"] for s in rail.extra_sources)} == {"newsroom_feed", "exa"}
    assert llm.prompts[0].count("Page url:") == 1  # read once


async def test_a_filing_found_again_by_the_search_is_one_item(session, on, actor_for, recorder):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, company_number="1018724",
                             registry="sec")
    _, _, filings, _, _ = _sweep_world(name)
    agreement = filings[0]
    same_page = replace(agreement, service="exa", form=None)
    llm = StubLLM({"items": [
        {"headline": "A guessed headline", "summary": "s", "kind": "contract", "tone": "mixed",
         "source_url": agreement.url, "quote": agreement.text, "published_at": "2026-10-05"},
    ]})
    watch = ResearchWatchService(session, exec_)

    # In the same sweep: the search's copy of the filing is a second source.
    sources = FakeSources({}, competitor_pages={name: [same_page]},
                          filings={"1018724": [agreement]})
    assert await watch.sweep_subject(subject, sources=sources, llm=llm, since=_SINCE) == 1
    [item] = await _items(session, subject.id)
    assert item.headline == "Material agreement entered into" and item.source_count == 2
    assert llm.prompts == []

    # The other way round: a page the search brought first, filed later.
    other = await _watched(session, exec_, w.account_a2, company_number="1018724",
                           registry="sec")
    await watch.sweep_subject(other, sources=FakeSources({}, competitor_pages={
        w.account_a2.name: [same_page]}), llm=llm, since=_SINCE)
    [first] = await _items(session, other.id)
    assert first.service == "exa"
    added = await watch.sweep_subject(
        other, sources=FakeSources({}, filings={"1018724": [agreement]}, services=()),
        llm=llm, since=_SINCE,
    )
    assert added == 0
    [only] = await _items(session, other.id)
    assert only.source_count == 2


async def test_a_late_failure_writes_no_item_and_no_decision_but_keeps_the_costs(
    session, on, actor_for, recorder, monkeypatch
):
    from src.models.agent_decision import AgentDecision
    from src.models.research import ResearchCost

    w = await on()
    exec_ = actor_for(w.user_exec_a)
    name = w.account_a1.name
    subject = await _watched(session, exec_, w.account_a1, newsroom_feed_url=_FEED)
    feed, news, _, payload, _ = _sweep_world(name)
    watch = ResearchWatchService(session, exec_)

    async def boom(*a, **k):
        raise RuntimeError("decision store unavailable")

    monkeypatch.setattr(watch, "_decide", boom)
    added = await watch.sweep_subject(
        subject, sources=FakeSources({}, competitor_pages={name: news}, feeds={_FEED: feed}),
        llm=StubLLM(payload), since=_SINCE,
    )
    assert added == 0 and await _items(session, subject.id) == []
    run = (await session.execute(
        select(ResearchRun).where(ResearchRun.subject_id == subject.id)
        .execution_options(populate_existing=True)
    )).scalar_one()
    assert run.status == "failed" and "decision store unavailable" in run.note
    assert (await session.execute(
        select(AgentDecision).where(AgentDecision.linked_entity_id == subject.id)
    )).scalars().all() == []
    costs = (await session.execute(
        select(ResearchCost).where(ResearchCost.run_id == run.id)
    )).scalars().all()
    assert {c.service for c in costs} >= {"exa", "claude"}


# ── the watch task: the fleet half, run directly on the shared test session ──


class _Unit:
    """One unit of work of the task on the shared test session: a savepoint, so
    commit() keeps the unit's writes and rollback() discards exactly them."""

    def __init__(self, session):
        self._session = session
        self._tx = None

    async def start(self):
        self._tx = await self._session.begin_nested()

    async def commit(self):
        await self._tx.commit()

    async def rollback(self):
        if self._tx.is_active:
            await self._tx.rollback()

    async def release(self):
        if self._tx.is_active:
            await self._tx.commit()

    def __getattr__(self, name):
        return getattr(self._session, name)


def _patch_watch_task(monkeypatch, session, actor, org_ids, sources=None, llm=None):
    import contextlib

    from src.jobs import tasks
    from src.services import llm_resolver

    @contextlib.asynccontextmanager
    async def _same_session():
        unit = _Unit(session)
        await unit.start()
        try:
            yield unit
        finally:
            await unit.release()

    async def _actor(_s, _org):
        return actor

    async def _orgs(_s):
        return list(org_ids)

    async def _sources(_s, _org):
        return sources

    async def _llm(*_a, **_k):
        return llm

    monkeypatch.setattr(tasks, "get_session_factory", lambda: _same_session)
    monkeypatch.setattr(tasks, "_system_actor", _actor)
    monkeypatch.setattr(tasks, "active_org_ids", _orgs)
    monkeypatch.setattr("src.integrations.research_sources.live_sources_for_org", _sources)
    monkeypatch.setattr(llm_resolver, "resolve_llm_client", _llm)
    return tasks


async def test_the_sweep_skips_orgs_with_the_switch_off(
    session, seeded_world, actor_for, monkeypatch
):
    w = seeded_world
    exec_ = actor_for(w.user_exec_a)
    await _watched(session, exec_, w.account_a1, watch=True)  # researched while it was on
    swept = []

    async def spy(self, subject, **kw):
        swept.append(subject.id)
        return 0

    monkeypatch.setattr(ResearchWatchService, "sweep_subject", spy)
    tasks = _patch_watch_task(monkeypatch, session, exec_, [w.org_a.id])
    out = await tasks._research_watch_all_orgs()
    assert swept == [] and out["orgs"] == 0 and out["subjects"] == 0


async def test_one_failing_subject_does_not_stop_the_others(
    session, on, actor_for, monkeypatch
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    first = await _watched(session, exec_, w.account_a1, watch=True)
    second = await _watched(session, exec_, w.account_a2, watch=True)
    seen = []
    wrote = {}

    async def spy(self, subject, **kw):
        seen.append((subject.id, kw["since"], kw["feed_cache"]))
        wrote[subject.id] = await _channel(self.session, subject.org_id)  # a partial write
        if subject.id == first.id:
            raise RuntimeError("source fell over")
        return 3

    monkeypatch.setattr(ResearchWatchService, "sweep_subject", spy)
    tasks = _patch_watch_task(monkeypatch, session, exec_, [w.org_a.id])
    out = await tasks._research_watch_all_orgs()
    assert {sid for sid, _, _ in seen} == {first.id, second.id}
    assert len({id(c) for _, _, c in seen}) == 1  # one feed cache for the whole run
    codes = set((await session.execute(select(LeadSource.code))).scalars().all())
    assert wrote[first.id] not in codes  # the failing subject's partial write is discarded
    assert wrote[second.id] in codes  # the next subject's work is kept
    assert out["failed"] == 1 and out["subjects"] == 1 and out["items"] == 3


async def test_each_company_is_swept_with_sources_built_in_its_own_session(
    session, on, actor_for, monkeypatch
):
    """The sources (and the model client) write through the session they were
    built with — the circuit breaker's integration_health row. Built once per
    org in a session that had already closed, every Exa call reopened that dead
    session's transaction, nothing committed it, and its lock on the Exa health
    row stopped every research run in the org (2026-12-04). Each company's
    sweep must get sources made in the session that is committed for it."""
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    first = await _watched(session, exec_, w.account_a1, watch=True)
    second = await _watched(session, exec_, w.account_a2, watch=True)
    built_in: list = []
    swept_in: dict = {}

    tasks = _patch_watch_task(monkeypatch, session, exec_, [w.org_a.id])

    async def _sources(s, _org):
        built_in.append(s)
        return object()

    async def spy(self, subject, **kw):
        swept_in[subject.id] = self.session
        return 0

    monkeypatch.setattr("src.integrations.research_sources.live_sources_for_org", _sources)
    monkeypatch.setattr(ResearchWatchService, "sweep_subject", spy)
    await tasks._research_watch_all_orgs()
    assert set(swept_in) == {first.id, second.id}
    # One set of sources per company, each built in that company's session.
    assert len(built_in) == 2
    assert set(map(id, built_in)) == {id(s) for s in swept_in.values()}


async def test_no_person_is_ever_swept_by_the_task(
    session, on, actor_for, recorder, monkeypatch
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    company = await _watched(session, exec_, w.account_a1, watch=True)
    person = await ResearchService(session, exec_).follow(
        "https://www.linkedin.com/in/ola-fenn-4a1b9c/"
    )
    assert person.kind == "person"
    swept = []

    async def spy(self, subject, **kw):
        swept.append(subject.id)
        return 0

    monkeypatch.setattr(ResearchWatchService, "sweep_subject", spy)
    tasks = _patch_watch_task(monkeypatch, session, exec_, [w.org_a.id])
    await tasks._research_watch_all_orgs()
    assert swept == [company.id] and person.id not in swept


# ── the Following feed and tables (Task 22) ──


async def _seed_items(session, subject, count, *, prefix="Story"):
    from src.models.research import ResearchItem

    run = ResearchRun(
        org_id=subject.org_id, subject_id=subject.id, subject_kind=subject.kind,
        subject_label=subject.display_name, trigger="watch", status="done",
        prompt_version="t", model_name="t",
    )
    session.add(run)
    await session.flush()
    for n in range(count):
        session.add(ResearchItem(
            org_id=subject.org_id, subject_id=subject.id, run_id=run.id,
            fingerprint=f"{prefix}-{subject.id}-{n}", headline=f"{prefix} {n}", summary="s",
            kind="contract", tone="good", material=True, source_title="t",
            source_url=f"https://x.example/{prefix}/{subject.id}/{n}", quote="q",
            published_at=date(2026, 10, 1) + timedelta(days=n % 28),
            retrieved_at=datetime.now(UTC), service="exa",
        ))
    await session.flush()


async def test_the_feed_paginates_on_the_server_and_caps_the_page_size(
    session, on, actor_for, recorder
):
    w = await on()
    rep = actor_for(w.user_rep_a1)
    followed = await ResearchService(session, rep).follow("https://fenmoor.example")
    await _seed_items(session, followed, 60)
    feed = ResearchWatchService(session, rep)
    first = await feed.feed(page=1, page_size=500)
    assert first["page_size"] == 50 and len(first["items"]) == 50 and first["total"] == 60
    second = await feed.feed(page=2, page_size=500)
    assert len(second["items"]) == 10
    assert {i["id"] for i in first["items"]}.isdisjoint({i["id"] for i in second["items"]})
    row = first["items"][0]
    assert row["service"] == "exa" and "confirmation_label" in row
    assert row["subject"]["in_staffmind"] == "followed_only" and row["subject"]["name"]
    dates = [i["source"]["published_at"] for i in first["items"]]
    assert dates == sorted(dates, reverse=True)
    with pytest.raises(Validation):
        await feed.feed(filter="nonsense")


async def test_the_competitors_filter_returns_only_competitor_items(
    session, on, actor_for, recorder
):
    w = await on()
    rep = actor_for(w.user_rep_a1)
    parent = await ResearchService(session, rep).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    rival = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Rival One", normalized_name="rival one",
        origin="competitor", company_subject_id=parent.id,
    )
    session.add(rival)
    await session.flush()
    session.add(ResearchCompetitor(
        org_id=w.org_a.id, subject_id=parent.id, competitor_subject_id=rival.id,
        added_by="research",
    ))
    await session.flush()
    await _seed_items(session, parent, 2, prefix="Own")
    await _seed_items(session, rival, 3, prefix="Rival")
    feed = ResearchWatchService(session, rep)
    got = await feed.feed(filter="competitors")
    assert got["total"] == 3
    assert {i["subject"]["in_staffmind"] for i in got["items"]} == {"competitor"}
    assert {i["subject"]["competitor_of"] for i in got["items"]} == {parent.display_name}
    assert (await feed.feed(filter="all"))["total"] == 5
    assert (await feed.feed(filter="companies"))["total"] == 2


async def test_the_feed_leaves_out_subjects_the_actor_cannot_open(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    pre_sales_a2 = actor_for(w.user_pre_sales_a2)
    own = await ResearchService(session, exec_).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    await _seed_items(session, own, 2)
    assert (await ResearchWatchService(session, exec_).feed())["total"] == 2
    # a pre-sales user in the other region cannot open that account
    assert (await ResearchWatchService(session, pre_sales_a2).feed())["total"] == 0


async def test_a_companies_row_for_a_rep_has_no_spent_key(session, on, actor_for, recorder):
    w = await on()
    rep, exec_ = actor_for(w.user_rep_a1), actor_for(w.user_exec_a)
    followed = await ResearchService(session, rep).follow("https://fenmoor.example")
    run, lines = await _researched(session, followed, money="0.40")
    await ResearchLedgerService(session, rep).record_costs(run, lines)
    await _seed_items(session, followed, 2)
    rep_rows = (await ResearchWatchService(session, rep).companies())["rows"]
    row = next(r for r in rep_rows if r["subject_id"] == followed.id)
    assert "spent_30d" not in row
    assert row["in_staffmind"] == "followed_only" and row["new_30d"] == 2
    assert row["followed_through"] == ["Exa"] and row["follow_competitors"] is False
    leader = (await ResearchWatchService(session, exec_).companies())["rows"]
    assert next(r for r in leader if r["subject_id"] == followed.id)["spent_30d"] == Decimal("0.40")
    person = await ResearchService(session, rep).follow("https://www.linkedin.com/in/ola-fenn")
    people = (await ResearchWatchService(session, rep).people())["rows"]
    prow = next(r for r in people if r["subject_id"] == person.id)
    assert "follow_competitors" not in prow and "spent_30d" not in prow


async def test_the_switch_off_hides_following(session, seeded_world, actor_for, recorder):
    from src.routers import research as research_router

    exec_ = actor_for(seeded_world.user_exec_a)
    feed = ResearchWatchService(session, exec_)
    for call in (feed.feed(), feed.companies(), feed.people()):
        with pytest.raises(NotFound):
            await call
    with pytest.raises(NotFound):
        await research_router.spend(exec_, session, cut="company", days=30, page=1, page_size=20)


async def test_a_person_row_counts_their_own_cost_and_the_company_row_counts_both(
    session, on, actor_for, recorder
):
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    company = await svc.follow("https://fenmoor.example")
    person = await svc.follow("https://www.linkedin.com/in/ola-fenn")
    person.company_subject_id = company.id
    await session.flush()
    for subject, money in ((company, "0.40"), (person, "0.10")):
        run, lines = await _researched(session, subject, money=money)
        await ResearchLedgerService(session, exec_).record_costs(run, lines)
    watch = ResearchWatchService(session, exec_)
    prow = next(r for r in (await watch.people())["rows"] if r["subject_id"] == person.id)
    crow = next(r for r in (await watch.companies())["rows"] if r["subject_id"] == company.id)
    assert prow["spent_30d"] == Decimal("0.10")
    assert crow["spent_30d"] == Decimal("0.50")


async def test_the_companies_tab_lists_every_company_being_researched(
    session, on, actor_for, recorder
):
    """Owner decision 2026-11-05: Following shows everything research covers —
    an account with nothing open and its competitors too, not only the news
    watchlist. Visibility still follows the record (Iron Rule 4)."""
    w = await on()
    exec_ = actor_for(w.user_exec_a)
    svc = ResearchService(session, exec_)
    idle = await AccountService(session, exec_).create(
        AccountCreate(name=f"Idle {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    idle_subject = await svc.subject_for("accounts", idle.id, create=True)
    rival = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Rival Co", normalized_name="rival co",
        origin="competitor", company_subject_id=idle_subject.id,
    )
    session.add(rival)
    await session.flush()
    session.add(ResearchCompetitor(
        org_id=w.org_a.id, subject_id=idle_subject.id, competitor_subject_id=rival.id,
        added_by="research",
    ))
    await session.flush()
    assert idle_subject.id not in await _ids(session, exec_)  # not on the news watch

    rows = (await ResearchWatchService(session, exec_).companies())["rows"]
    by_id = {r["subject_id"]: r for r in rows}
    assert by_id[idle_subject.id]["in_staffmind"] == "accounts"
    assert by_id[rival.id]["in_staffmind"] == "competitor"
