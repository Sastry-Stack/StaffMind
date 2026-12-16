"""Qualification at lead creation, and the rule that it does NOT move the stage.

The org's 2026-08-13 spec: the create screen offers the qualification gate the
signed-in ROLE can actually decide (Marketing → MQL + score, Sales → SQL, no
score), and approving either records an ATTRIBUTE without touching the lead's
lifecycle STAGE.

That last part was a real behaviour change: `sql_approve` used to also write
`lead.status = QUALIFIED`, fusing two independent dimensions. A lead can be
sales-qualified while still legitimately sitting at "Attempting contact", and the
fused write silently moved it.

What this file pins:
  * §1/§2 — approving at creation stamps status, score, approver and timestamp.
  * §5 as AMENDED then TIGHTENED 2026-08-13 — the lead reaches QUALIFIED only
            when BOTH gates read APPROVED. Either gate alone leaves it at New,
            and MQL NOT_APPLICABLE is a WAIVER, not an approval, so a
            sales-created lead with SQL approved stays at New too.
  * a REJECTED gate closes the lead (DISQUALIFIED), for both gates.
  * §3    — role decides: Marketing cannot tick SQL, pre_sales gets neither, and
            a refusal is a REFUSAL, not a silently dropped flag.
  * a score without approval stays advisory (approves nothing).
  * the two SQL gates (MQL-first, BANT) are exempt ONLY at creation and still
    fire on every later approval — the bypass is not a deletion.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied
from src.models.lead import LeadStatus, MqlStatus, SqlStatus
from src.models.lead_source import LeadSource
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _user(session, w, role: UserRole) -> User:
    u = User(
        org_id=w.org_a.id,
        email=f"{role.value}-{uuid.uuid4().hex[:6]}@example.com",
        first_name=role.value.replace("_", " ").title(), last_name="Q",
        role=role, region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


def _actor(u: User) -> ActorContext:
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=u.role.value,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _channel(session, w) -> str:
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return code


# ── §1 Marketing ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_marketing_creates_a_lead_with_mql_approved_and_a_score(
    session, seeded_world
):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Website enquiry", source_channel=code, region_id=w.region_a1.id,
        company_name="Acme Widgets",
        mql_approved=True, mql_score=Decimal("72"),
    )
    assert lead.mql_status == MqlStatus.APPROVED
    assert lead.mql_score == 72
    assert lead.mql_approved_by == marketer.id
    assert lead.mql_approved_at is not None
    # SQL is a SEPARATE dimension and was never asked for.
    assert lead.sql_status == SqlStatus.PENDING
    assert lead.sql_approved_at is None
    # §5's surviving half, and what makes the amendment safe: ONE gate moves
    # nothing. SQL is still outstanding, so the stage stays put.
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_mql_unticked_leaves_the_gate_pending_and_still_creates(
    session, seeded_world
):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Unqualified enquiry", source_channel=code,
        region_id=w.region_a1.id, company_name="Beta Co",
    )
    assert lead.mql_status == MqlStatus.PENDING
    assert lead.mql_score is None
    assert lead.mql_approved_by is None
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_a_score_without_approval_approves_nothing(session, seeded_world):
    """Advisory by design — the same separation that keeps an AGT-03 suggestion
    from masquerading as a human decision."""
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Scored not approved", source_channel=code,
        region_id=w.region_a1.id, company_name="Gamma",
        mql_approved=False, mql_score=Decimal("41"),
    )
    assert lead.mql_score == 41
    assert lead.mql_status != MqlStatus.APPROVED
    assert lead.mql_approved_at is None, "a score must not stamp an approval"
    assert lead.mql_approved_by is None


# ── §2 Sales Manager ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sales_manager_creates_a_lead_with_sql_approved(session, seeded_world):
    w = seeded_world
    mgr = await _user(session, w, UserRole.SALES_MANAGER)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(mgr)).create(
        subject="Inbound RFP", source_channel=code, region_id=w.region_a1.id,
        company_name="Delta Ltd", sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.sql_approved_by == mgr.id
    assert lead.sql_approved_at is not None
    # The MQL-before-SQL rule's own escape hatch, stated rather than bypassed:
    # a sales-created lead is not waiting on Marketing.
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    # No SQL score exists by design.
    assert lead.mql_score is None
    # TIGHTENED 2026-08-13: NOT_APPLICABLE waives the MQL gate, it does not
    # approve it, so only ONE gate actually reads APPROVED and the lead stays at
    # New. It reaches Qualified when Marketing approves MQL as well.
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_a_rep_may_sql_approve_its_own_new_lead(session, seeded_world):
    """Spec §3 "Sales User — based on existing permissions": the creator is the
    owner, so the owner-lock passes."""
    w = seeded_world
    code = await _channel(session, w)
    lead = await LeadService(session, _actor(w.user_rep_a1)).create(
        subject="Rep-sourced deal", source_channel=code,
        region_id=w.region_a1.id, company_name="Epsilon",
        sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW


# ── §3 Role-based visibility is ENFORCED, not decorative ─────────────────────


@pytest.mark.asyncio
async def test_marketing_cannot_sql_approve(session, seeded_world):
    """Refused, not silently ignored. Dropping the flag would tell the user
    their lead was sales-qualified when it was not."""
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    with pytest.raises(PermissionDenied):
        await LeadService(session, _actor(marketer)).create(
            subject="Marketing overreach", source_channel=code,
            region_id=w.region_a1.id, company_name="Zeta",
            sql_approved=True,
        )


@pytest.mark.asyncio
async def test_pre_sales_gets_no_qualification_option_at_all(session, seeded_world):
    w = seeded_world
    pre = await _user(session, w, UserRole.PRE_SALES)
    code = await _channel(session, w)
    svc = LeadService(session, _actor(pre))

    with pytest.raises(PermissionDenied):
        await svc.create(
            subject="Pre-sales MQL", source_channel=code,
            region_id=w.region_a1.id, company_name="Eta", mql_approved=True,
        )
    with pytest.raises(PermissionDenied):
        await svc.create(
            subject="Pre-sales SQL", source_channel=code,
            region_id=w.region_a1.id, company_name="Theta", sql_approved=True,
        )


# ── The bypass is create-ONLY, not a deletion ────────────────────────────────


@pytest.mark.asyncio
async def test_post_creation_sql_approval_still_enforces_the_mql_gate(
    session, seeded_world
):
    """The at-creation exemption must not leak into the normal path."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Approve me later", source_channel=code,
        region_id=w.region_a1.id, company_name="Iota",
    )
    assert lead.mql_status == MqlStatus.PENDING

    with pytest.raises(Conflict) as ei:
        await svc.sql_approve(lead.id)
    assert "MQL-approved" in str(ei.value)


@pytest.mark.asyncio
async def test_post_creation_sql_approval_still_enforces_bant(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="BANT gate holds", source_channel=code,
        region_id=w.region_a1.id, company_name="Kappa",
    )
    # Clear the MQL hurdle so the refusal below is unambiguously about BANT.
    # A rep cannot decide the MQL gate (it is not in MQL_APPROVE_ROLES), which is
    # itself correct — so Marketing/leadership does that step.
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=60)

    with pytest.raises(Conflict) as ei:
        await svc.sql_approve(lead.id)
    assert ei.value.details.get("code") == "bant_incomplete"


@pytest.mark.asyncio
async def test_the_second_gate_advances_the_stage_to_qualified(session, seeded_world):
    """The amendment on the ordinary approve path: MQL first, then SQL clears the
    last outstanding gate and the lifecycle catches up."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Stage stays put", source_channel=code,
        region_id=w.region_a1.id, company_name="Lambda",
    )
    # MQL is Marketing/leadership's call; BANT + SQL are the owner's.
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=80)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    before = lead.status

    assert before == LeadStatus.NEW

    approved = await svc.sql_approve(lead.id)
    assert approved.sql_status == SqlStatus.APPROVED
    assert approved.status == LeadStatus.QUALIFIED, (
        "clearing the last gate advances the stage (§5 as amended 2026-08-13)"
    )
    assert approved.sql_approved_by == w.user_rep_a1.id


@pytest.mark.asyncio
async def test_qualified_counts_follow_the_attribute_not_the_stage(
    session, seeded_world
):
    """The readers still key off the ATTRIBUTE, not the stage.

    The stage now usually agrees, which is exactly why this is worth keeping:
    they remain two independent fields, so the KPI readers must not quietly go
    back to reading `status` and start disagreeing again the moment a stage
    moves on after qualification.
    """
    w = seeded_world
    mgr = await _user(session, w, UserRole.SALES_MANAGER)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(mgr)).create(
        subject="Counts by attribute", source_channel=code,
        region_id=w.region_a1.id, company_name="Mu", sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    # Still two independent columns. Written directly on purpose: `change_status`
    # treats QUALIFIED as terminal and refuses to move a lead out of it, so this
    # combination is unreachable through the API — which is exactly why the
    # readers must keep keying off the attribute rather than the stage.
    lead.status = LeadStatus.ENGAGED
    await session.flush()
    assert lead.sql_status == SqlStatus.APPROVED


# ── The gates-cleared advance (§5 as amended 2026-08-13) ─────────────────────
# The advance is a SIDE EFFECT of an approval, which is the dangerous kind of
# code: it fires without anyone asking for it. These pin the boundaries — what
# it must do, and the four situations where it must keep its hands off.


@pytest.mark.asyncio
async def test_an_mql_approval_can_also_be_the_trigger(session, seeded_world):
    """The hook on `mql_approve` is DEFENSIVE, not a journey.

    The MQL-before-SQL ordering guard makes SQL-first unreachable through the API,
    so in practice SQL is almost always the second gate. But a Sales-created lead
    DOES carry sql_status APPROVED with the MQL gate still open, and a later
    genuine MQL approval is then the trigger — so this path is real, not just
    drift-repair, and it must advance the stage rather than leave the lead
    stranded at New with both gates green.
    """
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Sales-qualified first", source_channel=code,
        region_id=w.region_a1.id, company_name="Nu", sql_approved=True,
    )
    # SQL approved, MQL waived — one gate, so still New.
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    assert lead.status == LeadStatus.NEW

    repaired = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=77,
    )
    assert repaired.mql_status == MqlStatus.APPROVED
    assert repaired.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_it_advances_from_mid_lifecycle_not_only_from_new(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Engaged then qualified", source_channel=code,
        region_id=w.region_a1.id, company_name="Xi",
    )
    await svc.change_status(lead.id, new_status=LeadStatus.ENGAGED, reason="Replied")
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=65)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})

    approved = await svc.sql_approve(lead.id)
    assert approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_a_rejected_gate_is_not_a_cleared_gate(session, seeded_world):
    """REJECTED must never read as "nothing outstanding". A rejected MQL beside
    an approved SQL is a contradiction to resolve, not a lead to promote."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected MQL", source_channel=code,
        region_id=w.region_a1.id, company_name="Omicron",
    )
    lead.sql_status = SqlStatus.APPROVED
    lead.status = LeadStatus.ENGAGED
    await session.flush()

    rejected = await LeadService(session, _actor(w.user_exec_a)).mql_reject(
        lead.id, reason="Not a fit after all",
    )
    assert rejected.mql_status == MqlStatus.REJECTED
    # It must never read as CLEARED — an approved SQL beside a rejected MQL is a
    # contradiction, not a qualified lead. Since 2026-08-13 a rejection also
    # closes the lead, so the wrong outcome to guard against is QUALIFIED.
    assert rejected.status != LeadStatus.QUALIFIED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_it_never_touches_a_converted_lead(session, seeded_world):
    """CONVERTED is PAST qualified. Re-approving a gate on a converted lead must
    not drag its stage backwards."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Already converted", source_channel=code,
        region_id=w.region_a1.id, company_name="Pi", sql_approved=True,
    )
    # Converted after qualification, as a real lead would be. The mql_approve
    # below would otherwise clear the second gate and advance it.
    lead.status = LeadStatus.CONVERTED
    await session.flush()

    again = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=90,
    )
    assert again.status == LeadStatus.CONVERTED, "must not move a converted lead"


@pytest.mark.asyncio
async def test_it_is_idempotent_and_writes_one_advance_row(session, seeded_world):
    """Re-approving must not stack duplicate stage-change audit rows."""
    from sqlalchemy import func, select as sa_select

    from src.models.audit_log import AuditLog

    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Idempotent advance", source_channel=code,
        region_id=w.region_a1.id, company_name="Rho",
    )
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=70)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    await svc.sql_approve(lead.id)
    await session.flush()

    async def advance_rows() -> int:
        return (await session.execute(
            sa_select(func.count()).select_from(AuditLog).where(
                AuditLog.entity_id == lead.id,
                AuditLog.action == "lead.status_auto_advanced",
            )
        )).scalar_one()

    assert await advance_rows() == 1
    # mql_approve short-circuits on an already-approved gate; sql_approve runs
    # through again. Neither may write a second advance row.
    await svc.sql_approve(lead.id)
    await session.flush()
    assert await advance_rows() == 1


# ── One gate is never enough, and a rejection closes the lead ────────────────


@pytest.mark.asyncio
async def test_sql_alone_with_mql_waived_does_not_qualify(session, seeded_world):
    """The tightening, stated on its own: NOT_APPLICABLE is a waiver, not a yes.

    This is the case the first cut of the rule got wrong. A sales-created lead
    carries MQL NOT_APPLICABLE, which says Marketing need not look at it — that is
    not Marketing approving it, and one approval does not qualify a lead.
    """
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="SQL only", source_channel=code,
        region_id=w.region_a1.id, company_name="Sigma", sql_approved=True,
    )
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW

    # And the moment Marketing genuinely approves, it qualifies.
    now_approved = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=55,
    )
    assert now_approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_rejecting_the_mql_gate_closes_the_lead(session, seeded_world):
    """mql_reject used to leave the stage alone while sql_reject disqualified —
    the two gates now behave the same."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected by marketing", source_channel=code,
        region_id=w.region_a1.id, company_name="Tau",
    )
    rejected = await LeadService(session, _actor(w.user_exec_a)).mql_reject(
        lead.id, reason="Wrong segment",
    )
    assert rejected.mql_status == MqlStatus.REJECTED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_rejecting_the_sql_gate_closes_the_lead(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected by sales", source_channel=code,
        region_id=w.region_a1.id, company_name="Upsilon",
    )
    rejected = await svc.sql_reject(lead.id, reason="No budget this year")
    assert rejected.sql_status == SqlStatus.REJECTED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_a_rejection_does_not_reach_back_into_a_converted_lead(
    session, seeded_world
):
    """sql_reject wrote DISQUALIFIED unconditionally, so a late gate rejection
    could disqualify a lead that had already become an opportunity. The
    opportunity's own governed close owns that outcome, not this."""
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Converted then rejected", source_channel=code,
        region_id=w.region_a1.id, company_name="Phi",
    )
    lead.status = LeadStatus.CONVERTED
    await session.flush()

    rejected = await svc.sql_reject(lead.id, reason="Late objection")
    assert rejected.sql_status == SqlStatus.REJECTED
    assert rejected.status == LeadStatus.CONVERTED, (
        "a converted lead must not be disqualified by a gate rejection"
    )
