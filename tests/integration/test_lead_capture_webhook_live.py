"""Lead-capture webhook — the External Data door (three-door model, door #1).

POST /webhooks/lead-capture lets website forms / marketing automation land
REAL leads (status `new` — the Leads triage deck IS the review queue).
Shared-secret gated; org via slug; system actor; find-or-create the
`web_capture` source; 24h double-submit guard. Never creates accounts or
opportunities — qualify → convert stays human.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.config import get_settings
from src.core.exceptions import Unauthorized, Validation
from src.models.lead import Lead, LeadStatus
from src.models.lead_source import LeadSource
from src.models.user import User, UserRole
from src.routers.webhooks import LeadCapturePayload, lead_capture

pytestmark = pytest.mark.integration

SECRET = "test-lead-capture-secret"  # noqa: S105


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(
        get_settings(), "LEAD_CAPTURE_WEBHOOK_SECRET", SECRET, raising=False
    )


async def _ensure_admin(session, w):
    admin = User(
        org_id=w.org_a.id, email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Adm", last_name="In", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    session.add(admin)
    await session.flush()
    return admin


@pytest.mark.asyncio
async def test_rejects_bad_secret(session, seeded_world):
    body = LeadCapturePayload(org_slug=seeded_world.org_a.slug, company_name="Acme")
    with pytest.raises(Unauthorized):
        await lead_capture(session=session, body=body, x_webhook_secret="wrong")  # noqa: S106


@pytest.mark.asyncio
async def test_requires_company_or_email(session, seeded_world):
    await _ensure_admin(session, seeded_world)
    body = LeadCapturePayload(org_slug=seeded_world.org_a.slug, message="hi")
    with pytest.raises(Validation):
        await lead_capture(session=session, body=body, x_webhook_secret=SECRET)


@pytest.mark.asyncio
async def test_creates_lead_with_web_capture_source(session, seeded_world):
    """Happy path: a bare form post → a triageable NEW lead, source
    find-or-created, subject derived, owner = the org admin (system actor)."""
    w = seeded_world
    admin = await _ensure_admin(session, w)
    email = f"jane-{uuid.uuid4().hex[:6]}@prospect.example"
    body = LeadCapturePayload(
        org_slug=w.org_a.slug,
        company_name="Prospect Web Co",
        contact_first_name="Jane",
        contact_email=email,
        message="Interested in the data platform.",
        estimated_value=50000,
        currency="USD",
    )
    resp = await lead_capture(session=session, body=body, x_webhook_secret=SECRET)
    assert resp["status"] == "created" and resp["duplicate"] is False

    lead = (
        await session.execute(select(Lead).where(Lead.id == uuid.UUID(resp["lead_id"])))
    ).scalar_one()
    assert lead.status == LeadStatus.NEW  # the triage queue
    assert lead.subject == "Web lead — Prospect Web Co"
    assert lead.source_channel == "web_capture"
    assert lead.contact_email == email
    assert lead.owner_user_id == admin.id
    assert lead.converted_opportunity_id is None  # no auto-opportunity, ever

    src = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == w.org_a.id)
            .where(LeadSource.code == "web_capture")
        )
    ).scalar_one()
    assert src.label == "Web Capture"


@pytest.mark.asyncio
async def test_double_submit_returns_existing_lead(session, seeded_world):
    w = seeded_world
    await _ensure_admin(session, w)
    email = f"dup-{uuid.uuid4().hex[:6]}@prospect.example"
    body = LeadCapturePayload(
        org_slug=w.org_a.slug, company_name="DoubleClick Co", contact_email=email,
    )
    first = await lead_capture(session=session, body=body, x_webhook_secret=SECRET)
    second = await lead_capture(session=session, body=body, x_webhook_secret=SECRET)
    assert second["duplicate"] is True
    assert second["lead_id"] == first["lead_id"]


@pytest.mark.asyncio
async def test_unknown_source_code_falls_back_and_is_recorded(session, seeded_world):
    """An unrecognized source code never 422s the form — it falls back to
    web_capture and keeps the claimed code visible in the description."""
    w = seeded_world
    await _ensure_admin(session, w)
    body = LeadCapturePayload(
        org_slug=w.org_a.slug,
        company_name="Campaign Co",
        contact_email=f"c-{uuid.uuid4().hex[:6]}@x.example",
        source_channel="q3_linkedin_campaign",
    )
    resp = await lead_capture(session=session, body=body, x_webhook_secret=SECRET)
    lead = (
        await session.execute(select(Lead).where(Lead.id == uuid.UUID(resp["lead_id"])))
    ).scalar_one()
    assert lead.source_channel == "web_capture"
    assert "q3_linkedin_campaign" in (lead.description or "")
