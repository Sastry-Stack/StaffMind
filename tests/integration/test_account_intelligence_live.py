"""Market intelligence survives approval.

AGT-01 has always come back with employee counts, named decision-makers,
recent news and the source URLs behind them. Only `industry` and
`revenue_band` had anywhere to go — everything else was rendered once in the
drawer and discarded when it closed, so research the org paid for was thrown
away every single run.

What these pin:
  * The company FIELDS land on the account (employee_count included, whose
    column existed and was simply never written).
  * The market INTELLIGENCE lands in `account_intelligence`, one current row
    per account, upserted — a re-run replaces the picture rather than stacking
    duplicates.
  * A run that found NOTHING writes NO row. An empty row would claim we looked
    and found nothing, when we may not have looked at all.
  * `web_search_used` is stored as given. "We looked this up" and "we
    remembered it" deserve different trust and the difference is never hidden.
  * Iron Rule 4 rides the account read: another org's account is a 404, so
    intelligence cannot leak across tenants.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.account_intelligence import AccountIntelligence
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.agent_decision_service import AgentDecisionService

pytestmark = pytest.mark.integration


async def _approve_run(session, actor, org_id, account, **output):
    """Drive the REAL chain: an AGT-01 decision, approved by a human, which
    submits apply_enrichment through the engine. Calling the engine directly
    would skip the payload construction that used to drop these fields — which
    is the defect under test."""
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
    """The column existed all along; the intent never wrote it."""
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

    # A second run REPLACES the picture — one current row per account, not a
    # pile of stale ones the UI would have to reconcile.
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
    # Stored as given: this run did NOT search, and the row says so.
    assert rows[0].web_search_used is False


@pytest.mark.asyncio
async def test_a_run_that_found_nothing_writes_no_row(
    session, seeded_world, actor_for
):
    """Absence of research and research that found nothing are different
    claims. We cannot tell them apart from an empty result, so an empty result
    writes nothing rather than asserting the stronger one."""
    w = seeded_world
    await _approve_run(session, actor_for(w.user_exec_a), w.org_a.id, w.account_a2,
                       industry="Manufacturing")
    assert await _intel(session, w.org_a.id, w.account_a2.id) is None


@pytest.mark.asyncio
async def test_model_shapes_are_coerced_not_trusted(
    session, seeded_world, actor_for
):
    """The model returns news as a string as often as a list of objects, and
    headcount as "about 5,000". Losing a real headline because it arrived as a
    string would discard research; storing "about 5,000" as a number nobody
    stated would invent one."""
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
    assert row.sources == ["https://example.com/a"]  # de-duplicated


@pytest.mark.asyncio
async def test_an_unstated_headcount_stays_unstated(
    session, seeded_world, actor_for
):
    """"unknown" and "50-200" are not numbers. Writing one anyway would put a
    figure on the account that no source ever gave."""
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
    """The H-4 guard must survive the widening: an agent that could not
    determine a value explains itself in prose, and that sentence is not a
    value."""
    w = seeded_world
    # Industry is a catalog FK since 2026-08-25 — prose must not create a
    # catalog row either, so the FK is what has to stay untouched.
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
    """The live failure of 2026-08-19.

    `_ApplyEnrichmentPayload.industry` was bounded at 100 characters, so an
    agent that returned a 140-character industry string failed Pydantic
    validation and the ENTIRE payload was rejected with a 422 — losing the
    employee count, the revenue band, and eight decision-makers, seven
    headlines and twelve sources alongside it. From the UI it looked like
    "Accept & apply does nothing".

    Per-field judgement belongs in the handler, which already has it: the
    verbose industry is skipped as prose-not-a-value, and everything else
    still lands. A field the agent got wrong must cost that field, never the
    run.
    """
    w = seeded_world
    verbose = (
        "Textiles & Apparel Manufacturing — industrial threads, yarns, zips, "
        "trims, structural footwear components, and performance materials"
    )
    assert len(verbose) > 100  # the exact shape that used to 422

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
    # The verbose field is skipped — it is prose, not a value. Since industry
    # became a catalog FK (2026-08-25) the proof is twofold: the account is not
    # pointed at it, AND no catalog row was created for that sentence (a
    # find-or-create that ran on prose would pollute the shared list for
    # everyone, which is worse than the original bug).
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
    # Everything else survived, which is the whole point.
    assert w.account_a1.employee_count == 19000
    assert w.account_a1.revenue_band.value == "over_1b"
    row = await _intel(session, w.org_a.id, w.account_a1.id)
    assert row is not None
    assert row.decision_makers[0]["name"] == "David Paja"
    assert len(row.recent_news) == 1
    assert len(row.sources) == 1
