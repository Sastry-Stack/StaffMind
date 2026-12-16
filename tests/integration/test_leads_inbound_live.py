"""Inbound lead capture (email + Teams doors) — behavioral tombstones.

These endpoints had ZERO behavioral coverage, which is how a P0 survived:
both queried the non-existent ``Region.org_id`` (regions are GLOBAL
reference data) and 500'd on every call — FR-L-03 email capture and the
V&R §3.2 Teams door had never worked. The same bug was found and fixed in
webhooks.py long ago; this file pins the fix on THIS router.

Exercised through the real handler functions on real Postgres (the
shared-secret check is covered by the negative test).
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Unauthorized
from src.models.user import User, UserRole
from src.routers.leads_inbound import lead_from_email, lead_from_teams
from src.schemas.lead import LeadFromEmailRequest, LeadFromTeamsRequest

pytestmark = pytest.mark.integration


@pytest.fixture
async def marketing_a(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"mkt-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mkt", last_name="A", role=UserRole.MARKETING_LEAD,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
def inbound_secret(monkeypatch):
    from src.core.config import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg, "EMAIL_INBOUND_SHARED_SECRET", "test-secret")
    return "test-secret"


@pytest.mark.asyncio
async def test_lead_from_email_creates_lead(
    session, seeded_world, marketing_a, inbound_secret
):
    w = seeded_world
    body = LeadFromEmailRequest(
        org_slug=w.org_a.slug,
        sender_address="buyer@prospect.test",
        sender_name="Pat Prospect",
        subject="Interested in your platform",
        body_text="Please reach out.",
        message_id=f"<{uuid.uuid4().hex}@mail.test>",
    )
    resp = await lead_from_email(session, body, x_email_inbound_token=inbound_secret)
    assert resp.subject
    # Routed to the marketing lead, landed in the owner's region.
    assert resp.owner_user_id == marketing_a.id
    assert resp.region_id == marketing_a.region_id


@pytest.mark.asyncio
async def test_lead_from_email_rejects_bad_secret(
    session, seeded_world, marketing_a, inbound_secret
):
    body = LeadFromEmailRequest(
        org_slug=seeded_world.org_a.slug,
        sender_address="buyer@prospect.test",
        subject="x",
        body_text="y",
        message_id=f"<{uuid.uuid4().hex}@mail.test>",
    )
    with pytest.raises(Unauthorized):
        await lead_from_email(session, body, x_email_inbound_token="wrong")


@pytest.mark.asyncio
async def test_lead_from_teams_creates_lead(
    session, seeded_world, marketing_a, inbound_secret
):
    from unittest.mock import MagicMock

    w = seeded_world
    body = LeadFromTeamsRequest(
        subject="Teams-captured lead",
        teams_user_id="teams-user-1",
        teams_channel_id="chan-1",
        notes="From the field",
    )
    resp = await lead_from_teams(
        MagicMock(), session, body, org_slug=w.org_a.slug,
        x_teams_inbound_token=inbound_secret,
    )
    assert resp.subject == "Teams-captured lead"
    assert resp.owner_user_id == marketing_a.id
    assert resp.region_id == marketing_a.region_id
