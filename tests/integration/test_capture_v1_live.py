"""Capture-audit v1 tombstones (2026-07-10).

  * activities.call_outcome — the one Activity telemetry gap: disposition
    (connected/voicemail/no_show/left_message), validated closed-set;
  * engagement_type editable post-create via update_details (was
    create-only — a daily pipeline-mix dimension with no edit path);
  * lead contact_email is a VALIDATED email (bad emails silently broke
    J001 auto-anchor matching forever).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.models.activity_transcript import ActivityType
from src.models.opportunity import EngagementType
from src.services.activity_service import ActivityService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="CV", code=f"CV-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Cap-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("10000"),
    )


@pytest.mark.asyncio
async def test_call_outcome_round_trip_and_validation(
    session, seeded_world, actor_for, opp_a1
):
    from src.schemas.activity import ActivityCreate

    svc = ActivityService(session, actor_for(seeded_world.user_rep_a1))
    act = await svc.create(
        activity_type=ActivityType.CALL,
        occurred_at=datetime.now(UTC),
        subject="Disco call",
        opportunity_id=opp_a1.id,
        call_outcome="voicemail",
    )
    assert act.call_outcome == "voicemail"

    with pytest.raises(Exception):  # closed set — junk is refused at the schema
        ActivityCreate(
            activity_type=ActivityType.CALL,
            occurred_at=datetime.now(UTC),
            subject="x",
            opportunity_id=opp_a1.id,
            call_outcome="went_great",
        )


@pytest.mark.asyncio
async def test_engagement_type_editable_post_create(
    session, seeded_world, actor_for, opp_a1
):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    updated = await svc.update_details(
        opp_a1.id,
        engagement_type=EngagementType.MANAGED_SERVICES,
        engagement_type_set=True,
    )
    assert updated.engagement_type == EngagementType.MANAGED_SERVICES


def test_lead_contact_email_is_validated():
    from pydantic import ValidationError

    from src.schemas.lead import LeadCreate

    with pytest.raises(ValidationError):
        LeadCreate(
            subject="Bad email lead",
            source_channel="referral",
            contact_email="not-an-email",
        )


@pytest.mark.asyncio
async def test_lead_person_fields_editable_post_create(
    session, seeded_world, actor_for
):
    """The typed person/company on a net-new lead are PATCHable — a typo'd
    email was permanently unfixable (schema accepted the keys, nothing
    passed them through) and silently broke meeting auto-anchor."""
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    w = seeded_world
    session.add(LeadSource(org_id=w.org_a.id, code="event", label="Event"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"Person-{uuid.uuid4().hex[:6]}",
        source_channel="event",
        region_id=w.region_a1.id,
        contact_first_name="Pat",
        contact_email="pat.typo@wrong.example.com",
        company_name="NewCo",
    )
    updated = await svc.update(
        lead.id,
        contact_email="pat.right@newco.example.com",
        contact_title="CTO",
    )
    assert updated.contact_email == "pat.right@newco.example.com"
    assert updated.contact_title == "CTO"
    assert updated.contact_first_name == "Pat"  # untouched fields survive
