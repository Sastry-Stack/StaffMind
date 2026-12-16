"""The account brief: record above research, every fact with its source.

The brief is the record's page's read model. The record's own service is its
gate (cross-org and cross-region are a 404), the org switch hides it, money is
leadership only (decided in the service, not hidden by the page), and an empty
slot says what was looked for only when something was really looked for.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from src.core.exceptions import NotFound, Validation
from src.integrations.research_sources import CostLine
from src.models.research import (
    ResearchCost,
    ResearchFact,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
)
from src.models.user import User, UserRole
from src.schemas.account import AccountUpdate
from src.services import research_rules
from src.services.account_service import AccountService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_brief_service import ResearchBriefService
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_runner import ResearchRunner
from src.services.research_service import ResearchService
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


@pytest.fixture(autouse=True)
def recorder(monkeypatch):
    from src.jobs import tasks

    calls: list[tuple] = []
    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: calls.append(a))
    return calls


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    """What the org has connected: Exa only (SEC EDGAR is not)."""
    from src.integrations import research_sources

    async def _live(_session, _org_id):
        return FakeSources({}, services=("exa",))

    monkeypatch.setattr(research_sources, "live_sources_for_org", _live)


async def _switch(session, actor, on: bool, **extra):
    await OrgSettingsService(session, actor).update_settings({"research_enabled": on, **extra})


@pytest.fixture
async def researched(session, seeded_world, actor_for):
    """account_a1 as Northwind, staff typed as 1200, researched once."""
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    w.account_a1.name = NORTHWIND.name
    w.account_a1.website = NORTHWIND.website
    await session.flush()
    await AccountService(session, exec_a).update(
        w.account_a1.id, AccountUpdate(employee_count=1200)
    )
    await _switch(session, exec_a, True)
    subject = await ResearchService(session, exec_a).subject_for(
        "accounts", w.account_a1.id, create=True
    )
    sources = FakeSources(NORTHWIND.pages, competitor_pages=NORTHWIND.competitor_pages)
    run = await ResearchRunner(
        session, exec_a, sources=sources, llm=StubLLM(NORTHWIND.payload)
    ).run(subject.id, trigger="added")
    assert run.status == "done"
    return w, subject, run


async def test_a_cross_tenant_brief_is_a_404(session, researched, actor_for):
    w, _, _ = researched
    user = User(
        org_id=w.org_b.id, email=f"exec-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Exec", last_name="B", role=UserRole.EXEC, region_id=w.region_b1.id,
    )
    session.add(user)
    await session.flush()
    org_b_exec = actor_for(user)
    await _switch(session, org_b_exec, True)  # so the 404 is the tenancy, not the switch
    with pytest.raises(NotFound):
        await ResearchBriefService(session, org_b_exec).brief("accounts", w.account_a1.id)


async def test_a_cross_region_brief_is_a_404_for_pre_sales(session, researched, actor_for):
    w, _, _ = researched
    outsider = actor_for(w.user_pre_sales_a2)  # account_a1 sits in region_a1
    with pytest.raises(NotFound):
        await ResearchBriefService(session, outsider).brief("accounts", w.account_a1.id)
    with pytest.raises(NotFound):
        await ResearchService(session, outsider).items(account_id=w.account_a1.id)


async def test_the_switch_off_hides_the_brief(session, researched, actor_for):
    w, subject, _ = researched
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, False)
    with pytest.raises(NotFound):
        await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    with pytest.raises(NotFound):
        await ResearchService(session, exec_a).items(subject_id=subject.id)
    with pytest.raises(NotFound):
        await ResearchService(session, exec_a).mark_viewed("accounts", w.account_a1.id)


async def test_an_unknown_brief_kind_is_refused(session, researched, actor_for):
    w, _, _ = researched
    with pytest.raises(Validation, match="Unknown brief kind"):
        await ResearchBriefService(session, actor_for(w.user_exec_a)).brief(
            "opportunities", uuid.uuid4()
        )


async def test_a_reps_brief_names_the_services_and_carries_no_money(
    session, researched, actor_for
):
    w, _, run = researched
    b = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    assert b["researched"]["via"] == ["Exa", "SEC EDGAR", "Claude"]
    assert b["researched"]["spend"] is None
    assert b["researched"]["sources"] == run.sources_count
    assert b["researched"]["found_by"] == "Researcher"
    # The done run whose results are shown, even while a newer one is queued.
    assert b["researched"]["run_id"] == run.id
    queued = await ResearchService(session, actor_for(w.user_rep_a1)).check_now(
        "accounts", w.account_a1.id
    )
    again = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    assert queued.id != run.id and again["researched"]["run_id"] == run.id
    # Read from the run shown (it ran with Exa and SEC EDGAR connected), not
    # today's config, which has since lost SEC EDGAR — and SEC EDGAR is never
    # a connector the brief asks for (only Exa is).
    assert b["services_missing"] == []
    assert b["record"]["name"] == NORTHWIND.name and b["record"]["owner"] == "Rep A1"
    assert b["run"]["id"] == run.id and b["run"]["status"] == "done"


async def test_a_managers_brief_carries_the_money_the_ledger_holds(
    session, researched, actor_for
):
    w, _, run = researched
    exec_a = actor_for(w.user_exec_a)
    await session.execute(delete(ResearchCost).where(ResearchCost.run_id == run.id))
    await ResearchLedgerService(session, exec_a).record_costs(
        run,
        [
            CostLine("exa", 10, "requests", Decimal("0.52")),
            CostLine("claude", 1200, "tokens_in", Decimal("0.32")),
        ],
    )
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    spend = b["researched"]["spend"]
    assert spend["total"] == Decimal("0.84")
    assert spend["by_service"] == {"Exa": Decimal("0.52"), "Claude": Decimal("0.32")}
    assert spend["counts_toward"] == "its cost of acquisition"


async def test_record_sits_above_research_and_use_this_appears_only_when_they_differ(
    session, researched, actor_for
):
    w, _, run = researched
    b = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    rows = {r["field"]: r for r in b["about_company"]["rows"]}
    assert [r["label"] for r in b["about_company"]["rows"]] == [
        label for _, label in research_rules.ABOUT_COMPANY_ROWS
    ]
    staff = rows["staff"]
    assert staff["record_value"] == "1200" and staff["research"]["value"] == "1,340"
    assert staff["use_this"] is True
    assert staff["record_by"] == "set on the account by Exec A"
    assert staff["research"]["source"]["url"].endswith("annual-report-2026.pdf")
    assert staff["research"]["run_id"] == run.id
    # The brief carries the fact's own id: it is what Use this sends back.
    stored = await session.get(ResearchFact, staff["research"]["id"])
    assert stored is not None and stored.field == "staff" and stored.run_id == run.id
    # The record's website and the researched one are the same site: no button.
    assert rows["website"]["research"] is None or rows["website"]["use_this"] is False
    # A row the record has and research does not: no button, record kept.
    assert rows["with_us"]["research"] is None and rows["with_us"]["use_this"] is False
    assert "Profit" in b["about_company"]["not_found"]
    assert "Staff" not in b["about_company"]["not_found"]


async def test_an_empty_slot_says_what_was_looked_for(session, researched, actor_for):
    w, _, _ = researched
    b = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    slots = {s["key"]: s for s in b["at_a_glance"]}
    assert len(b["at_a_glance"]) == 4  # size and results sit under the name
    assert slots["whats_new"]["value"] == "Northwind in talks to sell its pallet network"
    assert slots["whats_new"]["source"]["url"].startswith("https://logisticsweekly")
    who = slots["who_we_know"]
    assert who["value"] is None
    assert who["looked_for"].startswith("Looked for, not found")
    assert slots["competitors"]["value"].startswith("Carrow Logistics: ")


async def test_a_record_with_no_run_queues_one_on_first_open(
    session, seeded_world, actor_for, recorder
):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, True)
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a2.id)
    assert b["run"]["status"] == "queued" and b["run"]["trigger"] == "opened"
    assert [c[2] for c in recorder] == ["opened"]
    # Nothing has been looked for yet, so nothing says "not found".
    assert b["researched"] is None
    assert all(s["looked_for"] is None for s in b["at_a_glance"])
    assert b["about_company"]["not_found"] == []
    assert b["news"]["not_found"] is None
    # A second open does not queue a second run.
    await ResearchBriefService(session, exec_a).brief("accounts", w.account_a2.id)
    assert len(recorder) == 1


async def test_new_since_you_last_looked_clears_after_viewed(session, researched, actor_for):
    w, _, _ = researched
    rep = actor_for(w.user_rep_a1)
    b = await ResearchBriefService(session, rep).brief("accounts", w.account_a1.id)
    ids = [i["id"] for i in b["news"]["items"]]
    assert ids and set(b["news"]["new_ids"]) == set(ids)
    assert b["news"]["items"][0]["confirmation_label"] == "one source, unconfirmed"

    await ResearchService(session, rep).mark_viewed("accounts", w.account_a1.id)
    again = await ResearchBriefService(session, rep).brief("accounts", w.account_a1.id)
    assert again["news"]["new_ids"] == []
    # Another user has not looked: still new for them.
    other = await ResearchBriefService(session, actor_for(w.user_exec_a)).brief(
        "accounts", w.account_a1.id
    )
    assert set(other["news"]["new_ids"]) == set(ids)


async def test_a_capped_subject_says_so(session, researched, actor_for):
    w, _, _ = researched
    exec_a = actor_for(w.user_exec_a)
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["capped"] is None
    await _switch(session, exec_a, True, research_subject_cap_usd_month=0)
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["capped"]["scope"] == "subject"
    assert "cap for this company is reached" in b["capped"]["message"]


async def test_competitors_carry_their_snapshot_source_and_two_latest(
    session, researched, actor_for
):
    w, _, _ = researched
    b = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    comp = b["competitors"]
    assert comp["editable"] is True
    (carrow,) = comp["items"]
    assert carrow["name"] == "Carrow Logistics"
    assert carrow["snapshot"] == "Pallet network operator in the UK"
    assert carrow["source"]["url"].endswith("annual-report-2026.pdf")
    assert [i["headline"] for i in carrow["latest"]] == [
        "Carrow names a new chief executive",
        "Carrow opens a Midlands depot",
    ]


async def test_a_facts_source_says_whether_its_date_is_published_or_read(
    session, researched, actor_for
):
    # Owner decision 2026-11-05: a read date is labelled, so the page can say "as of".
    w, subject, _ = researched
    fact = (
        await session.execute(
            select(ResearchFact)
            .where(ResearchFact.subject_id == subject.id)
            .where(ResearchFact.field == "revenue")
        )
    ).scalar_one()
    fact.date_basis = "read"
    await session.flush()
    b = await ResearchBriefService(session, actor_for(w.user_rep_a1)).brief(
        "accounts", w.account_a1.id
    )
    rows = {r["field"]: r for r in b["about_company"]["rows"]}
    assert rows["revenue"]["research"]["source"]["date_basis"] == "read"
    assert rows["staff"]["research"]["source"]["date_basis"] == "published"
    (carrow,) = b["competitors"]["items"]
    assert carrow["source"]["date_basis"] == "published"


async def test_items_paginate_on_the_server_and_cap_the_page_size(
    session, researched, actor_for
):
    w, subject, run = researched
    rep = actor_for(w.user_rep_a1)
    now = datetime.now(UTC)
    for n in range(3):
        session.add(
            ResearchItem(
                org_id=w.org_a.id, subject_id=subject.id, run_id=run.id,
                fingerprint=f"fp-{n}", headline=f"Item {n}", summary="", kind="post",
                tone="good", material=False, source_title="t", source_url=f"https://x.example/{n}",
                quote="q", published_at=date(2026, 1, 1 + n), retrieved_at=now, service="exa",
            )
        )
    await session.flush()
    store = ResearchService(session, rep)

    first = await store.items(account_id=w.account_a1.id, page=1, page_size=2)
    assert first["total"] == 4 and first["page"] == 1 and first["page_size"] == 2
    assert [i["headline"] for i in first["items"]] == [
        "Northwind in talks to sell its pallet network", "Item 2",
    ]
    second = await store.items(subject_id=subject.id, page=2, page_size=2)
    assert [i["headline"] for i in second["items"]] == ["Item 1", "Item 0"]
    assert (await store.items(account_id=w.account_a1.id, page_size=500))["page_size"] == 50

    with pytest.raises(Validation):
        await store.items()
    # No subject yet: an empty page, not an error.
    empty = await store.items(account_id=w.account_a2.id)
    assert empty["items"] == [] and empty["total"] == 0


async def test_a_competitor_subjects_items_are_reachable_only_through_a_visible_account(
    session, researched, actor_for
):
    w, subject, _ = researched
    from src.models.research import ResearchCompetitor

    comp_id = (
        await session.execute(
            select(ResearchCompetitor.competitor_subject_id).where(
                ResearchCompetitor.subject_id == subject.id
            )
        )
    ).scalar_one()
    page = await ResearchService(session, actor_for(w.user_rep_a1)).items(subject_id=comp_id)
    assert page["total"] == 2
    with pytest.raises(NotFound):
        await ResearchService(session, actor_for(w.user_pre_sales_a2)).items(subject_id=comp_id)


async def test_the_brief_routes_are_served(session, researched, actor_for):
    from src.routers import research as research_router

    w, subject, _ = researched
    rep = actor_for(w.user_rep_a1)
    b = await research_router.get_brief(rep, session, "accounts", w.account_a1.id)
    assert b["kind"] == "accounts"
    await research_router.mark_brief_viewed(rep, session, "accounts", w.account_a1.id)
    assert await ResearchService(session, rep).last_viewed_at(subject.id) is not None
    page = await research_router.list_items(rep, session, account_id=w.account_a1.id)
    assert page["total"] == 1
    # The run row written by the runner is untouched by reading the brief.
    runs = (await session.execute(select(ResearchRun))).scalars().all()
    assert len(runs) == 1


# ── the written summary, on demand ──────────────────────────────────────


async def test_summary_narrates_only_what_the_brief_holds(session, researched, actor_for):
    w, _, _ = researched
    llm = StubLLM({"summary_markdown": "Northwind employs 1,200 people."})
    out = await ResearchBriefService(session, actor_for(w.user_exec_a)).summary(
        "accounts", w.account_a1.id, llm=llm
    )
    assert out["text"] == "Northwind employs 1,200 people."
    prompt = llm.prompts[0]
    assert "1,340" in prompt  # the researched staff fact the brief holds
    assert "<untrusted-content" in prompt  # quotes arrive fenced
    # A mid-page sentence no admitted quote carries: page text never reaches the model.
    assert "2,400 customers every week" not in prompt


async def test_summary_falls_back_when_the_model_fails(session, researched, actor_for):
    w, _, _ = researched
    llm = StubLLM({}, fail_with=RuntimeError("model down"))
    out = await ResearchBriefService(session, actor_for(w.user_exec_a)).summary(
        "accounts", w.account_a1.id, llm=llm
    )
    assert out["decision_id"] is None
    for label in ("Key figures", "What's new", "Who we know there",
                  "Worth knowing", "Competitor activity"):
        assert label in out["text"]


async def test_summary_writes_a_decision_with_the_prompt_version(session, researched, actor_for):
    from src.models.agent_decision import AgentDecision

    w, subject, run = researched
    llm = StubLLM({"summary_markdown": "A short read."}, cost_usd=Decimal("0.05"))
    out = await ResearchBriefService(session, actor_for(w.user_exec_a)).summary(
        "accounts", w.account_a1.id, llm=llm
    )
    d = await session.get(AgentDecision, out["decision_id"])
    assert d.agent_id == "researcher.summary"
    assert d.prompt_version == out["prompt_version"] == "researcher.summary.v3"
    assert d.model_name == "stub-claude-1" and d.input_hash
    assert d.linked_entity_type == "research_subjects" and d.linked_entity_id == subject.id
    lines = (
        await session.execute(
            select(ResearchCost).where(
                ResearchCost.run_id == run.id, ResearchCost.service == "claude"
            )
        )
    ).scalars().all()
    assert sum((c.amount_usd for c in lines), Decimal("0")) >= Decimal("0.05")


async def test_summary_with_nothing_researched_calls_no_model(
    session, seeded_world, actor_for, recorder
):
    from src.models.agent_decision import AgentDecision

    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, True)
    llm = StubLLM({"summary_markdown": "never"})
    out = await ResearchBriefService(session, exec_a).summary(
        "accounts", w.account_a2.id, llm=llm
    )
    assert out["decision_id"] is None and llm.prompts == []
    decisions = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.agent_id == "researcher.summary")
        )
    ).scalars().all()
    assert decisions == []


async def test_summary_when_capped_returns_the_fallback_and_calls_no_model(
    session, researched, actor_for
):
    w, _, _ = researched
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, True, research_subject_cap_usd_month=0)
    llm = StubLLM({"summary_markdown": "never"})
    out = await ResearchBriefService(session, exec_a).summary(
        "accounts", w.account_a1.id, llm=llm
    )
    assert out["decision_id"] is None and llm.prompts == []
    assert "Key figures" in out["text"]


async def test_summary_is_gated_like_the_brief(session, researched, actor_for):
    w, _, _ = researched
    exec_a = actor_for(w.user_exec_a)
    llm = StubLLM({"summary_markdown": "never"})
    with pytest.raises(NotFound):  # cross-region
        await ResearchBriefService(session, actor_for(w.user_pre_sales_a2)).summary(
            "accounts", w.account_a1.id, llm=llm
        )
    await _switch(session, exec_a, False)
    with pytest.raises(NotFound):  # switch off
        await ResearchBriefService(session, exec_a).summary(
            "accounts", w.account_a1.id, llm=llm
        )
    assert llm.prompts == []


# ── what the shown run could look at (Review Focus 5) ──────────────────────


async def _rerun(session, actor, subject, sources):
    run = await ResearchRunner(
        session, actor, sources=sources, llm=StubLLM(NORTHWIND.payload)
    ).run(subject.id, trigger="on_demand")
    assert run.status == "done", run.note
    return run


def _sec_only() -> FakeSources:
    """SEC EDGAR connected, Exa not: the filer's own profile is the only page."""
    from tests.integration.research_doubles import hit, page

    profile = page(
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=320193",
        "SEC EDGAR: Northwind Freight Group Inc. company profile",
        "Northwind Freight Group Inc. Business address 1 Dock Road, Wilmington DE.",
        date(2026, 4, 30), service="sec",
    )
    return FakeSources(
        {}, [hit("Northwind Freight Group Inc.", "320193")],
        hit_pages={"320193": [profile]}, services=("sec",),
    )


async def test_services_missing_come_from_the_run_shown_not_todays_config(
    session, researched, actor_for, monkeypatch
):
    from src.integrations import research_sources

    w, subject, _ = researched
    exec_a = actor_for(w.user_exec_a)
    run = await _rerun(session, exec_a, subject, _sec_only())  # Exa not connected then
    assert run.missing_services == ["exa"]

    async def _both(_session, _org_id):  # today the org has both connected
        return FakeSources({}, services=("exa", "sec"))

    monkeypatch.setattr(research_sources, "live_sources_for_org", _both)
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["researched"]["run_id"] == run.id
    assert b["services_missing"] == ["Exa"]


async def test_an_old_runs_companies_house_gap_is_no_longer_shown(
    session, researched, actor_for
):
    """A run from before Companies House was removed still carries it in
    `missing_services`; the brief names only what can be connected today."""
    w, _, run = researched
    exec_a = actor_for(w.user_exec_a)
    run.missing_services = ["companies_house"]
    await session.flush()
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["researched"]["run_id"] == run.id
    assert b["services_missing"] == []
    assert b["about_company"]["not_found"]  # the web was searched: not found stands

    run.missing_services = ["exa", "companies_house"]
    await session.flush()
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["services_missing"] == ["Exa"]


async def test_a_run_without_exa_never_says_looked_for_not_found(
    session, researched, actor_for
):
    w, subject, _ = researched
    exec_a = actor_for(w.user_exec_a)
    run = await _rerun(session, exec_a, subject, _sec_only())
    assert run.missing_services == ["exa"]
    b = await ResearchBriefService(session, exec_a).brief("accounts", w.account_a1.id)
    assert b["researched"]["run_id"] == run.id
    assert b["services_missing"] == ["Exa"]
    assert b["about_company"]["not_found"] == []
    assert b["news"]["not_found"] is None
    slots = {s["key"]: s for s in b["at_a_glance"]}
    # Only "Who we know there" — our own records — was really looked at.
    assert {k for k, s in slots.items() if s["looked_for"]} <= {"who_we_know"}


async def test_an_unusable_summary_reply_is_still_on_the_ledger(
    session, researched, actor_for
):
    w, _, run = researched
    exec_a = actor_for(w.user_exec_a)

    async def claude_spent() -> Decimal:
        rows = (
            await session.execute(
                select(ResearchCost.amount_usd)
                .where(ResearchCost.run_id == run.id, ResearchCost.service == "claude")
            )
        ).scalars().all()
        return sum(rows, Decimal("0"))

    before = await claude_spent()
    out = await ResearchBriefService(session, exec_a).summary(
        "accounts", w.account_a1.id,
        llm=StubLLM({"summary_markdown": ""}, cost_usd=Decimal("0.05")),
    )
    assert out["decision_id"] is None  # the deterministic read
    assert await claude_spent() == before + Decimal("0.05")

    class CutOff(StubLLM):
        async def complete(self, **kw):
            from dataclasses import replace

            return replace(await super().complete(**kw), stop_reason="max_tokens")

    out = await ResearchBriefService(session, exec_a).summary(
        "accounts", w.account_a1.id,
        llm=CutOff({"summary_markdown": "A half"}, cost_usd=Decimal("0.07")),
    )
    assert out["decision_id"] is None
    assert await claude_spent() == before + Decimal("0.12")


# ── The account page's snapshot: what they do + key figures, read only ──────


async def test_the_glance_shows_what_they_do_and_the_key_figures(session, researched, actor_for):
    w, _, _ = researched
    out = await ResearchBriefService(session, actor_for(w.user_rep_a1)).glance(w.account_a1.id)
    assert out["researched"] is True
    assert out["what_they_do"]["value"].startswith("Pallet distribution")
    assert out["what_they_do"]["source"]["url"].startswith("https://")
    figures = {f["field"]: f for f in out["key_figures"]}
    assert figures["staff"]["value"] == "1,340"
    assert all(f["source"]["url"].startswith("https://") for f in figures.values())


async def test_the_glance_never_starts_research(session, seeded_world, actor_for):
    w = seeded_world
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, True)
    out = await ResearchBriefService(session, exec_a).glance(w.account_a2.id)
    assert out == {"researched": False, "what_they_do": None, "key_figures": []}
    subjects = (await session.execute(
        select(ResearchSubject).where(ResearchSubject.account_id == w.account_a2.id)
    )).scalars().all()
    assert subjects == []


async def test_the_glance_is_gated_like_the_brief(session, researched, actor_for):
    w, _, _ = researched
    with pytest.raises(NotFound):
        await ResearchBriefService(session, actor_for(w.user_pre_sales_a2)).glance(w.account_a1.id)
    exec_a = actor_for(w.user_exec_a)
    await _switch(session, exec_a, False)
    with pytest.raises(NotFound):
        await ResearchBriefService(session, exec_a).glance(w.account_a1.id)
