"""Live-Postgres — Agent Ops activity feed (the observability "Runs" list).

The Agent Ops cockpit needs a paginated, real feed of individual agent
runs (AgentDecision rows), filterable by agent and HITL status over a
rolling window. This is pure observability over EXISTING rows — it never
fabricates data and NEVER exposes confidence (H-3 / F-15: confidence is
3 uncalibrated constants, never displayed).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.agent_telemetry_service import AgentTelemetryService

pytestmark = pytest.mark.integration


def _decision(w, *, agent_id, status, when, latency=100, cost="0.01", provider="mock"):
    return AgentDecision(
        org_id=w.org_a.id,
        agent_id=agent_id,
        agent_version="v1",
        triggered_by="test",
        input_summary=f"{agent_id} run",
        output={"note": "x"},
        confidence=0.85,
        rationale="ran",
        latency_ms=latency,
        llm_provider=provider,
        llm_cost_usd=Decimal(cost),
        hitl_status=status,
        created_at=when,
    )


@pytest.mark.asyncio
async def test_list_activity_returns_real_rows_newest_first_no_confidence(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-01", status=HitlStatus.APPROVED, when=now - timedelta(hours=2)),
        _decision(w, agent_id="AGT-05", status=HitlStatus.PENDING, when=now - timedelta(minutes=5)),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.list_activity(window_days=30, limit=50, offset=0)

    assert out["total"] == 2
    items = out["items"]
    assert len(items) == 2
    # Newest first.
    assert items[0]["agent_id"] == "AGT-05"
    assert items[1]["agent_id"] == "AGT-01"
    # Registry name joined for display.
    assert items[0]["agent_name"] == "Meeting Note Extraction"
    assert items[1]["agent_name"] == "Account & Contact Enrichment"
    # Real fields present.
    assert items[0]["hitl_status"] == "pending"
    assert items[1]["latency_ms"] == 100
    # HARD RULE — confidence is NEVER exposed.
    assert "confidence" not in items[0]
    assert "confidence" not in items[1]


@pytest.mark.asyncio
async def test_list_activity_window_excludes_old_rows(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-01", status=HitlStatus.APPROVED, when=now - timedelta(days=2)),
        _decision(w, agent_id="AGT-01", status=HitlStatus.APPROVED, when=now - timedelta(days=40)),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.list_activity(window_days=7)
    assert out["total"] == 1  # the 40-day-old row is outside the window


@pytest.mark.asyncio
async def test_list_activity_filters_by_agent_and_status(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-01", status=HitlStatus.APPROVED, when=now - timedelta(hours=1)),
        _decision(w, agent_id="AGT-01", status=HitlStatus.PENDING, when=now - timedelta(hours=1)),
        _decision(w, agent_id="AGT-05", status=HitlStatus.PENDING, when=now - timedelta(hours=1)),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    by_agent = await svc.list_activity(window_days=30, agent_id="AGT-01")
    assert by_agent["total"] == 2
    assert all(i["agent_id"] == "AGT-01" for i in by_agent["items"])

    by_status = await svc.list_activity(window_days=30, status="pending")
    assert by_status["total"] == 2
    assert all(i["hitl_status"] == "pending" for i in by_status["items"])


@pytest.mark.asyncio
async def test_list_activity_is_leadership_only(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AgentTelemetryService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await svc.list_activity(window_days=30)


# ── Telemetry keying: dotted skill-run ids attribute to the rostered agent ──
# Regression for the Agent Ops undercount — specialists (Scribe/Coach/Controller/
# StaffMind) log AgentDecision under a dotted namespace, not their AGT-code. Before
# the fix they read a permanent, false "0 runs" and their cost was dropped.

@pytest.mark.asyncio
async def test_summary_attributes_dotted_skill_run_ids_to_agent(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    # Deal Coach (AGT-COACH) logs under "deal_coach.assess"; Scribe (AGT-05)
    # under "scribe.draft_follow_up"; StaffMind (AGT-10) under both its code and
    # "ask_staffmind.draft_follow_up".
    session.add_all([
        _decision(w, agent_id="deal_coach.assess", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(hours=1), latency=0, cost="0.02"),
        _decision(w, agent_id="deal_coach.assess", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(hours=2), latency=0, cost="0.03"),
        _decision(w, agent_id="scribe.draft_follow_up", status=HitlStatus.PENDING,
                  when=now - timedelta(hours=1), latency=0, cost="0.01"),
        _decision(w, agent_id="AGT-10", status=HitlStatus.APPROVED,
                  when=now - timedelta(hours=1), latency=120, cost="0.05"),
        _decision(w, agent_id="ask_staffmind.draft_follow_up", status=HitlStatus.PENDING,
                  when=now - timedelta(hours=3), latency=0, cost="0.01"),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    coach = await svc.summary_for_agent("AGT-COACH", window_days=30)
    scribe = await svc.summary_for_agent("AGT-05", window_days=30)
    staffmind = await svc.summary_for_agent("AGT-10", window_days=30)

    assert coach["invocations"] == 2          # was 0 before the keying fix
    assert scribe["invocations"] == 1          # was 0
    assert staffmind["invocations"] == 2          # AGT-10 + ask_staffmind.* both count
    # Cost is attributed too (was dropped from the org total before).
    assert Decimal(coach["total_cost_usd"]) == Decimal("0.05")  # 0.02 + 0.03


@pytest.mark.asyncio
async def test_median_latency_is_measured_only_not_a_fake_zero(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    # Embedded-service rows carry latency_ms=0 (unmeasured). The median must be
    # an honest "—" (None), never a fabricated 0 ms.
    session.add_all([
        _decision(w, agent_id="deal_coach.assess", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(hours=1), latency=0),
        _decision(w, agent_id="deal_coach.assess", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(hours=2), latency=0),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    coach = await svc.summary_for_agent("AGT-COACH", window_days=30)
    assert coach["invocations"] == 2
    assert coach["p50_latency_ms"] is None     # honest absence, not 0
    assert coach["p95_latency_ms"] is None


@pytest.mark.asyncio
async def test_activity_resolves_dotted_id_to_friendly_agent_name(
    session, seeded_world, actor_for
):
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="deal_coach.assess", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(minutes=5)),
        _decision(w, agent_id="platform", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(minutes=10)),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.list_activity(window_days=30)
    by_id = {i["agent_id"]: i["agent_name"] for i in out["items"]}
    # Dotted id → rostered agent's friendly name (not the raw "deal_coach.assess").
    assert by_id["deal_coach.assess"] == "Deal Coach"
    # An unrostered id falls back to the raw string — honest, never mis-attributed.
    assert by_id["platform"] == "platform"


# ── usage_series: the trend behind the Agent Ops chart ───────────────────────
# Added 2026-08-26. Before this, every read on the service returned ONE
# aggregate per agent for the whole window, so a chart was impossible without
# paging the activity feed and bucketing in the browser — which caps silently.


@pytest.mark.asyncio
async def test_usage_series_buckets_by_day_and_fills_the_gaps(
    session, seeded_world, actor_for
):
    """A gap-free axis is the point of a trend: a quiet fortnight must LOOK
    quiet, so empty buckets are emitted as zeros rather than omitted."""
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                  when=now - timedelta(days=1), cost="0.02"),
        _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                  when=now - timedelta(days=1), cost="0.03"),
        _decision(w, agent_id="AGT-14", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(days=5), cost="0.01"),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.usage_series(window_days=7)

    assert out["bucket"] == "day"
    # One bucket per day across the window — no holes.
    assert len(out["points"]) >= 7
    assert out["total_runs"] == 3
    assert Decimal(out["total_cost_usd"]) == Decimal("0.06")

    with_runs = [p for p in out["points"] if p["runs"]]
    assert len(with_runs) == 2, "two distinct days had activity"
    assert any(p["runs"] == 2 for p in with_runs), "the two same-day runs share a bucket"
    # Every other bucket is an explicit zero, not a missing key.
    assert all("runs" in p and "cost_usd" in p for p in out["points"])


@pytest.mark.asyncio
async def test_usage_series_switches_to_hourly_for_a_short_window(
    session, seeded_world, actor_for
):
    """A one-day window bucketed by day is a single bar, which is not a chart.
    The server picks the bucket and SAYS which, so the UI never re-derives it."""
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                  when=now - timedelta(hours=2), cost="0.01"),
        _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                  when=now - timedelta(hours=6), cost="0.01"),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.usage_series(window_days=1)
    assert out["bucket"] == "hour"
    assert len(out["points"]) >= 24, "an hourly day is ~24 buckets"
    assert out["total_runs"] == 2

    wide = await svc.usage_series(window_days=30)
    assert wide["bucket"] == "day"


@pytest.mark.asyncio
async def test_usage_series_totals_agree_with_the_points(
    session, seeded_world, actor_for
):
    """The KPI card and the chart read the same window; if the header total and
    the plotted points disagree, one of them is lying to the user."""
    w = seeded_world
    now = datetime.now(UTC)
    session.add_all([
        _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                  when=now - timedelta(days=2), cost="0.0123"),
        _decision(w, agent_id="AGT-14", status=HitlStatus.NOT_REQUIRED,
                  when=now - timedelta(days=3), cost="0.0456"),
    ])
    await session.flush()

    svc = AgentTelemetryService(session, actor_for(w.user_exec_a))
    out = await svc.usage_series(window_days=30)
    assert out["total_runs"] == sum(p["runs"] for p in out["points"])
    assert Decimal(out["total_cost_usd"]) == sum(
        (Decimal(p["cost_usd"]) for p in out["points"]), Decimal("0")
    )


@pytest.mark.asyncio
async def test_usage_series_is_org_scoped_and_leadership_only(
    session, seeded_world, actor_for
):
    w = seeded_world
    with pytest.raises(PermissionDenied):
        await AgentTelemetryService(
            session, actor_for(w.user_rep_a1)
        ).usage_series(window_days=7)

    # Another org's runs never appear in this org's trend.
    now = datetime.now(UTC)
    other = _decision(w, agent_id="AGT-03", status=HitlStatus.APPROVED,
                      when=now - timedelta(days=1), cost="9.99")
    other.org_id = w.org_b.id
    session.add(other)
    await session.flush()

    out = await AgentTelemetryService(
        session, actor_for(w.user_exec_a)
    ).usage_series(window_days=7)
    assert Decimal(out["total_cost_usd"]) < Decimal("9.99")
