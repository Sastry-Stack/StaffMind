"""Lead conversion must preserve the lead's OWNER on the new opportunity.

Found live: `OpportunityService.create()` hardcodes `owner_user_id =
self.actor.user_id` with no override, and `convert_lead()` reuses it
unchanged. Qualification gates (MQL/SQL) are deliberately gated to
marketing_lead/sales_manager/exec/org_admin/super_admin — NOT the rep — so
the realistic path is: a rep sources and works a lead, then someone else
(marketing, ops, a manager) approves the gates and clicks Convert. Without
this fix, the resulting opportunity silently belongs to whoever converted
it, not the rep who sourced and worked it — a pipeline/commission
misattribution bug on every cross-persona conversion.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import MqlStatus, SourceChannel, SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_convert_preserves_lead_owner_not_the_converting_actor(
    session, seeded_world, actor_for
):
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    # The REP sources and owns the lead.
    lead = await LeadService(session, actor_for(w.user_rep_a1)).create(
        subject="Rep-sourced lead", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    assert lead.owner_user_id == w.user_rep_a1.id

    # Someone ELSE — an admin, standing in for marketing/ops — clears the
    # gates and converts. Realistic: MQL/SQL approval is not the rep's role.
    admin_actor = actor_for(w.user_exec_a)
    lead.mql_status = MqlStatus.APPROVED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()

    opp = await OpportunityService(session, admin_actor).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id,
        name="Rep-sourced — converted by someone else",
        service_offering_id=off.id,
        tcv_currency="USD",
    )

    assert opp.owner_user_id == w.user_rep_a1.id, (
        "The converting actor must NOT become the deal owner — the rep who "
        "sourced and worked the lead keeps the deal."
    )
