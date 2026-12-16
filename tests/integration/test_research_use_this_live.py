"""Use this: the one place research reaches a record.

A person copies a researched value onto the account through the account's own
service, with an audit row naming the fact and the run. No approval, no intent,
no agent decision. The competitor list is editable and a run respects the edits.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.core.exceptions import Conflict, NotFound, Validation
from src.models.action_intent import ActionIntent
from src.models.agent_decision import AgentDecision
from src.models.approval_request import ApprovalRequest
from src.models.audit_log import AuditLog
from src.models.industry_type import IndustryType
from src.models.organization import Organization
from src.models.research import ResearchCompetitor, ResearchFact, ResearchSubject
from src.services.org_settings_service import OrgSettingsService
from src.services.research_brief_service import ResearchBriefService
from src.services.research_runner import ResearchRunner
from src.services.research_service import ResearchService
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


@pytest.fixture(autouse=True)
def recorder(monkeypatch):
    from src.jobs import tasks

    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: None)


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    from src.integrations import research_sources

    async def _live(_session, _org_id):
        return FakeSources({}, services=("exa",))

    monkeypatch.setattr(research_sources, "live_sources_for_org", _live)


async def _run(session, actor, subject_id):
    sources = FakeSources(NORTHWIND.pages, competitor_pages=NORTHWIND.competitor_pages)
    return await ResearchRunner(
        session, actor, sources=sources, llm=StubLLM(NORTHWIND.payload)
    ).run(subject_id, trigger="on_demand")


@pytest.fixture
async def researched(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    await OrgSettingsService(session, exec_a).update_settings({"research_enabled": True})
    subject = await ResearchService(session, exec_a).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    run = await _run(session, exec_a, subject.id)
    assert run.status == "done"
    return w, exec_a, subject, run


async def _fact(session, field, subject_id):
    return (
        await session.execute(
            select(ResearchFact)
            .where(ResearchFact.subject_id == subject_id)
            .where(ResearchFact.field == field)
        )
    ).scalar_one()


async def _extra_fact(session, subject, run, field, value, **kw):
    row = ResearchFact(
        org_id=subject.org_id, subject_id=subject.id, run_id=run.id, field=field,
        value=value, source_title="Source", source_url="https://src.example/x",
        quote="q", published_at=date(2026, 4, 30),
        retrieved_at=datetime(2026, 11, 2, tzinfo=UTC), service="exa", **kw,
    )
    session.add(row)
    await session.flush()
    return row


async def _audit(session, entity_id, action):
    return (
        await session.execute(
            select(AuditLog).where(AuditLog.entity_id == entity_id).where(AuditLog.action == action)
        )
    ).scalars().all()


async def test_use_this_writes_the_record_with_an_audit_row_and_no_approval(session, researched):
    w, exec_a, subject, run = researched
    staff = await _fact(session, "staff", subject.id)

    async def counts():
        return [
            (
                await session.execute(
                    select(func.count()).select_from(m).where(m.org_id == w.org_a.id)
                )
            ).scalar_one()
            for m in (ActionIntent, ApprovalRequest, AgentDecision)
        ]

    before = await counts()
    out = await ResearchBriefService(session, exec_a).use_this(
        "accounts", w.account_a1.id, staff.id
    )
    assert await counts() == before  # no intent, no approval, no agent decision
    assert out["field"] == "staff" and out["record"]["employee_count"] == 1340
    await session.refresh(w.account_a1)
    assert w.account_a1.employee_count == 1340

    (updated,) = await _audit(session, w.account_a1.id, "account.updated")
    assert "employee_count" in updated.context["changes"]
    (used,) = await _audit(session, w.account_a1.id, "research.fact_used")
    assert used.context["fact_id"] == str(staff.id) and used.context["run_id"] == str(run.id)
    assert used.context["source_url"] == staff.source_url


async def test_a_superseded_fact_is_refused(session, researched):
    w, exec_a, subject, _ = researched
    old = await _fact(session, "staff", subject.id)
    await _run(session, exec_a, subject.id)  # a newer run replaces the facts
    with pytest.raises(Conflict, match="superseded by a newer check"):
        await ResearchBriefService(session, exec_a).use_this("accounts", w.account_a1.id, old.id)


async def test_a_research_only_row_has_no_use_this(session, researched):
    w, exec_a, subject, run = researched
    profit = await _extra_fact(
        session, subject, run, "profit", "£20 million",
        value_number=Decimal("20000000"), currency="GBP",
    )
    with pytest.raises(Validation):
        await ResearchBriefService(session, exec_a).use_this(
            "accounts", w.account_a1.id, profit.id
        )


async def test_revenue_in_gbp_goes_through_fx_and_sets_the_band(session, researched):
    w, exec_a, subject, _ = researched
    org = (
        await session.execute(select(Organization).where(Organization.id == w.org_a.id))
    ).scalar_one()
    org.settings = {
        **(org.settings or {}),
        "fx_rates_snapshot": {
            "base": "USD", "on": date.today().isoformat(), "is_mock": False,
            "rates": {"USD": "1", "GBP": "0.8"},
        },
    }
    await session.flush()
    revenue = await _fact(session, "revenue", subject.id)
    out = await ResearchBriefService(session, exec_a).use_this(
        "accounts", w.account_a1.id, revenue.id
    )
    assert Decimal(out["record"]["public_revenue_usd"]) == Decimal("515000000.00")
    assert out["record"]["revenue_band"] == "from_250m_to_1b"
    (used,) = await _audit(session, w.account_a1.id, "research.fact_used")
    assert Decimal(used.context["fx_rate"]) == Decimal("1.25")
    assert used.context["fx_from"] == "GBP"
    assert used.context["fx_indicative"] is False  # a fresh, real snapshot


async def test_a_mock_fx_rate_is_flagged_indicative_in_the_audit(session, researched):
    w, exec_a, subject, _ = researched
    org = (
        await session.execute(select(Organization).where(Organization.id == w.org_a.id))
    ).scalar_one()
    org.settings = {
        **(org.settings or {}),
        "fx_rates_snapshot": {
            "base": "USD", "on": date.today().isoformat(), "is_mock": True,
            "rates": {"USD": "1", "GBP": "0.8"},
        },
    }
    await session.flush()
    revenue = await _fact(session, "revenue", subject.id)
    await ResearchBriefService(session, exec_a).use_this("accounts", w.account_a1.id, revenue.id)
    (used,) = await _audit(session, w.account_a1.id, "research.fact_used")
    assert used.context["fx_indicative"] is True


async def test_industry_resolves_to_a_catalogue_type(session, researched):
    w, exec_a, subject, run = researched
    existing = IndustryType(name=f"Pallet Distribution {uuid.uuid4().hex[:4]}", is_active=True)
    session.add(existing)
    await session.flush()
    fact = await _extra_fact(session, subject, run, "industry", existing.name.upper())
    out = await ResearchBriefService(session, exec_a).use_this(
        "accounts", w.account_a1.id, fact.id
    )
    assert out["record"]["industry_type_id"] == str(existing.id)  # found, not duplicated


async def test_headquarters_fills_city_and_country(session, researched):
    w, exec_a, subject, run = researched
    fact = await _extra_fact(
        session, subject, run, "headquarters", "Leeds, United Kingdom",
        value_json={"city": "Leeds", "country": "United Kingdom"},
    )
    out = await ResearchBriefService(session, exec_a).use_this(
        "accounts", w.account_a1.id, fact.id
    )
    assert out["record"]["address_city"] == "Leeds"
    assert out["record"]["country"] == "United Kingdom"


async def test_a_removed_competitor_stays_removed_after_the_next_run_and_a_user_added_one_stays(
    session, researched
):
    w, exec_a, subject, _ = researched
    svc = ResearchBriefService(session, exec_a)

    listed = await svc.set_competitors(
        "accounts", w.account_a1.id, ["Carrow Logistics", "Fenmoor Transport"]
    )
    assert {c["name"]: c["added_by"] for c in listed} == {
        "Carrow Logistics": "research", "Fenmoor Transport": "user",
    }
    listed = await svc.set_competitors("accounts", w.account_a1.id, ["Fenmoor Transport"])
    assert [c["name"] for c in listed] == ["Fenmoor Transport"]
    assert len(await _audit(session, w.account_a1.id, "research.competitors_edited")) == 2

    await _run(session, exec_a, subject.id)  # the run names Carrow again
    rows = (
        await session.execute(
            select(ResearchCompetitor, ResearchSubject)
            .join(ResearchSubject, ResearchSubject.id == ResearchCompetitor.competitor_subject_id)
            .where(ResearchCompetitor.subject_id == subject.id)
        )
    ).all()
    state = {o.display_name: (link.added_by, link.removed_by_user) for link, o in rows}
    assert state["Carrow Logistics"][1] is True
    assert state["Fenmoor Transport"] == ("user", False)
    brief = await svc.brief("accounts", w.account_a1.id)
    assert [c["name"] for c in brief["competitors"]["items"]] == ["Fenmoor Transport"]


async def test_the_switch_off_and_a_cross_region_actor_get_a_404(session, researched, actor_for):
    w, exec_a, subject, _ = researched
    staff = await _fact(session, "staff", subject.id)
    with pytest.raises(NotFound):
        await ResearchBriefService(session, actor_for(w.user_pre_sales_a2)).use_this(
            "accounts", w.account_a1.id, staff.id
        )
    await OrgSettingsService(session, exec_a).update_settings({"research_enabled": False})
    with pytest.raises(NotFound):
        await ResearchBriefService(session, exec_a).set_competitors(
            "accounts", w.account_a1.id, ["X"]
        )
