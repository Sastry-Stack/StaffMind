"""Pre-leadership hardening — three gaps between the demo script's claims
and the code, closed server-side (the script never lies):

  1. A $0 deal cannot ADVANCE stage (value gate in the ONE stage machine —
     pipeline garbage is stopped at the door, not cleaned up later);
  2. Closed deals are immutable SERVER-side (update_details refuses; the
     grid hiding the pencil is convenience, not the law);
  3. Soft-delete is MANAGER+ on every business record (rule 13 — Accounts
     is the reference; leads/contacts/opps must match; reps deactivate,
     they don't delete).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.opportunity import CloseOutcome, OppStage
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Demo", code=f"DM-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager_a1(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A1", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _opp(session, actor_for, w, offering, *, tcv, close_date=date(2099, 12, 31)):
    """`close_date` is SETUP, not the subject. A forward stage move needs both a
    value and a close date, so a dateless deal here would make the value-gate
    test pass for the wrong reason — and its "now set a value and it moves"
    half fail for the wrong reason. Tests about the DATE gate live in
    tests/integration/test_stage_governance_live.py."""
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Demo-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=tcv,
        expected_close_date=close_date,
    )


@pytest.mark.asyncio
async def test_zero_value_deal_cannot_advance(session, seeded_world, actor_for, offering_a):
    """'If the value is zero, why are we spending pipeline on it?' — a deal
    may be CAPTURED at $0 (early qualifying), but it cannot move FORWARD
    until a real value is set. Regression (backward) stays allowed."""
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("0"))

    with pytest.raises(Validation):
        await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)

    # Set a real value → the same move now succeeds.
    await svc.update_details(
        opp.id, tcv_amount=Decimal("120000"), tcv_amount_set=True
    )
    moved = await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)
    assert moved.stage == OppStage.DEVELOPING

    # Backward (with a reason) is not value-gated.
    back = await svc.change_stage(
        opp.id, new_stage=OppStage.QUALIFYING, reason="requalifying scope"
    )
    assert back.stage == OppStage.QUALIFYING


@pytest.mark.asyncio
async def test_closed_deal_details_are_immutable_server_side(
    session, seeded_world, actor_for, offering_a
):
    """The grid hides the pencil on closed rows; the SERVER must refuse too
    — closed records are immutable for audit (reopen is the governed path)."""
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("50000"))
    opp.close_outcome = CloseOutcome.WON
    await session.flush()

    with pytest.raises(Conflict):
        await svc.update_details(
            opp.id, tcv_amount=Decimal("999999"), tcv_amount_set=True
        )


@pytest.mark.asyncio
async def test_soft_delete_is_manager_plus_on_every_record(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """Rule 13 — ONE lifecycle standard: soft-delete is manager+ on every
    business record (Accounts is the reference). A rep is refused; a
    sales manager can delete AND restore."""
    w = seeded_world
    opp = await _opp(session, actor_for, w, offering_a, tcv=Decimal("10000"))

    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.delete(opp.id)

    mgr_svc = OpportunityService(session, actor_for(manager_a1))
    await mgr_svc.delete(opp.id)
    restored = await mgr_svc.bulk_restore([opp.id])
    assert restored == 1

    # Leads and contacts follow the same standard.
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    lead = await LeadService(session, actor_for(w.user_rep_a1)).create(
        subject="Mgr-delete", source_channel=channel, region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    with pytest.raises(PermissionDenied):
        await LeadService(session, actor_for(w.user_rep_a1)).delete(lead.id)
    await LeadService(session, actor_for(manager_a1)).delete(lead.id)

    from src.services.contact_service import ContactService

    contact = await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id, first_name="Del", last_name="Me",
        email=f"del-{uuid.uuid4().hex[:6]}@x.test",
    )
    deleted = await ContactService(session, actor_for(manager_a1)).bulk_delete(
        [contact.id]
    )
    assert deleted == 1
