"""Live-Postgres integration tests — MISSION-001 stage governance wiring.

Proves the OpportunityService actually enforces what the pure validators
(src/services/stage_transitions.py) define, end-to-end against a real DB:

  * RD §N.12 — a closed-Lost deal cannot be closed Won through the service.
  * F-02 interim gate — HARD close-won requires sales_manager+.
  * RD §C.3 — stage skips rejected; regressions need a reason; the stale
    Closing sub-status is cleared on regression.

Run locally:
    export INTEGRATION_DB_URL="postgresql+asyncpg://pinacca:dev_change_me@localhost:5432/staffmind_test"
    pytest tests/integration/
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.opportunity import (
    ClosedLostReason,
    CloseOutcome,
    OppStage,
    OppSubStatus,
)
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Integration",
        code=f"INT-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr",
        last_name="A1",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _make_opp(
    session, seeded_world, actor_for, offering, *,
    stage=OppStage.QUALIFYING,
    close_date: date | None = date(2099, 12, 31),
):
    """A deal that can legally advance, so tests about OTHER rules are not
    tripped by the hygiene gates.

    `close_date` defaults to a real date because a forward stage move now
    requires one; pass None from tests that are ABOUT that gate. The default is
    far-future so `disablePast`-style expectations never age out of validity.
    """
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    opp = await svc.create(
        name=f"Gov-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("100000"),
        expected_close_date=close_date,
    )
    if stage != OppStage.QUALIFYING:
        opp.stage = stage  # test setup shortcut; transitions tested explicitly
        await session.flush()
    return opp


@pytest.mark.asyncio
async def test_closed_lost_cannot_be_closed_won_via_service(
    session, seeded_world, actor_for, offering_a
):
    """RD §N.12 tombstone at the service layer."""
    opp = await _make_opp(session, seeded_world, actor_for, offering_a)
    rep_svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    await rep_svc.close_lost(opp.id, reason=ClosedLostReason.BUDGET)
    with pytest.raises(Conflict, match="closed-lost"):
        await rep_svc.close_won(opp.id, provisional=True)
    with pytest.raises(Conflict, match="closed-lost"):
        await rep_svc.close_won(opp.id, provisional=False)
    refreshed = await rep_svc.get(opp.id)
    assert refreshed.close_outcome == CloseOutcome.LOST


@pytest.mark.asyncio
async def test_hard_close_won_requires_manager(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """F-02 interim gate — reps may mark provisional; only sales_manager+ hard-closes."""
    opp = await _make_opp(session, seeded_world, actor_for, offering_a)
    rep_svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.close_won(opp.id, provisional=False)
    # Provisional stays owner-level (the rep's "verbal win").
    await rep_svc.close_won(opp.id, provisional=True)
    # Manager promotes provisional → hard.
    mgr_svc = OpportunityService(session, actor_for(manager_a1))
    won = await mgr_svc.close_won(
        opp.id, provisional=False, won_exception_reason="customer_paper", evidence_ref="signed PO")
    assert won.close_outcome == CloseOutcome.WON


@pytest.mark.asyncio
async def test_stage_skip_rejected_and_adjacent_allowed(
    session, seeded_world, actor_for, offering_a
):
    opp = await _make_opp(session, seeded_world, actor_for, offering_a)
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(Conflict, match="not allowed"):
        await svc.change_stage(opp.id, new_stage=OppStage.CLOSING)
    moved = await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)
    assert moved.stage == OppStage.DEVELOPING


@pytest.mark.asyncio
async def test_regression_requires_reason_and_clears_sub_status(
    session, seeded_world, actor_for, offering_a
):
    opp = await _make_opp(session, seeded_world, actor_for, offering_a, stage=OppStage.CLOSING)
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    await svc.set_sub_status(opp.id, sub_status=OppSubStatus.NEGOTIATION)
    with pytest.raises(Validation, match="reason"):
        await svc.change_stage(opp.id, new_stage=OppStage.PROPOSING)
    moved = await svc.change_stage(
        opp.id,
        new_stage=OppStage.PROPOSING,
        reason="customer restarted evaluation",
    )
    assert moved.stage == OppStage.PROPOSING
    assert moved.sub_status is None, "stale Closing sub-status must be cleared"


@pytest.mark.asyncio
async def test_sow_attach_hard_close_requires_manager(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """CTO-REVIEW-V1 H-1 — the SOW-attach side door must respect the same
    F-02 gate as close_won: a rep may NOT hard-close their own deal by
    self-attesting a SOW."""
    from src.services.target_forecast_service import SowService

    opp = await _make_opp(session, seeded_world, actor_for, offering_a)
    rep_svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    await rep_svc.close_won(opp.id, provisional=True)

    with pytest.raises(PermissionDenied):
        await SowService(session, actor_for(seeded_world.user_rep_a1)).attach_manual(
            opportunity_id=opp.id,
            total_amount=Decimal("100000"),
            currency="USD",
            signed_at_iso=None,
            payment_terms={},
        )
    assert opp.close_outcome == CloseOutcome.WON_PROVISIONAL

    await SowService(session, actor_for(manager_a1)).attach_manual(
        opportunity_id=opp.id,
        total_amount=Decimal("100000"),
        currency="USD",
        signed_at_iso=None,
        payment_terms={},
    )
    assert opp.close_outcome == CloseOutcome.WON


@pytest.mark.asyncio
async def test_opportunity_create_rejects_cross_org_fks(
    session, seeded_world, actor_for, offering_a
):
    """CTO-REVIEW-V1 H-6 (F-06) — account/contact/offering FKs must belong
    to the actor's org. 404-shaped (NotFound) to avoid existence leaks."""
    from src.core.exceptions import NotFound
    from src.models.contact import Contact

    w = seeded_world
    foreign_contact = Contact(
        org_id=w.org_b.id, account_id=w.account_b1.id,
        first_name="Foreign", last_name="Contact",
        email=f"f-{uuid.uuid4().hex[:6]}@b.test",
    )
    session.add(foreign_contact)
    await session.flush()

    svc = OpportunityService(session, actor_for(w.user_exec_a))

    # Cross-org account.
    with pytest.raises(NotFound):
        await svc.create(
            name="X-Org", account_id=w.account_b1.id,
            service_offering_id=offering_a.id, region_id=w.region_b1.id,
            tcv_currency="USD",
        )
    # Cross-org primary contact on an in-org account.
    with pytest.raises(NotFound):
        await svc.create(
            name="X-Contact", account_id=w.account_a1.id,
            primary_contact_id=foreign_contact.id,
            service_offering_id=offering_a.id, region_id=w.region_a1.id,
            tcv_currency="USD",
        )


@pytest.mark.asyncio
async def test_update_details_rejects_cross_org_contact(
    session, seeded_world, actor_for, offering_a
):
    """CTO-REVIEW-V1 H-6 (F-06) — update path is guarded like create."""
    from src.core.exceptions import NotFound
    from src.models.contact import Contact

    w = seeded_world
    opp = await _make_opp(session, w, actor_for, offering_a)
    foreign_contact = Contact(
        org_id=w.org_b.id, account_id=w.account_b1.id,
        first_name="Foreign", last_name="Contact",
        email=f"f-{uuid.uuid4().hex[:6]}@b.test",
    )
    session.add(foreign_contact)
    await session.flush()

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    with pytest.raises(NotFound):
        await svc.update_details(
            opp.id,
            primary_contact_id=foreign_contact.id,
            primary_contact_id_set=True,
        )


@pytest.mark.asyncio
async def test_list_total_respects_filters(
    session, seeded_world, actor_for, offering_a
):
    """CTO-REVIEW-V1 M-7 — the count must apply the same filters as the
    page, or pagination over-pages every filtered list."""
    w = seeded_world
    await _make_opp(session, w, actor_for, offering_a)
    opp2 = await _make_opp(session, w, actor_for, offering_a, stage=OppStage.DEVELOPING)

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    items, total = await svc.list(stage=OppStage.DEVELOPING)
    assert [o.id for o in items] == [opp2.id]
    assert total == 1


@pytest.mark.asyncio
async def test_hard_close_won_evidence_gate(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """RD §C.2 — a HARD win with no executed/linked contract is REFUSED unless
    it carries a governed won-exception + an evidence reference. Provisional
    wins are exempt."""
    mgr_svc = OpportunityService(session, actor_for(manager_a1))

    # 1) Manager hard-close with NO proof → refused (no unbacked wins).
    opp1 = await _make_opp(session, seeded_world, actor_for, offering_a)
    with pytest.raises(Validation, match="hard close-won requires proof"):
        await mgr_svc.close_won(opp1.id, provisional=False)

    # 2) A bad exception reason is refused.
    with pytest.raises(Validation):
        await mgr_svc.close_won(
            opp1.id, provisional=False,
            won_exception_reason="just_because", evidence_ref="x",
        )

    # 3) A governed exception + evidence → allowed, and recorded.
    won = await mgr_svc.close_won(
        opp1.id, provisional=False,
        won_exception_reason="customer_paper",
        evidence_ref="Signed order form #77",
    )
    assert won.close_outcome == CloseOutcome.WON
    assert "customer_paper" in (won.closed_won_notes or "")
    assert "#77" in (won.closed_won_notes or "")

    # 4) Provisional win needs no evidence (soft, reversible).
    opp2 = await _make_opp(session, seeded_world, actor_for, offering_a)
    prov = await OpportunityService(
        session, actor_for(seeded_world.user_rep_a1)
    ).close_won(opp2.id, provisional=True)
    assert prov.close_outcome == CloseOutcome.WON_PROVISIONAL


# ── the close-date gate, end to end (UAT 2026-08-26) ────────────────────────
# The pure rules are covered in tests/test_stage_governance.py; these prove the
# SERVICE actually passes the deal's own date into the validator, which is the
# half that a pure test cannot see.


@pytest.mark.asyncio
async def test_dateless_deal_cannot_advance_but_can_regress(
    session, seeded_world, actor_for, offering_a
):
    """The shape of the gate: capture is allowed, advancing is not, and the deal
    is never trapped — it can always move back."""
    opp = await _make_opp(
        session, seeded_world, actor_for, offering_a, close_date=None
    )
    assert opp.expected_close_date is None, "setup: the deal must start dateless"
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))

    with pytest.raises(Validation, match="close date"):
        await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)

    # Still in Qualifying — a refused transition must not half-apply.
    assert (await svc.get(opp.id)).stage == OppStage.QUALIFYING

    # Set the date the gate asked for, and the same move now succeeds.
    moved = await svc.update_details(
        opp.id, expected_close_date=date(2099, 6, 30), expected_close_date_set=True
    )
    assert moved.expected_close_date == date(2099, 6, 30)
    advanced = await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)
    assert advanced.stage == OppStage.DEVELOPING


@pytest.mark.asyncio
async def test_a_deal_that_loses_its_date_stops_advancing(
    session, seeded_world, actor_for, offering_a
):
    """The gate reads the deal's CURRENT date, not the one it was created with.
    Clearing the date has to re-close the gate, or the check is a create-time
    formality that any later edit can walk around."""
    opp = await _make_opp(session, seeded_world, actor_for, offering_a)
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))

    cleared = await svc.update_details(
        opp.id, expected_close_date=None, expected_close_date_set=True
    )
    assert cleared.expected_close_date is None

    with pytest.raises(Validation, match="close date"):
        await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)


@pytest.mark.asyncio
async def test_a_converted_lead_arrives_dateless_and_is_gated(
    session, seeded_world, actor_for, offering_a
):
    """The case this UAT item is actually about. The Promote dialog may omit the
    date, so the opportunity is born without one — and the gate, not the create,
    is what makes it mandatory."""
    opp = await _make_opp(
        session, seeded_world, actor_for, offering_a, close_date=None
    )
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    assert opp.stage == OppStage.QUALIFYING
    with pytest.raises(Validation, match="close date"):
        await svc.change_stage(opp.id, new_stage=OppStage.DEVELOPING)
