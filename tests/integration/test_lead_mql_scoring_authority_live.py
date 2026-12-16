"""Who may record an MQL score — and who still may not touch sales qualification.

`set_mql_score` was owner-locked with a manager-only override, so a
`marketing_lead` could not record a score on a lead they did not own. That was
incoherent with the gate right next to it: `mql_approve` lets a marketing lead
DECIDE the MQL gate on any lead with no owner check at all. Marketing was
allowed the bigger decision and refused the smaller one that feeds it — and, in
the UI, locked out of "Use this score", which is the single action AGT-03 exists
to produce ("a recommended MQL action for marketing review").

The split this pins:

  MQL score  = MARKETING's artifact  → marketing_lead may set it on ANY lead
  BANT       = the seller's judgement → owner-or-manager+, marketing refused
  SQL        = the seller's judgement → owner-or-manager+, marketing refused
  promise    = the seller's judgement → owner-or-manager+, marketing refused

Both halves live in one file on purpose: the bug was the two gates drifting
apart, so the test that proves marketing CAN score sits beside the tests that
prove marketing still cannot sales-qualify.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.models.lead import MqlStatus
from src.models.lead_source import LeadSource
from src.models.user import User, UserRole
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _marketing_user(session, w):
    u = User(
        org_id=w.org_a.id,
        email=f"marketing-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Marketing", last_name="Lead",
        role=UserRole.MARKETING_LEAD,
        region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _rep_owned_lead(session, actor_for, w):
    """A lead owned by rep_a1 — NOT by the marketing user under test."""
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"MQL authority {uuid.uuid4().hex[:6]}",
        source_channel=code,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    assert lead.owner_user_id == w.user_rep_a1.id
    return lead


@pytest.mark.asyncio
async def test_marketing_lead_can_score_a_lead_it_does_not_own(
    session, seeded_world, actor_for
):
    """The defect this file exists for: "Use this score" 403'd for marketing."""
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    marketer = await _marketing_user(session, w)

    svc = LeadService(session, actor_for(marketer))
    updated = await svc.set_mql_score(
        lead.id, score=Decimal("32"), agent_recommended=True,
    )
    assert updated.mql_score == Decimal("32")
    assert updated.mql_scored_at is not None
    # Accepting the agent's suggestion is ADVISORY — it never approves the gate.
    assert updated.mql_status == MqlStatus.AGENT_RECOMMENDED


@pytest.mark.asyncio
async def test_scoring_authority_matches_mql_approval_authority(
    session, seeded_world, actor_for
):
    """Whoever may decide the MQL gate may also record its score. If a future
    change narrows one gate without the other, this fails."""
    w = seeded_world
    marketer = await _marketing_user(session, w)

    for actor_user in (marketer, w.user_exec_a):
        lead = await _rep_owned_lead(session, actor_for, w)
        svc = LeadService(session, actor_for(actor_user))
        # Can score...
        await svc.set_mql_score(lead.id, score=Decimal("55"))
        # ...and can decide the gate.
        approved = await svc.mql_approve(lead.id, score=55)
        assert approved.mql_status == MqlStatus.APPROVED


@pytest.mark.asyncio
async def test_marketing_lead_still_cannot_sales_qualify_someone_elses_lead(
    session, seeded_world, actor_for
):
    """The owner-lock that must NOT be loosened. BANT, SQL and the promise flag
    are the seller's judgement; marketing does not speak for those."""
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    marketer = await _marketing_user(session, w)
    svc = LeadService(session, actor_for(marketer))

    # MQL first, so the SQL refusal below is about AUTHORITY and not about the
    # MQL-before-SQL ordering rule.
    await svc.mql_approve(lead.id, score=60)

    with pytest.raises(PermissionDenied):
        await svc.set_bant(lead.id, {"budget": True})

    with pytest.raises(PermissionDenied):
        await svc.sql_approve(lead.id)

    with pytest.raises(PermissionDenied):
        await svc.set_promise(lead.id, has_promise=True)


@pytest.mark.asyncio
async def test_the_owner_can_still_do_all_of_it(session, seeded_world, actor_for):
    """Nothing above narrowed the owner's own authority."""
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    owner = LeadService(session, actor_for(w.user_rep_a1))

    await owner.set_mql_score(lead.id, score=Decimal("70"))
    await owner.set_bant(lead.id, {"budget": True})
    await owner.set_promise(lead.id, has_promise=True)
    fresh = await owner.get(lead.id)
    assert fresh.mql_score == Decimal("70")
    assert (fresh.bant_state or {}).get("budget") is True
    assert fresh.has_promise is True


@pytest.mark.asyncio
async def test_a_rep_cannot_score_another_reps_lead(session, seeded_world, actor_for):
    """The owner-lock is still a lock — widening it for marketing must not have
    widened it for every LEAD_WRITE_ROLES holder.

    Uses a second rep in the SAME region. (Before 2026-08-12 a rep in another
    region was invisible-not-refused; reps are cross-region now, so the same
    ordering guarantee is asserted across ORGS below instead.)
    """
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)  # owned by rep_a1
    sibling = User(
        org_id=w.org_a.id, email=f"rep-sib-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Sibling", last_name="Rep", role=UserRole.SALES_REP,
        region_id=w.region_a1.id,  # same region — so it IS visible to them
    )
    session.add(sibling)
    await session.flush()

    with pytest.raises(PermissionDenied):
        await LeadService(session, actor_for(sibling)).set_mql_score(
            lead.id, score=Decimal("40"),
        )


@pytest.mark.asyncio
async def test_out_of_scope_scoring_is_invisible_not_merely_refused(
    session, seeded_world, actor_for
):
    """Scope outranks the owner-lock: an actor who cannot SEE the lead gets a
    404-shaped NotFound, never a PermissionDenied that would confirm it exists.

    Probed across ORGS, not regions. This test used a cross-region rep until
    2026-08-12; after the amendment no role is both lead-writable AND
    region-scoped (`set_mql_score` role-gates on LEAD_WRITE_ROLES first, and
    `pre_sales` is not in it), so region can no longer express the ordering.
    Tenancy can, it is the boundary that did not move, and the guarantee under
    test — invisible rather than merely refused — is identical.
    """
    from src.core.exceptions import NotFound
    from src.models.user import User as _User
    from src.models.user import UserRole as _UserRole

    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)          # org_a
    other_org_rep = _User(
        org_id=w.org_b.id, email=f"rep-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Rep", last_name="B", role=_UserRole.SALES_REP,
        region_id=w.region_b1.id,
    )
    session.add(other_org_rep)
    await session.flush()

    outsider = LeadService(session, actor_for(other_org_rep))
    with pytest.raises(NotFound):
        await outsider.set_mql_score(lead.id, score=Decimal("40"))
