"""Live-Postgres integration tests — MISSION-003 Ask StaffMind.

Under the dev mock LLM (non-JSON output) the service must take its honest
paths — clarify, never guess — which makes these tests deterministic. The
confirm path proves conversation → engine → real work.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, NotFound
from src.models.activity_transcript import ActionItem
from src.models.staffmind_session import StaffMindMessage
from src.services.ask_staffmind_service import AskStaffMindService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="StaffMind",
        code=f"CND-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"StaffMind-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("75000"),
    )


@pytest.mark.asyncio
async def test_sessions_are_strictly_personal(session, seeded_world, actor_for):
    rep1 = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    rep2 = AskStaffMindService(session, actor_for(seeded_world.user_rep_a2))
    s = await rep1.create_session()
    assert any(x.id == s.id for x in await rep1.list_sessions())
    assert all(x.id != s.id for x in await rep2.list_sessions())
    with pytest.raises(NotFound):
        await rep2.get_session(s.id)


@pytest.fixture
def legacy_pipeline(monkeypatch):
    """Pin the turn to the LEGACY plan→retrieve→compose path — the retained,
    flag-gated ROLLBACK (ADR-009). The runtime is the default now; these two
    tests validate that the rollback path still behaves correctly. The
    runtime path's clarify/degraded equivalents live in
    test_staffmind_runtime_live.py."""
    from src.core import config as core_config

    monkeypatch.setenv("STAFFMIND_RUNTIME_ENABLED", "false")
    core_config.get_settings.cache_clear()
    yield
    core_config.get_settings.cache_clear()


@pytest.mark.asyncio
async def test_turn_with_unparseable_llm_takes_honest_clarify_path(
    session, seeded_world, actor_for, monkeypatch, legacy_pipeline
):
    """The planner LLM returns non-JSON → the plan is unparseable → the turn
    MUST degrade to CLARIFY ('rephrase') with zero citations and zero fabricated
    claims. This is DISTINCT from an AI outage (mode='degraded', see the
    provider-unavailable test) — here the model answered, just not parseably."""
    import src.integrations.llm as llm_mod

    class _GarbageResp:
        content = "Sure — you should look at your pipeline."  # not JSON

    class _GarbageClient:
        async def complete(self, *a, **k):
            return _GarbageResp()

    monkeypatch.setattr(llm_mod, "get_llm_client", lambda: _GarbageClient())

    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="What should I focus on today?")
    assert msg.role == "assistant"
    assert msg.citations == []  # nothing retrieved → nothing citable
    assert msg.tool_trace and msg.tool_trace.get("mode") == "clarify"
    assert "couldn't map" in msg.content.lower() or "your own" in msg.content.lower()
    # Both turns persisted, session titled from the first user message.
    history = await svc.get_messages(s.id)
    assert [m.role for m in history] == ["user", "assistant"]
    assert (await svc.get_session(s.id)).title.startswith("What should I focus")


@pytest.mark.asyncio
async def test_turn_when_ai_provider_unavailable_says_so_honestly(
    session, seeded_world, actor_for, monkeypatch, legacy_pipeline
):
    """DegradedMode (AI provider unreachable — e.g. no ANTHROPIC_API_KEY) must
    NOT be reported as 'rephrase' — that blames the user for an infra outage.
    It surfaces an honest 'temporarily unavailable' message, cites nothing,
    executes nothing, and marks the trace mode='degraded' so the outage is
    observable (distinct from a genuine clarify)."""
    import src.integrations.llm as llm_mod
    from src.core.exceptions import DegradedMode

    class _DownClient:
        async def complete(self, *a, **k):
            raise DegradedMode("ANTHROPIC_API_KEY not configured.")

    monkeypatch.setattr(llm_mod, "get_llm_client", lambda: _DownClient())

    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text="What should I focus on today?")

    assert msg.role == "assistant"
    assert msg.citations == []
    assert msg.proposed_action is None
    assert msg.tool_trace and msg.tool_trace.get("mode") == "degraded"
    assert "unavailable" in msg.content.lower()
    # The cardinal sin this fixes: never tell the user to rephrase during an outage.
    assert "rephrase" not in msg.content.lower()


@pytest.mark.asyncio
async def test_leadership_tools_refuse_a_rep_with_honest_row_not_data(
    session, seeded_world, actor_for
):
    """RBAC: a rep who reaches a leadership-only surface (revenue review /
    briefing, customer briefing, operations review) gets an honest
    'leadership surface' refusal row — NEVER leadership data. The gate lives in
    the tool dispatch (role-checked), so it holds regardless of what the LLM
    planner selects."""
    from src.services.agent_read_tools import AgentReadTools

    rep = AgentReadTools(session, actor_for(seeded_world.user_rep_a1))
    for tool_name in (
        "_tool_revenue_review",
        "_tool_revenue_briefing",
        "_tool_customer_briefing",
        "_tool_operations_review",
    ):
        rows = await getattr(rep, tool_name)({})
        assert len(rows) == 1, f"{tool_name} should return exactly one refusal row"
        assert "leadership_only" in str(rows[0].get("cite", "")), (
            f"{tool_name} must refuse a rep with a leadership_only row, got {rows[0]}"
        )


@pytest.mark.asyncio
async def test_confirm_create_task_executes_through_engine(
    session, seeded_world, actor_for, opp_a1
):
    """Conversation becomes execution: a proposed create_task, once confirmed,
    exists as a real task via the Action Execution Engine — fully audited."""
    rep = seeded_world.user_rep_a1
    svc = AskStaffMindService(session, actor_for(rep))
    s = await svc.create_session()
    msg = StaffMindMessage(
        org_id=seeded_world.org_a.id,
        session_id=s.id,
        role="assistant",
        content="I can create that task for you.",
        citations=[],
        proposed_action={
            "action": "create_task",
            "args": {
                "title": "Send the revised proposal",
                "opportunity_id": str(opp_a1.id),
            },
            "preview": "Create task: Send the revised proposal",
        },
    )
    session.add(msg)
    await session.flush()

    outcome = await svc.confirm_action(msg.id)
    assert outcome["status"] == "executed"
    tasks = (
        (
            await session.execute(
                select(ActionItem).where(
                    ActionItem.opportunity_id == opp_a1.id,
                    ActionItem.description == "Send the revised proposal",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(tasks) == 1
    # Double-confirm is refused — no duplicate work.
    with pytest.raises(Conflict, match="already confirmed"):
        await svc.confirm_action(msg.id)


@pytest.mark.asyncio
async def test_confirm_on_foreign_message_is_refused(
    session, seeded_world, actor_for, opp_a1
):
    rep1_svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await rep1_svc.create_session()
    msg = StaffMindMessage(
        org_id=seeded_world.org_a.id,
        session_id=s.id,
        role="assistant",
        content="…",
        citations=[],
        proposed_action={
            "action": "create_task",
            "args": {"title": "X", "opportunity_id": str(opp_a1.id)},
        },
    )
    session.add(msg)
    await session.flush()
    rep2_svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a2))
    with pytest.raises(NotFound):
        await rep2_svc.confirm_action(msg.id)


@pytest.mark.asyncio
async def test_meeting_recap_tool_reads_mission002_memory(
    session, seeded_world, actor_for, opp_a1
):
    """The Scribe's persisted summary is retrievable, correctly cited."""
    from datetime import UTC, datetime

    from src.models.activity_transcript import (
        Activity,
        ActivityType,
        MeetingTranscript,
        RecordingProvider,
        TranscriptProcessed,
    )

    t = MeetingTranscript(
        org_id=seeded_world.org_a.id,
        meeting_id=f"m-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.FIREFLIES,
        recorded_at=datetime.now(UTC),
        participants={"raw": []},
        transcript_text="…",
        consent_captured=True,
        processed_status=TranscriptProcessed.PROCESSED,
        summary_json={"summary_markdown": "Agreed to a technical deep-dive next week."},
    )
    session.add(t)
    await session.flush()
    session.add(
        Activity(
            org_id=seeded_world.org_a.id,
            activity_type=ActivityType.MEETING,
            opportunity_id=opp_a1.id,
            transcript_id=t.id,
            subject="Customer meeting",
            occurred_at=datetime.now(UTC),
        )
    )
    await session.flush()

    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    rows = await svc._run_tool(s, "meeting_recap", {"opportunity_id": str(opp_a1.id)})
    cites = {r["cite"] for r in rows}
    assert f"transcript:{t.id}" in cites
    assert any("deep-dive" in str(r.get("detail", "")) for r in rows)


@pytest.mark.asyncio
async def test_unanchored_meeting_recap_names_the_deal_of_every_meeting(
    session, seeded_world, actor_for, offering_a, opp_a1
):
    """C4 (live ladder 2026-07-27) — a wrong-deal answer is worse than none.

    Asked about one account with NO deal anchor, the tool returned rows labelled
    only "Meeting <date>". An exec asking about TechCorp was handed a different
    account's commitment as if it were TechCorp's. Every row must name the deal
    it belongs to, and the un-anchored set must declare its own scope.
    """
    from datetime import UTC, datetime

    # A SECOND deal on a DIFFERENT account — the one whose meeting used to be
    # answered as the first account's. Same owner + region, because an
    # un-anchored recap only returns meetings on deals the asker owns.
    from src.models.account import Account
    from src.models.activity_transcript import (
        Activity,
        ActivityType,
        MeetingTranscript,
        RecordingProvider,
        TranscriptProcessed,
    )

    other_account = Account(
        org_id=seeded_world.org_a.id,
        name=f"Other Co {uuid.uuid4().hex[:4]}",
        normalized_name=f"other-{uuid.uuid4().hex[:6]}",
        region_id=seeded_world.region_a1.id,
        owner_user_id=seeded_world.user_rep_a1.id,
    )
    session.add(other_account)
    await session.flush()

    other = await OpportunityService(
        session, actor_for(seeded_world.user_rep_a1)
    ).create(
        name=f"OtherDeal-{uuid.uuid4().hex[:6]}",
        account_id=other_account.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("40000"),
    )

    made = {}
    for opp, note in ((opp_a1, "Cloud Foundations pricing"), (other, "FERPA appendix")):
        t = MeetingTranscript(
            org_id=seeded_world.org_a.id,
            meeting_id=f"m-{uuid.uuid4().hex[:8]}",
            provider=RecordingProvider.FIREFLIES,
            recorded_at=datetime.now(UTC),
            participants={"raw": []},
            transcript_text="…",
            consent_captured=True,
            processed_status=TranscriptProcessed.PROCESSED,
            summary_json={"summary_markdown": note},
        )
        session.add(t)
        await session.flush()
        session.add(
            Activity(
                org_id=seeded_world.org_a.id,
                activity_type=ActivityType.MEETING,
                opportunity_id=opp.id,
                transcript_id=t.id,
                subject="Customer meeting",
                occurred_at=datetime.now(UTC),
            )
        )
        made[opp.name] = t
    await session.flush()

    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    rows = await svc._run_tool(s, "meeting_recap", {})  # NO opportunity_id

    # The set says what it is, and that row is not citable evidence.
    scope = [r for r in rows if r.get("cite") == "meeting_recap:scope"]
    assert len(scope) == 1, "the un-anchored set must declare its own scope"
    assert scope[0].get("non_evidence") is True
    assert "ACROSS ALL" in scope[0]["detail"]

    # Every meeting row names its deal — no bare "Meeting <date>" to misattribute.
    meeting_rows = [r for r in rows if str(r.get("cite", "")).startswith("transcript:")]
    assert len(meeting_rows) >= 2
    for r in meeting_rows:
        assert r.get("deal"), f"row {r['cite']} does not name its deal"
        assert r["deal"] in r["label"], "the deal name must be visible in the label"

    # And the two deals' meetings are distinguishable from each other.
    by_cite = {r["cite"]: r for r in meeting_rows}
    assert by_cite[f"transcript:{made[opp_a1.name].id}"]["deal"] == opp_a1.name
    assert by_cite[f"transcript:{made[other.name].id}"]["deal"] == other.name


@pytest.mark.asyncio
async def test_count_by_stage_returns_open_value_per_currency(
    session, seeded_world, actor_for, offering_a
):
    """C3 (live ladder 2026-07-27) — "pipeline value by stage" said "nothing to
    report" for data plainly visible on the Opportunities page, because this
    shape returned counts only. Value comes back too, grouped PER CURRENCY and
    never added across them (FX honesty — converted totals belong to the
    Formula Library).
    """
    from src.models.opportunity import OppStage
    from src.services.pipeline_query import execute_query_plan

    actor = actor_for(seeded_world.user_rep_a1)
    op = OpportunityService(session, actor)
    for amount, ccy in ((Decimal("100000"), "USD"), (Decimal("50000"), "EUR")):
        o = await op.create(
            name=f"C3-{ccy}-{uuid.uuid4().hex[:6]}",
            account_id=seeded_world.account_a1.id,
            service_offering_id=offering_a.id,
            region_id=seeded_world.region_a1.id,
            tcv_currency=ccy,
            tcv_amount=amount,
        )
        o.stage = OppStage.PROPOSING
    await session.flush()

    out = await execute_query_plan(
        session, actor, {"service": "opportunities.count_by_stage"}
    )
    assert "error" not in out, out
    assert out["counts"], "the shape must still report counts"
    proposing = out["value_by_stage"][OppStage.PROPOSING.value]

    # Each currency kept separately — the raw-add mistake must not reappear.
    assert proposing["USD"] == 100000.0
    assert proposing["EUR"] == 50000.0
    assert set(out["currencies"]) >= {"EUR", "USD"}
    assert "NOT converted" in out["fx_note"]
    assert 150000.0 not in proposing.values(), "currencies were added together"


@pytest.mark.asyncio
async def test_summary_refuses_a_group_by_it_cannot_bucket(
    session, seeded_world, actor_for
):
    """C3b — the prompt once offered group_by=account, which fell through to a
    single bucket named "all": the grand total wearing one account's name. An
    unsupported dimension is refused, never collapsed.
    """
    from src.services.pipeline_query import execute_query_plan

    out = await execute_query_plan(
        session,
        actor_for(seeded_world.user_rep_a1),
        {"service": "opportunities.summary", "group_by": "account"},
    )
    assert "cannot group by" in out.get("error", "")
    assert "buckets" not in out, "a refusal must not also return a fake bucket"


@pytest.mark.asyncio
async def test_history_returns_the_most_recent_messages_not_the_first(
    session, seeded_world, actor_for
):
    """A long conversation must be remembered from its END.

    `get_messages` ordered ascending and then applied the limit, which returns
    the FIRST n rows. Past roughly a dozen exchanges the turn context froze at
    the opening of the chat and never saw anything recent — so StaffMind answered
    follow-ups using the start of the conversation, and the UI transcript showed
    the beginning of a long thread rather than its end.

    Thirty messages, a limit of twenty-four: the answer is messages 6..29.
    """
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()

    for i in range(30):
        session.add(
            StaffMindMessage(
                org_id=seeded_world.org_a.id,
                session_id=s.id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"m{i:02d}",
            )
        )
    await session.flush()

    rows = await svc.get_messages(s.id, limit=24)

    assert len(rows) == 24
    contents = [r.content for r in rows]
    # The NEWEST 24 — the first six are gone, not the last six.
    assert contents == [f"m{i:02d}" for i in range(6, 30)]
    # ...and still oldest-first, because that is reading order for a transcript
    # and for the model's conversation context alike.
    assert contents[0] == "m06"
    assert contents[-1] == "m29"


@pytest.mark.asyncio
async def test_history_below_the_limit_is_returned_whole_and_in_order(
    session, seeded_world, actor_for
):
    """The common case must be untouched by the newest-first selection."""
    svc = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await svc.create_session()
    for i in range(3):
        session.add(
            StaffMindMessage(
                org_id=seeded_world.org_a.id,
                session_id=s.id,
                role="user",
                content=f"m{i}",
            )
        )
    await session.flush()

    rows = await svc.get_messages(s.id, limit=24)
    assert [r.content for r in rows] == ["m0", "m1", "m2"]


@pytest.mark.asyncio
async def test_an_ambiguous_lookup_clears_the_anchor_instead_of_leaving_a_stale_deal(
    session, seeded_world, actor_for, offering_a
):
    """A question about deal B must never be answered about deal A.

    The anchor had one writer — a name lookup matching exactly one deal — and no
    way to clear it. So the FIRST deal named in a session answered every later
    deal-scoped question in it. Asked to compare three deals, StaffMind assessed the
    same one three times (and said so). An ambiguous search now clears it: no
    anchor is honest, a stale one is not.
    """
    from src.services.agent_read_tools import AgentReadTools
    from src.services.ask_staffmind_service import AskStaffMindService

    tag = uuid.uuid4().hex[:6]
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    only = await svc.create(
        name=f"Solo-{tag}", account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id, region_id=seeded_world.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("1000"),
    )
    for i in range(2):
        await svc.create(
            name=f"Twin-{tag}-{i}", account_id=seeded_world.account_a1.id,
            service_offering_id=offering_a.id, region_id=seeded_world.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
        )

    staffmind = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await staffmind.create_session()
    tools = AgentReadTools(session, actor_for(seeded_world.user_rep_a1))

    await tools._tool_opportunity_lookup(s, f"Solo-{tag}")
    assert (s.anchors or {}).get("opportunity") == str(only.id), "one match should anchor"

    # Now an ambiguous search. The previous deal must NOT survive it.
    rows = await tools._tool_opportunity_lookup(s, f"Twin-{tag}")
    assert len(rows) == 2, "the fixture should be ambiguous"
    assert "opportunity" not in (s.anchors or {}), (
        "an ambiguous search left the earlier deal anchored — the next question "
        "would have been answered about the wrong deal"
    )


@pytest.mark.asyncio
async def test_the_portfolio_question_cannot_be_captured_by_one_deal(
    session, seeded_world, actor_for, offering_a
):
    """"Which deals worry you most?" must rank the BOOK, whatever came before.

    `deal_assessment` treated an absent id as BOTH "the deal we were discussing"
    and "rank my open deals", so whichever deal a session touched first captured
    every later portfolio question — asked which deals were at risk, StaffMind
    assessed one deal three times. The ambiguity was the defect, so omitting the
    id now always means the whole book.
    """
    from src.services.agent_read_tools import AgentReadTools
    from src.services.ask_staffmind_service import AskStaffMindService

    tag = uuid.uuid4().hex[:6]
    opp = await OpportunityService(session, actor_for(seeded_world.user_rep_a1)).create(
        name=f"Anchored-{tag}", account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id, region_id=seeded_world.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("9000"),
    )
    staffmind = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await staffmind.create_session()
    tools = AgentReadTools(session, actor_for(seeded_world.user_rep_a1))

    # Anchor a deal the way a real conversation would.
    await tools._tool_opportunity_lookup(s, f"Anchored-{tag}")
    assert (s.anchors or {}).get("opportunity") == str(opp.id)

    rows = await tools._tool_deal_assessment(s, None)

    # Ranking rows carry `opportunity_id`; a single-deal read does not. An empty
    # ranking is a legitimate answer here (no assessed deal may score above 0) —
    # what must NOT happen is a single-deal read wearing the portfolio's name.
    assert all("Deal Coach read" != r.get("label") for r in rows), (
        "the portfolio question returned the anchored deal's own assessment"
    )
    assert not [r for r in rows if r.get("cite") == "anchor:scope"], (
        "the portfolio question inherited the anchor"
    )


@pytest.mark.asyncio
async def test_an_inherited_deal_is_declared_not_silently_assumed(
    session, seeded_world, actor_for, offering_a
):
    """When no deal is named, the answer must SAY which one it is about."""
    from src.services.agent_read_tools import AgentReadTools
    from src.services.ask_staffmind_service import AskStaffMindService

    tag = uuid.uuid4().hex[:6]
    opp = await OpportunityService(session, actor_for(seeded_world.user_rep_a1)).create(
        name=f"Anchored-{tag}", account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id, region_id=seeded_world.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("5000"),
    )
    staffmind = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await staffmind.create_session()
    tools = AgentReadTools(session, actor_for(seeded_world.user_rep_a1))

    await tools._tool_opportunity_lookup(s, f"Anchored-{tag}")
    rows = await tools._tool_opportunity_memory(s, None)  # no deal named

    notes = [r for r in rows if r.get("cite") == "anchor:scope"]
    assert notes, "an inherited deal was used with no declaration"
    assert notes[0]["non_evidence"] is True, "a caveat must never be citable as a fact"
    assert str(opp.id) in notes[0]["detail"]


@pytest.mark.asyncio
async def test_revenue_memory_declares_itself_historical(
    session, seeded_world, actor_for
):
    """Past reviews must not be readable as the present position.

    StaffMind answered a forecast-accuracy question from these rows and stated "no
    target was ever set", then recommended escalating it — while four targets
    existed and a live forecast returned a real gap. Each review was true on the
    day it was written; nothing in the rows said which day that was.
    """
    from src.models.revenue_review import RevenueReview
    from src.services.agent_read_tools import AgentReadTools

    session.add(RevenueReview(
        org_id=seeded_world.org_a.id, fiscal_year=2026, trigger="daily_cadence",
        narrative="No annual target is set, so gap-to-plan is undefined.",
        insights=[], metrics={}, evidence_refs=[],
    ))
    await session.flush()

    tools = AgentReadTools(session, actor_for(seeded_world.user_exec_a))
    rows = await tools._tool_revenue_memory({"fiscal_year": 2026})

    caveat = [r for r in rows if r.get("cite") == "revenue_memory:as_of"]
    assert caveat, "no standing caveat that these are snapshots"
    assert caveat[0]["non_evidence"] is True
    assert "revenue_review" in caveat[0]["detail"], "must name the tool that knows the present"

    reviews = [r for r in rows if str(r.get("cite", "")).startswith("review:")]
    assert reviews, "the review row is missing"
    for r in reviews:
        assert "as at" in r["label"].lower(), f"label does not date itself: {r['label']}"
        assert r["detail"].startswith("[Snapshot as at "), (
            "the narrative can be quoted without its label — the date must ride "
            "on the text the model reads"
        )
