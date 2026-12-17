
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.core.exceptions import NotFound
from src.models.activity_transcript import (
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
)
from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.services import contact_relationship_rules as rules
from src.services.contact_service import ContactService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _contact(session, w, account=None, **kw) -> Contact:
    c = Contact(
        org_id=w.org_a.id,
        account_id=(account or w.account_a1).id,
        first_name="Ada",
        last_name="Lovelace",
        email=f"ada-{uuid.uuid4().hex[:6]}@customer.test",
        **kw,
    )
    session.add(c)
    await session.flush()
    return c


def _act(w, contact, *, days_ago: float, kind=ActivityType.EMAIL, outcome=None, subject="Touch"):
    return Activity(
        org_id=w.org_a.id,
        activity_type=kind,
        subject=subject,
        occurred_at=datetime.now(UTC) - timedelta(days=days_ago),
        account_id=contact.account_id,
        contact_id=contact.id,
        call_outcome=outcome,
    )


@pytest.mark.asyncio
async def test_contact_with_no_logged_interaction_is_unestablished(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)

    out = await ContactService(session, rep).relationship_health(c.id)

    assert out["score"] is None
    assert out["band"] == rules.BAND_UNESTABLISHED
    assert out["factors"] == []
    assert "logged" in out["why"].lower()
    assert out["signals"]["total_interactions"] == 0
    assert out["last_interaction_at"] is None
    assert len(out["rubric"]) == len(rules.RUBRIC)


@pytest.mark.asyncio
async def test_a_hand_typed_last_interaction_date_is_not_scored_as_evidence(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    c.last_interaction_at = datetime.now(UTC) - timedelta(days=1)
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["score"] is None, "no activity row ⇒ still unestablished"


@pytest.mark.asyncio
async def test_signals_are_gathered_from_this_contact_s_own_rows(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    other = await _contact(session, w)

    session.add_all([
        _act(w, c, days_ago=3, kind=ActivityType.MEETING),
        _act(w, c, days_ago=10, kind=ActivityType.CALL, outcome="connected"),
        _act(w, c, days_ago=20, kind=ActivityType.CALL, outcome="voicemail"),
        _act(w, c, days_ago=40, kind=ActivityType.EMAIL),
        _act(w, c, days_ago=150, kind=ActivityType.MEETING),
        _act(w, c, days_ago=400, kind=ActivityType.EMAIL),
        _act(w, other, days_ago=1, kind=ActivityType.MEETING),
        _act(w, other, days_ago=2, kind=ActivityType.CALL, outcome="connected"),
    ])
    await session.flush()

    s = (await ContactService(session, rep).relationship_health(c.id))["signals"]

    assert s["total_interactions"] == 6
    assert s["interactions_90d"] == 4, "the 150d and 400d rows are outside 90d"
    assert s["conversations_180d"] == 4, "2 meetings + 2 calls fall inside 180d"
    assert s["emails_180d"] == 1, "the 400d email is outside the depth window"
    assert s["connected_touches_90d"] == 2, "the meeting attended + the connected call"
    assert s["unanswered_attempts_90d"] == 1, "the voicemail"
    assert s["days_since_last_interaction"] == 3


@pytest.mark.asyncio
async def test_a_no_show_meeting_does_not_count_as_attended(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add(_act(w, c, days_ago=5, kind=ActivityType.MEETING, outcome="no_show"))
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["signals"]["connected_touches_90d"] == 0
    assert out["signals"]["unanswered_attempts_90d"] == 1
    factor = next(f for f in out["factors"] if f["label"] == "responsiveness")
    assert factor["points"] == 0
    assert "unanswered" in factor["evidence"]


@pytest.mark.asyncio
async def test_open_opportunity_where_the_contact_is_primary_is_counted(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add(_act(w, c, days_ago=2, kind=ActivityType.MEETING))
    off = ServiceOffering(org_id=w.org_a.id, name="Adv",
                         code=f"AD-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await OpportunityService(session, rep).create(
        name=f"Deal-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("120000"),
        primary_contact_id=c.id, probability_pct=40,
    )
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["signals"]["open_opportunities"] == 1
    f = next(f for f in out["factors"] if f["label"] == "active_business")
    assert f["points"] == rules.MAX_ACTIVE_BUSINESS
    assert "1 open opportunity" in f["evidence"]


@pytest.mark.asyncio
async def test_overdue_commitment_from_this_contact_s_meeting_deducts(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    meeting = _act(w, c, days_ago=6, kind=ActivityType.MEETING, subject="Scoping")
    session.add(meeting)
    await session.flush()

    baseline = (await ContactService(session, rep).relationship_health(c.id))["score"]

    session.add_all([
        ActionItem(org_id=w.org_a.id, source_activity_id=meeting.id,
                   owner_user_id=w.user_rep_a1.id, description="Send the runbook",
                   due_date=date.today() - timedelta(days=4),
                   status=ActionItemStatus.OPEN),
        ActionItem(org_id=w.org_a.id, source_activity_id=meeting.id,
                   owner_user_id=w.user_rep_a1.id, description="Follow up next week",
                   due_date=date.today() + timedelta(days=7),
                   status=ActionItemStatus.OPEN),
        ActionItem(org_id=w.org_a.id, source_activity_id=meeting.id,
                   owner_user_id=w.user_rep_a1.id, description="Old thing",
                   due_date=date.today() - timedelta(days=30),
                   status=ActionItemStatus.COMPLETED,
                   completed_at=datetime.now(UTC) - timedelta(days=29)),
    ])
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["signals"]["overdue_commitments"] == 1
    assert out["score"] == baseline - rules.OVERDUE_POINTS_EACH


@pytest.mark.asyncio
async def test_live_score_equals_the_sum_of_its_live_factors(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add_all([
        _act(w, c, days_ago=1, kind=ActivityType.MEETING),
        _act(w, c, days_ago=8, kind=ActivityType.CALL, outcome="connected"),
        _act(w, c, days_ago=15, kind=ActivityType.EMAIL),
        _act(w, c, days_ago=25, kind=ActivityType.MEETING),
        _act(w, c, days_ago=35, kind=ActivityType.EMAIL),
    ])
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["score"] == sum(f["points"] for f in out["factors"])
    assert out["band"] in {"healthy", "watch", "at_risk"}
    for f in out["factors"]:
        assert f["evidence"].strip()


@pytest.mark.asyncio
async def test_a_current_relationship_reads_healthy_and_a_dormant_one_does_not(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = ContactService(session, rep)

    live = await _contact(session, w)
    session.add_all([
        _act(w, live, days_ago=d, kind=ActivityType.MEETING if d % 2 else ActivityType.CALL,
             outcome="connected" if d % 2 == 0 else None)
        for d in (2, 6, 11, 18, 24, 31, 44, 58)
    ])
    dormant = await _contact(session, w)
    session.add_all([
        _act(w, dormant, days_ago=300, kind=ActivityType.EMAIL),
        _act(w, dormant, days_ago=340, kind=ActivityType.EMAIL),
    ])
    await session.flush()

    hot = await svc.relationship_health(live.id)
    cold = await svc.relationship_health(dormant.id)

    assert hot["band"] == "healthy", hot["factors"]
    assert cold["band"] == "at_risk", cold["factors"]
    assert hot["score"] > cold["score"]


@pytest.mark.asyncio
async def test_email_only_relationship_scores_below_one_with_meetings(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = ContactService(session, rep)

    emailed = await _contact(session, w)
    met = await _contact(session, w)
    for c, kind in ((emailed, ActivityType.EMAIL), (met, ActivityType.MEETING)):
        session.add_all([_act(w, c, days_ago=d, kind=kind) for d in (3, 12, 30, 55)])
    await session.flush()

    a = await svc.relationship_health(emailed.id)
    b = await svc.relationship_health(met.id)
    assert b["score"] > a["score"]
    assert "Email-only" in next(
        f for f in a["factors"] if f["label"] == "conversation_depth")["evidence"]


@pytest.mark.asyncio
async def test_out_of_region_actor_gets_404_not_a_score(
    session, seeded_world, actor_for
):
    w = seeded_world
    c = await _contact(session, w)
    session.add(_act(w, c, days_ago=2, kind=ActivityType.MEETING))
    await session.flush()

    other_region = actor_for(w.user_pre_sales_a2)
    with pytest.raises(NotFound):
        await ContactService(session, other_region).relationship_health(c.id)

    out = await ContactService(session, actor_for(w.user_rep_a1)).relationship_health(c.id)
    assert out["score"] is not None


@pytest.mark.asyncio
async def test_another_org_s_activity_never_reaches_the_score(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add_all([
        _act(w, c, days_ago=4, kind=ActivityType.MEETING),
        Activity(org_id=w.org_b.id, activity_type=ActivityType.MEETING,
                 subject="Cross-org", occurred_at=datetime.now(UTC) - timedelta(days=1),
                 contact_id=c.id),
    ])
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["signals"]["total_interactions"] == 1
    assert out["signals"]["days_since_last_interaction"] == 4


@pytest.mark.asyncio
async def test_reading_health_mutates_nothing_and_is_repeatable(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add_all([
        _act(w, c, days_ago=2, kind=ActivityType.MEETING),
        _act(w, c, days_ago=9, kind=ActivityType.CALL, outcome="connected"),
    ])
    await session.flush()
    svc = ContactService(session, rep)

    first = await svc.relationship_health(c.id)
    second = await svc.relationship_health(c.id)

    assert first["score"] == second["score"]
    assert [f["label"] for f in first["factors"]] == [f["label"] for f in second["factors"]]
    await session.refresh(c)
    assert c.last_interaction_at is None, "a read must not backfill the contact row"


@pytest.mark.asyncio
async def test_the_headline_matches_the_live_rows_it_summarises(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = ContactService(session, rep)

    cooling = await _contact(session, w)
    session.add_all([
        _act(w, cooling, days_ago=70, kind=ActivityType.EMAIL),
        _act(w, cooling, days_ago=88, kind=ActivityType.EMAIL),
    ])
    await session.flush()

    out = await svc.relationship_health(cooling.id)
    assert "70 days" in out["verdict"], out["verdict"]
    assert out["next_action"].strip()
    assert "70 days" in out["next_action"]

    owed = await _contact(session, w)
    meeting = _act(w, owed, days_ago=3, kind=ActivityType.MEETING)
    session.add(meeting)
    await session.flush()
    session.add(ActionItem(
        org_id=w.org_a.id, source_activity_id=meeting.id,
        owner_user_id=w.user_rep_a1.id, description="Send the SOW",
        due_date=date.today() - timedelta(days=10), status=ActionItemStatus.OPEN,
    ))
    await session.flush()

    owed_out = await svc.relationship_health(owed.id)
    assert "overdue" in owed_out["verdict"]
    assert "on us" in owed_out["next_action"]


@pytest.mark.asyncio
async def test_the_live_headline_never_contradicts_the_live_factors(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add_all([
        _act(w, c, days_ago=d, kind=ActivityType.MEETING)
        for d in (1, 5, 9, 14, 21, 30, 44, 60)
    ])
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    perfect = {f["label"] for f in out["factors"]
               if f["points"] == next((r["max_points"] for r in rules.RUBRIC
                                       if r["label"] == f["label"]), None)}
    assert {"recency", "cadence", "conversation_depth"} <= perfect
    for banned in ("days since the last touch", "email-only", "is thin", "unanswered"):
        assert banned not in out["verdict"], out["verdict"]


@pytest.mark.asyncio
async def test_payload_declares_its_basis_and_gaps_live(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    c = await _contact(session, w)
    session.add(_act(w, c, days_ago=2, kind=ActivityType.MEETING))
    await session.flush()

    out = await ContactService(session, rep).relationship_health(c.id)
    assert out["basis"] == "activity_signals_only"
    assert any("sentiment" in g.lower() for g in out["honest_gaps"])
    assert out["contact_id"] == c.id
    assert out["as_of"] is not None
