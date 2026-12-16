"""News everywhere: Today, the two composed timelines.

Material news on the company of a rep's OWN open lead or deal reaches their
Today queue until they have looked at the brief; operations news never does,
another rep's lead never does, and with research switched off nothing does.
The deal and customer workspaces carry every item as a "news" timeline entry.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.lead_source import LeadSource
from src.models.research import ResearchItem, ResearchRun, ResearchSubject
from src.services import research_rules
from src.services.customer_workspace_service import CustomerWorkspaceService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService
from src.services.opportunity_workspace_service import OpportunityWorkspaceService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_service import ResearchService
from src.services.today_service import TodayService

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


async def _switch(session, w, actor_for, on: bool) -> None:
    await OrgSettingsService(session, actor_for(w.user_exec_a)).update_settings(
        {"research_enabled": on}
    )


async def _lead(session, actor_for, w, *, owner):
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return await LeadService(session, actor_for(owner)).create(
        subject=f"News-lead {uuid.uuid4().hex[:6]}",
        source_channel=code,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        estimated_value=Decimal("40000"),
    )


async def _account_subject(session, w) -> ResearchSubject:
    subject = ResearchSubject(
        org_id=w.org_a.id, kind="company", display_name="Northwind Ops",
        normalized_name=research_rules.normalize_name("Northwind Ops"),
        account_id=w.account_a1.id, origin="record",
    )
    session.add(subject)
    await session.flush()
    return subject


async def _item(session, w, subject, *, kind="ownership", days_old=0, headline=None):
    run = ResearchRun(
        org_id=w.org_a.id, subject_id=subject.id, subject_kind="company",
        subject_label=subject.display_name, trigger="added", status="done",
        prompt_version="t", model_name="t",
    )
    session.add(run)
    await session.flush()
    now = datetime.now(UTC)
    item = ResearchItem(
        org_id=w.org_a.id, subject_id=subject.id, run_id=run.id,
        fingerprint=uuid.uuid4().hex,
        headline=headline or "confirms talks to sell its pallet network",
        summary="The board confirmed it is in talks with two buyers.",
        kind=kind, tone="watch", material=kind in research_rules.MATERIAL_KINDS,
        source_title="Northwind newsroom", source_url="https://northwind.example/news/1",
        quote="We are in talks.", published_at=(now - timedelta(days=days_old)).date(),
        retrieved_at=now, service="exa", source_count=1,
    )
    session.add(item)
    await session.flush()
    return item


def _news(queue: dict) -> list[dict]:
    return [i for i in queue["primary"] + queue["more"] if i["type"] == "research_news"]


@pytest.mark.asyncio
async def test_a_material_item_on_my_open_lead_reaches_today_with_open_brief(
    session, seeded_world, actor_for
):
    w = seeded_world
    await _switch(session, w, actor_for, True)
    lead = await _lead(session, actor_for, w, owner=w.user_rep_a1)
    subject = await _account_subject(session, w)
    item = await _item(session, w, subject, kind="ownership")

    cards = _news(await TodayService(session, actor_for(w.user_rep_a1)).queue())

    assert len(cards) == 1
    card = cards[0]
    assert card["fingerprint"] == f"research_news:{item.id}"
    assert card["title"] == "New on Northwind Ops: confirms talks to sell its pallet network"
    assert card["why_now"] == "Ownership · today · found by Researcher"
    assert card["detail"] == item.summary
    assert card["evidence_refs"] == [f"research_item:{item.id}", item.source_url]
    assert card["source_employee"] == "researcher"
    assert card["action"] == {"kind": "open_brief", "brief_kind": "leads", "record_id": str(lead.id)}
    assert card["subject"] == {"type": "research_subjects", "id": str(subject.id)}
    assert card["revenue_impact"] == 40000.0
    assert card["urgency"] == 0.9
    assert card["evidence_strength"] == 0.75
    assert card["pinned"] is False
    assert "priority" in card

    # Research switched off: the card goes with it.
    await _switch(session, w, actor_for, False)
    assert _news(await TodayService(session, actor_for(w.user_rep_a1)).queue()) == []


@pytest.mark.asyncio
async def test_an_open_deal_reaches_today_through_its_account_brief(
    session, seeded_world, actor_for
):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    await _switch(session, w, actor_for, True)
    off = ServiceOffering(org_id=w.org_a.id, name="News", code=f"NWS-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"News-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("120000"),
    )
    subject = await _account_subject(session, w)
    item = await _item(session, w, subject, kind="results", days_old=3)

    cards = _news(await TodayService(session, actor_for(w.user_rep_a1)).queue())

    assert [c["fingerprint"] for c in cards] == [f"research_news:{item.id}"]
    assert cards[0]["action"] == {
        "kind": "open_brief", "brief_kind": "accounts", "record_id": str(w.account_a1.id),
    }
    assert cards[0]["why_now"] == "Results · 3 days ago · found by Researcher"
    assert cards[0]["revenue_impact"] == 120000.0
    assert cards[0]["urgency"] == 0.7


@pytest.mark.asyncio
async def test_an_operations_item_does_not(session, seeded_world, actor_for):
    w = seeded_world
    await _switch(session, w, actor_for, True)
    await _lead(session, actor_for, w, owner=w.user_rep_a1)
    subject = await _account_subject(session, w)
    await _item(session, w, subject, kind="operations")
    # Nor a material item older than a week.
    await _item(session, w, subject, kind="security", days_old=8)

    assert _news(await TodayService(session, actor_for(w.user_rep_a1)).queue()) == []


@pytest.mark.asyncio
async def test_another_reps_lead_never_does(session, seeded_world, actor_for):
    w = seeded_world
    await _switch(session, w, actor_for, True)
    await _lead(session, actor_for, w, owner=w.user_rep_a2)
    subject = await _account_subject(session, w)
    await _item(session, w, subject, kind="ownership")

    assert _news(await TodayService(session, actor_for(w.user_rep_a1)).queue()) == []
    assert len(_news(await TodayService(session, actor_for(w.user_rep_a2)).queue())) == 1


@pytest.mark.asyncio
async def test_a_viewed_item_drops_out(session, seeded_world, actor_for):
    w = seeded_world
    await _switch(session, w, actor_for, True)
    lead = await _lead(session, actor_for, w, owner=w.user_rep_a1)
    subject = await _account_subject(session, w)
    await _item(session, w, subject, kind="compliance")
    rep = actor_for(w.user_rep_a1)
    assert len(_news(await TodayService(session, rep).queue())) == 1

    await ResearchService(session, rep).mark_viewed("leads", lead.id)

    assert _news(await TodayService(session, rep).queue()) == []


@pytest.mark.asyncio
async def test_a_net_new_company_lead_reaches_today_and_its_person_never_does(
    session, seeded_world, actor_for, monkeypatch
):
    """A lead naming a NEW company (no account) has its own lead-keyed company
    subject; its news opens the lead's brief. The person it names is a subject
    carrying the same lead_id: their items never reach Today (spec §8a)."""
    from src.jobs import tasks

    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: None)
    w = seeded_world
    await _switch(session, w, actor_for, True)
    rep = actor_for(w.user_rep_a1)
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    lead = await LeadService(session, rep).create(
        subject=f"Net-new {uuid.uuid4().hex[:6]}",
        source_channel=code,
        region_id=w.region_a1.id,
        company_name="Harrow Freight",
        contact_first_name="Tomas",
        contact_last_name="Herrera",
        estimated_value=Decimal("15000"),
    )
    research = ResearchService(session, rep)
    company = await research.subject_for("leads", lead.id, create=True)
    person = await research.subject_for("leads", lead.id, create=True, subject_kind="person")
    assert company.account_id is None and company.lead_id == lead.id
    assert person.kind == "person" and person.lead_id == lead.id
    on_company = await _item(session, w, company, kind="contract", headline="wins a rail deal")
    await _item(session, w, person, kind="leadership", headline="moves to a new role")

    cards = _news(await TodayService(session, rep).queue())

    assert [c["fingerprint"] for c in cards] == [f"research_news:{on_company.id}"]
    assert cards[0]["title"] == f"New on {company.display_name}: wins a rail deal"
    assert cards[0]["action"] == {
        "kind": "open_brief", "brief_kind": "leads", "record_id": str(lead.id),
    }
    assert cards[0]["subject"] == {"type": "research_subjects", "id": str(company.id)}
    assert cards[0]["revenue_impact"] == 15000.0


@pytest.mark.asyncio
async def test_the_deal_workspace_timeline_carries_the_news_entry(
    session, seeded_world, actor_for
):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    await _switch(session, w, actor_for, True)
    off = ServiceOffering(org_id=w.org_a.id, name="News", code=f"NWS-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    rep = actor_for(w.user_rep_a1)
    opp = await OpportunityService(session, rep).create(
        name=f"News-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("50000"),
    )
    subject = await _account_subject(session, w)
    # Every item reaches the timeline, material or not.
    item = await _item(session, w, subject, kind="operations", days_old=20, headline="opens a depot")

    timeline = (await OpportunityWorkspaceService(session, rep).workspace(opp.id))["timeline"]

    assert {
        "ts": item.published_at.isoformat(), "kind": "news", "title": "opens a depot",
        "ref": {"type": "research_items", "id": str(item.id)}, "source": "researcher",
    } in timeline

    await _switch(session, w, actor_for, False)
    timeline = (await OpportunityWorkspaceService(session, rep).workspace(opp.id))["timeline"]
    assert [e for e in timeline if e["kind"] == "news"] == []


@pytest.mark.asyncio
async def test_the_customer_workspace_timeline_carries_it(session, seeded_world, actor_for):
    w = seeded_world
    await _switch(session, w, actor_for, True)
    subject = await _account_subject(session, w)
    item = await _item(session, w, subject, kind="leadership", headline="names a new CFO")
    rep = actor_for(w.user_rep_a1)

    timeline = (await CustomerWorkspaceService(session, rep).workspace(w.account_a1.id))["timeline"]

    assert {
        "ts": item.published_at.isoformat(), "kind": "news", "title": "names a new CFO",
        "ref": {"type": "research_items", "id": str(item.id)}, "source": "researcher",
    } in timeline

    await _switch(session, w, actor_for, False)
    timeline = (await CustomerWorkspaceService(session, rep).workspace(w.account_a1.id))["timeline"]
    assert [e for e in timeline if e["kind"] == "news"] == []
