
from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.account_intelligence import AccountIntelligence
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.agent_decision_service import AgentDecisionService

pytestmark = pytest.mark.integration


async def _approve_run(session, actor, org_id, account, **output):
    decision = AgentDecision(
        org_id=org_id,
        agent_id="AGT-01",
        agent_version="v1",
        linked_entity_type="accounts",
        linked_entity_id=account.id,
        triggered_by="test",
        input_summary="enrich account",
        output={**output, "_meta": {"account_id": str(account.id),
                                    "web_search_used": output.pop("_web", True)}},
        confidence=0.5,
        rationale="enrichment run",
        latency_ms=1,
        llm_provider="mock",
        hitl_status=HitlStatus.PENDING,
    )
    session.add(decision)
    await session.flush()
    await AgentDecisionService(session, actor).approve(decision.id)
    return decision


async def _intel(session, org_id, account_id):
    return (
        await session.execute(
            select(AccountIntelligence)
            .where(AccountIntelligence.org_id == org_id)
            .where(AccountIntelligence.account_id == account_id)
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_employee_count_now_lands_on_the_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    await _approve_run(session, actor_for(w.user_exec_a), w.org_a.id, w.account_a1,
                       employee_count=4200)
    await session.refresh(w.account_a1)
    assert w.account_a1.employee_count == 4200


@pytest.mark.asyncio
async def test_intelligence_is_persisted_and_re_runs_replace_it(
    session, seeded_world, actor_for
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)

    await _approve_run(
        session, actor, w.org_a.id, w.account_a1,
        decision_makers=[{"name": "A Person", "title": "CIO"}],
        recent_news=[{"headline": "Acme raises $40m"}],
        sources=["https://example.com/a"],
    )
    row = await _intel(session, w.org_a.id, w.account_a1.id)
    assert row is not None
    assert row.decision_makers[0]["name"] == "A Person"
    assert row.recent_news[0]["headline"] == "Acme raises $40m"
    assert row.sources == ["https://example.com/a"]
    assert row.web_search_used is True
    assert row.captured_at is not None
    assert row.source_agent == "AGT-01"
    first_id = row.id

    await _approve_run(
        session, actor, w.org_a.id, w.account_a1,
        decision_makers=[{"name": "B Person", "title": "CTO"}],
        sources=["https://example.com/b"],
        _web=False,
    )
    rows = (
        await session.execute(
            select(AccountIntelligence).where(
                AccountIntelligence.account_id == w.account_a1.id
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].id == first_id
    assert rows[0].decision_makers[0]["name"] == "B Person"
    assert rows[0].web_search_used is False


@pytest.mark.asyncio
async def test_a_run_that_found_nothing_writes_no_row(
    session, seeded_world, actor_for
):
    w = seeded_world
    await _approve_run(session, actor_for(w.user_exec_a), w.org_a.id, w.account_a2,
                       industry="Manufacturing")
    assert await _intel(session, w.org_a.id, w.account_a2.id) is None


@pytest.mark.asyncio
async def test_model_shapes_are_coerced_not_trusted(
    session, seeded_world, actor_for
):
    w = seeded_world
    await _approve_run(
        session, actor_for(w.user_exec_a), w.org_a.id, w.account_a1,
        employee_count="about 5,000",
        recent_news="Acme opens Dublin office",
        sources=["https://example.com/a", "https://example.com/a"],
    )
    await session.refresh(w.account_a1)
    assert w.account_a1.employee_count == 5000
    row = await _intel(session, w.org_a.id, w.account_a1.id)
    assert row.recent_news == [{"headline": "Acme opens Dublin office"}]
    assert row.sources == ["https://example.com/a"]


@pytest.mark.asyncio
async def test_an_unstated_headcount_stays_unstated(
    session, seeded_world, actor_for
):
    w = seeded_world
    before = w.account_a2.employee_count
    await _approve_run(session, actor_for(w.user_exec_a), w.org_a.id, w.account_a2,
                       employee_count="unknown", industry="Logistics")
    await session.refresh(w.account_a2)
    assert w.account_a2.employee_count == before


@pytest.mark.asyncio
async def test_prose_is_still_never_written_into_a_field(
    session, seeded_world, actor_for
):
    w = seeded_world
    before = w.account_a1.industry_type_id
    await _approve_run(
        session, actor_for(w.user_exec_a), w.org_a.id, w.account_a1,
        industry="Multiple ambiguous matches found: (1) Acme Corp (2) Acme Ltd",
        sources=["https://example.com/x"],
    )
    await session.refresh(w.account_a1)
    assert w.account_a1.industry_type_id == before


@pytest.mark.asyncio
async def test_one_verbose_field_does_not_discard_the_whole_run(
    session, seeded_world, actor_for
):
    w = seeded_world
    verbose = (
        "Textiles & Apparel Manufacturing — industrial threads, yarns, zips, "
        "trims, structural footwear components, and performance materials"
    )
    assert len(verbose) > 100

    await _approve_run(
        session, actor_for(w.user_exec_a), w.org_a.id, w.account_a1,
        industry=verbose,
        employee_count=19000,
        revenue_band="over_1b",
        decision_makers=[{"name": "David Paja", "title": "Group CEO"}],
        recent_news=[{"headline": "Coats releases 2025 sustainability report"}],
        sources=["https://www.coats.com/en/about/who-we-are"],
    )
    await session.refresh(w.account_a1)
    from sqlalchemy import func as _func

    from src.models.industry_type import IndustryType
    prose_rows = (
        await session.execute(
            select(_func.count()).select_from(IndustryType)
            .where(IndustryType.name.ilike("Textiles & Apparel Manufacturing —%"))
        )
    ).scalar_one()
    assert prose_rows == 0
    assert w.account_a1.industry_type_id is None
    assert w.account_a1.employee_count == 19000
    assert w.account_a1.revenue_band.value == "over_1b"
    row = await _intel(session, w.org_a.id, w.account_a1.id)
    assert row is not None
    assert row.decision_makers[0]["name"] == "David Paja"
    assert len(row.recent_news) == 1
    assert len(row.sources) == 1
