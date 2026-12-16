"""Living Timeline must surface a deal's VALUE change as its own milestone (QA #22).

Previously the timeline dropped every `opportunity.details_updated` audit row,
so changing a deal's amount produced no event — the timeline just "refreshed".
Now a value/currency/close-date edit becomes an explained "Deal updated —
value X → Y" milestone (notes-only edits are still suppressed as low-signal).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService
from src.services.opportunity_workspace_service import OpportunityWorkspaceService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="TL", code=f"TL-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


@pytest.mark.asyncio
async def test_amount_change_emits_explained_milestone(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    off = await _offering(session, w.org_a.id)
    svc = OpportunityService(session, rep)

    opp = await svc.create(
        name="Timeline value deal",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("100000"),
    )
    await session.flush()

    # Change the deal value — the edit the timeline used to swallow.
    await svc.update_details(opp.id, tcv_amount=Decimal("250000"), tcv_amount_set=True)
    await session.flush()

    ws = await OpportunityWorkspaceService(session, rep).workspace(opp.id)
    milestones = [
        e for e in ws["timeline"]
        if e["kind"] == "milestone" and str(e["title"]).startswith("Deal updated")
    ]
    assert milestones, f"expected a value milestone; titles={[e['title'] for e in ws['timeline']]}"
    title = milestones[0]["title"]
    assert "value" in title
    assert "100000" in title and "250000" in title  # prior → new, both shown


@pytest.mark.asyncio
async def test_notes_only_edit_stays_suppressed(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    off = await _offering(session, w.org_a.id)
    svc = OpportunityService(session, rep)

    opp = await svc.create(
        name="Notes-only deal", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id, tcv_currency="USD",
    )
    await session.flush()
    await svc.update_details(opp.id, notes="internal note", notes_set=True)
    await session.flush()

    ws = await OpportunityWorkspaceService(session, rep).workspace(opp.id)
    # A notes-only edit is low-signal → no "Deal updated" milestone.
    assert not [
        e for e in ws["timeline"]
        if e["kind"] == "milestone" and str(e["title"]).startswith("Deal updated")
    ]
