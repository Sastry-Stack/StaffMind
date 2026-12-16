"""The Researcher's AgentDecision rows, read back through the agent routes.

A research decision is research: it carries no money (the research ledger is
the one home for research cost), never names a person, goes with the person
when the person goes (the 0098 trigger, whichever path deleted the subject),
and is readable through `/agents/decisions/*` only while research is on, by
someone who can see the subject — a 404 otherwise, so nothing is revealed.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.core.exceptions import NotFound
from src.models.agent_decision import AgentDecision
from src.models.research import ResearchCost, ResearchSubject
from src.routers import agents as agents_router
from src.services.contact_service import ContactService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_brief_service import ResearchBriefService
from src.services.research_runner import ResearchRunner
from src.services.research_service import ResearchService
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM
from tests.integration.test_research_people_live import PERSON_PAGES, PERSON_PAYLOAD

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


@pytest.fixture(autouse=True)
def recorder(monkeypatch):
    from src.jobs import tasks

    calls: list[tuple] = []
    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: calls.append(a))
    return calls


async def _switch(session, actor, **values):
    await OrgSettingsService(session, actor).update_settings(values)


@pytest.fixture
async def world(session, seeded_world, actor_for):
    """Northwind (account_a1) researched once, and Jane Okafor, a contact there,
    researched once; research on."""
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    await _switch(session, exec_a, research_enabled=True)
    store = ResearchService(session, exec_a)
    company = await store.subject_for("accounts", w.account_a1.id, create=True)
    company_run = await ResearchRunner(
        session, exec_a, sources=FakeSources(NORTHWIND.pages), llm=StubLLM(NORTHWIND.payload)
    ).run(company.id, trigger="added")
    assert company_run.status == "done", company_run.note
    contact = await ContactService(session, exec_a).create(
        account_id=w.account_a1.id, first_name="Jane", last_name="Okafor",
        email=f"jane.{uuid.uuid4().hex[:6]}@northwind-freight.example",
    )
    person = await store.subject_for("contacts", contact.id, create=True)
    person_run = await ResearchRunner(
        session, exec_a, sources=FakeSources(PERSON_PAGES), llm=StubLLM(PERSON_PAYLOAD)
    ).run(person.id, trigger="added")
    assert person_run.status == "done", person_run.note

    class W:
        pass

    x = W()
    x.w, x.exec_a, x.company, x.company_run = w, exec_a, company, company_run
    x.contact, x.person, x.person_run = contact, person, person_run
    return x


async def _decisions_for(session, subject_id) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(AgentDecision)
            .where(AgentDecision.linked_entity_type == "research_subjects")
            .where(AgentDecision.linked_entity_id == subject_id)
        )
    ).scalar_one()


async def test_a_reps_read_of_a_research_decision_carries_no_cost(session, world, actor_for):
    rep = actor_for(world.w.user_rep_a1)
    read = await agents_router.get_decision(rep, session, world.company_run.agent_decision_id)
    assert read.agent_id == "researcher.company" and read.llm_cost_usd is None
    [latest] = await agents_router.decision_history_for_entity(
        rep, session, "researcher.company", "research_subjects", world.company.id
    )
    assert latest.llm_cost_usd is None
    # The money is on the ledger, and only there.
    claude = (
        await session.execute(
            select(func.sum(ResearchCost.amount_usd))
            .where(ResearchCost.run_id == world.company_run.id)
            .where(ResearchCost.service == "claude")
        )
    ).scalar_one()
    assert claude == Decimal("0.32")


async def test_a_person_decision_never_names_the_person(session, world):
    d = await session.get(AgentDecision, world.person_run.agent_decision_id)
    assert d.input_summary == f"person research {world.person.id}"
    stored = f"{d.input_summary} {d.output} {d.rationale}"
    assert "Jane" not in stored and "Okafor" not in stored
    # The summary of the contact's brief is the person's decision too, and names nobody.
    out = await ResearchBriefService(session, world.exec_a).summary(
        "contacts", world.contact.id, llm=StubLLM({"summary_markdown": "Jane Okafor runs ops."})
    )
    s = await session.get(AgentDecision, out["decision_id"])
    assert s.linked_entity_id == world.person.id and s.llm_cost_usd is None
    assert "Jane" not in f"{s.input_summary} {s.output}"


async def test_unfollowing_a_followed_person_deletes_their_decisions(session, world):
    followed = ResearchSubject(
        org_id=world.w.org_a.id, kind="person", display_name="Ola Fenn",
        normalized_name="ola fenn", origin="followed", watch=True,
        company_subject_id=world.company.id, followed_by_user_id=world.w.user_exec_a.id,
    )
    session.add(followed)
    await session.flush()
    run = await ResearchRunner(
        session, world.exec_a, sources=FakeSources(PERSON_PAGES), llm=StubLLM(PERSON_PAYLOAD)
    ).run(followed.id, trigger="followed")
    assert run.agent_decision_id is not None
    assert await _decisions_for(session, followed.id) == 1

    await ResearchService(session, world.exec_a).unfollow(followed.id)
    await session.flush()
    assert await _decisions_for(session, followed.id) == 0


async def test_purging_the_contact_deletes_the_persons_decisions(session, world, actor_for):
    from src.models.user import User, UserRole
    from src.services.recycle_bin_service import RecycleBinService

    await ResearchBriefService(session, world.exec_a).summary(
        "contacts", world.contact.id, llm=StubLLM({"summary_markdown": "A summary."})
    )
    assert await _decisions_for(session, world.person.id) == 2  # the run and the summary
    company_decisions = await _decisions_for(session, world.company.id)
    admin = User(
        org_id=world.w.org_a.id, email=f"rd-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rd", last_name="Adm", role=UserRole.ORG_ADMIN,
        region_id=world.w.region_a1.id,
    )
    session.add(admin)
    world.contact.is_deleted = True
    await session.flush()

    await RecycleBinService(session, actor_for(admin)).purge(
        entity="contacts", record_id=world.contact.id
    )
    await session.flush()
    assert await _decisions_for(session, world.person.id) == 0
    # A company is not personal data: its decisions stay.
    assert await _decisions_for(session, world.company.id) == company_decisions


async def test_with_research_off_every_decision_read_is_not_found(session, world, actor_for):
    await _switch(session, world.exec_a, research_enabled=False)
    for actor in (actor_for(world.w.user_rep_a1), world.exec_a):
        with pytest.raises(NotFound):
            await agents_router.get_decision(actor, session, world.company_run.agent_decision_id)
        with pytest.raises(NotFound):
            await agents_router.latest_decision_for_entity(
                actor, session, "researcher.company", "research_subjects", world.company.id
            )
        with pytest.raises(NotFound):
            await agents_router.decision_history_for_entity(
                actor, session, "researcher.person", "research_subjects", world.person.id
            )


async def test_person_research_off_hides_a_persons_decision(session, world):
    await _switch(session, world.exec_a, research_enabled=True, person_research_enabled=False)
    with pytest.raises(NotFound):
        await agents_router.get_decision(
            world.exec_a, session, world.person_run.agent_decision_id
        )
    # The company's decision is still readable.
    read = await agents_router.get_decision(
        world.exec_a, session, world.company_run.agent_decision_id
    )
    assert read.agent_id == "researcher.company"


async def test_a_user_who_cannot_open_the_record_gets_not_found(session, world, actor_for):
    other_region = actor_for(world.w.user_pre_sales_a2)
    for decision_id in (world.company_run.agent_decision_id, world.person_run.agent_decision_id):
        with pytest.raises(NotFound):
            await agents_router.get_decision(other_region, session, decision_id)
    with pytest.raises(NotFound):
        await agents_router.decision_history_for_entity(
            other_region, session, "researcher.company", "research_subjects", world.company.id
        )
    # The same rows are readable by someone who can open the account.
    ok = await agents_router.get_decision(
        actor_for(world.w.user_pre_sales_a1), session, world.person_run.agent_decision_id
    )
    assert ok.agent_id == "researcher.person"
