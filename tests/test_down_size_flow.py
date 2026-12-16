"""V&R Closure FR-T-09 — down-size flow pushes a delta-adjustment to
Delivery PMO so BoB and run-rate retrofit automatically.

Spec: V&R Table 9 row 9 Must: "When a closed-won engagement is downsized
post-close (e.g., 12 months → 6 months), both BoB (via Delivery feed)
and the run-rate / forecast are retrofitted automatically."

Also covers V&R §3.2 SC #8 — ClosedLostReason taxonomy expansion.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid as _uuid
from datetime import date as _date, datetime as _dt, timezone as _tz
from decimal import Decimal as _D
from unittest.mock import AsyncMock, MagicMock


def _mk_actor(role: str = "sales_manager"):
    from src.services.base import ActorContext

    return ActorContext(
        org_id=_uuid.uuid4(),
        user_id=_uuid.uuid4(),
        role=role,
        region_id=_uuid.uuid4(),
        is_restricted_partner=False,
    )


# ---------------------------------------------------------------------------
# FR-T-09 — service-layer guards
# ---------------------------------------------------------------------------


def test_fr_t_09_bob_service_exposes_push_closed_won_adjustment() -> None:
    """The new method must exist with a delta-adjustment signature."""
    from src.services.bob_snapshot_service import BobSnapshotService

    assert hasattr(BobSnapshotService, "push_closed_won_adjustment"), (
        "FR-T-09: BobSnapshotService.push_closed_won_adjustment missing"
    )
    sig = inspect.signature(BobSnapshotService.push_closed_won_adjustment)
    # Required keyword args — guards the contract.
    for kw in (
        "opportunity_id", "down_size_event_id",
        "original_tcv", "new_tcv", "currency",
    ):
        assert kw in sig.parameters, (
            f"FR-T-09: push_closed_won_adjustment missing {kw!r}"
        )


def test_fr_t_09_apply_down_size_invokes_bob_push() -> None:
    """OpportunityService.apply_down_size must wire BobSnapshotService
    push_closed_won_adjustment. Source-level guard so regressions trip CI."""
    from src.services import opportunity_service

    src = inspect.getsource(
        opportunity_service.OpportunityService.apply_down_size
    )
    assert "push_closed_won_adjustment" in src, (
        "FR-T-09: apply_down_size must call BobSnapshotService.push_closed_won_adjustment"
    )
    assert "BobSnapshotService" in src
    # Iron Rule 8: failures must NOT block the down-size mutation.
    assert "down_size_push_deferred" in src, (
        "FR-T-09: apply_down_size must audit the deferred-push path "
        "(Iron Rule 8 — best-effort)"
    )


def test_fr_t_09_push_method_called_with_correct_delta() -> None:
    """Real workflow: when OpportunityService.apply_down_size succeeds,
    BobSnapshotService.push_closed_won_adjustment is awaited exactly once
    with original_tcv − new_tcv = delta and the new DownSizeEvent id."""
    from src.models.opportunity import (
        CloseOutcome,
        EngagementType,
        OppHeat,
        OppStage,
        Opportunity,
    )
    from src.services import bob_snapshot_service
    from src.services.opportunity_service import OpportunityService

    actor = _mk_actor(role="sales_manager")
    opp_id = _uuid.uuid4()
    original_tcv = _D("1200000.00")
    new_tcv = _D("600000.00")
    expected_delta = original_tcv - new_tcv  # 600000

    fake_opp = Opportunity(
        id=opp_id,
        org_id=actor.org_id,
        short_id="OPP-T09001",
        name="FR-T-09 fixture",
        tcv_amount=original_tcv,
        tcv_currency="USD",
        close_outcome=CloseOutcome.WON,
        close_outcome_at=_dt(2026, 4, 1, tzinfo=_tz.utc),
        expected_close_date=_date(2026, 4, 30),
        stage=OppStage.CLOSING,
        heat=OppHeat.HOT,
        probability_pct=100,
        has_promise=True,
        engagement_type=EngagementType.FIXED_BID,
        service_offering_id=_uuid.uuid4(),
        account_id=_uuid.uuid4(),
        owner_user_id=_uuid.uuid4(),
        region_id=actor.region_id,
    )

    # Sequence of session.execute results consumed by the service:
    #   1) OpportunityService.get — fetch_one Opportunity
    #   2) _upsert_forecast — fetch existing SalesForecast (None)
    get_opp_res = MagicMock()
    get_opp_res.scalar_one_or_none = MagicMock(return_value=fake_opp)
    forecast_res = MagicMock()
    forecast_res.scalar_one_or_none = MagicMock(return_value=None)

    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[get_opp_res, forecast_res])
    session.add = MagicMock()
    session.flush = AsyncMock()

    svc = OpportunityService(session, actor)

    # Iron Rule 4 — apply_region_scope / apply_restricted_partner_scope
    # are inherited helpers. They're a no-op when there's no filter, but
    # we stub them just in case to keep the test hermetic.
    svc.apply_region_scope = MagicMock(side_effect=lambda stmt, col: stmt)
    svc.apply_restricted_partner_scope = AsyncMock(side_effect=lambda stmt, col: stmt)
    svc.write_audit = AsyncMock()

    # Org settings — threshold returned high so we don't hit the
    # sales-manager approval guard.
    from src.services import org_settings_service
    fake_settings = MagicMock()
    fake_settings.down_size_approval_threshold = 99.0
    fake_org_settings_svc = MagicMock()
    fake_org_settings_svc.get_settings = AsyncMock(return_value=fake_settings)
    OriginalOrgSettingsService = org_settings_service.OrgSettingsService
    org_settings_service.OrgSettingsService = MagicMock(
        return_value=fake_org_settings_svc
    )

    # Mock the BobSnapshotService method we expect to be invoked.
    mock_push = AsyncMock(return_value={"delivery_ack_id": "ACK-T09-MOCK"})

    OriginalBobService = bob_snapshot_service.BobSnapshotService

    class _StubBobService:
        def __init__(self, _session, _actor):
            self._session = _session
            self._actor = _actor

        push_closed_won_adjustment = mock_push

    bob_snapshot_service.BobSnapshotService = _StubBobService

    try:
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(
                svc.apply_down_size(
                    opp_id,
                    new_tcv=new_tcv,
                    currency="USD",
                    new_end_date=_date(2026, 10, 30),
                    reason="Customer reduced scope 12 → 6 months",
                    supporting_email_ref="msg://outlook/abc-123",
                )
            )
        finally:
            loop.close()
    finally:
        bob_snapshot_service.BobSnapshotService = OriginalBobService
        org_settings_service.OrgSettingsService = OriginalOrgSettingsService

    # Down-size mutation completed and the opp was updated.
    assert result is fake_opp
    assert fake_opp.tcv_amount == new_tcv
    assert fake_opp.expected_close_date == _date(2026, 10, 30)

    # Exactly one push call, with the correct delta and references.
    mock_push.assert_awaited_once()
    kwargs = mock_push.await_args.kwargs
    assert kwargs["opportunity_id"] == opp_id
    assert kwargs["original_tcv"] == original_tcv
    assert kwargs["new_tcv"] == new_tcv
    assert kwargs["currency"] == "USD"
    assert kwargs["new_end_date"] == _date(2026, 10, 30)
    assert kwargs["reason"] == "Customer reduced scope 12 → 6 months"
    # down_size_event_id is sourced from the persisted DownSizeEvent row;
    # under a mocked session it stays unset (DB-side default), so we just
    # confirm the contract carries the field through to Delivery.
    assert "down_size_event_id" in kwargs
    # Sanity-check the implied delta the Delivery feed will retrofit by.
    assert (
        kwargs["original_tcv"] - kwargs["new_tcv"]
    ) == expected_delta, "FR-T-09: delta passed to Delivery must equal original − new"


def test_fr_t_09_push_failure_does_not_block_mutation() -> None:
    """Iron Rule 8: if Delivery PMO is down, the down-size still commits
    and the deferred-push path is audited."""
    from src.models.opportunity import (
        CloseOutcome,
        EngagementType,
        OppHeat,
        OppStage,
        Opportunity,
    )
    from src.services import bob_snapshot_service
    from src.services.opportunity_service import OpportunityService

    actor = _mk_actor(role="sales_manager")
    opp_id = _uuid.uuid4()
    fake_opp = Opportunity(
        id=opp_id,
        org_id=actor.org_id,
        short_id="OPP-T09002",
        name="IR-8 fixture",
        tcv_amount=_D("500000.00"),
        tcv_currency="USD",
        close_outcome=CloseOutcome.WON_PROVISIONAL,
        stage=OppStage.CLOSING,
        heat=OppHeat.WARM,
        probability_pct=100,
        has_promise=True,
        engagement_type=EngagementType.T_AND_M,
        service_offering_id=_uuid.uuid4(),
        account_id=_uuid.uuid4(),
        owner_user_id=_uuid.uuid4(),
        region_id=actor.region_id,
    )

    get_opp_res = MagicMock()
    get_opp_res.scalar_one_or_none = MagicMock(return_value=fake_opp)
    forecast_res = MagicMock()
    forecast_res.scalar_one_or_none = MagicMock(return_value=None)

    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[get_opp_res, forecast_res])
    session.add = MagicMock()
    session.flush = AsyncMock()

    svc = OpportunityService(session, actor)
    svc.apply_region_scope = MagicMock(side_effect=lambda stmt, col: stmt)
    svc.apply_restricted_partner_scope = AsyncMock(side_effect=lambda stmt, col: stmt)
    svc.write_audit = AsyncMock()

    from src.services import org_settings_service
    fake_settings = MagicMock()
    fake_settings.down_size_approval_threshold = 99.0
    fake_org_settings_svc = MagicMock()
    fake_org_settings_svc.get_settings = AsyncMock(return_value=fake_settings)
    OriginalOrgSettingsService = org_settings_service.OrgSettingsService
    org_settings_service.OrgSettingsService = MagicMock(
        return_value=fake_org_settings_svc
    )

    failing_push = AsyncMock(side_effect=RuntimeError("delivery PMO down"))

    OriginalBobService = bob_snapshot_service.BobSnapshotService

    class _StubBobService:
        def __init__(self, _session, _actor):
            pass

        push_closed_won_adjustment = failing_push

    bob_snapshot_service.BobSnapshotService = _StubBobService

    try:
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(
                svc.apply_down_size(
                    opp_id,
                    new_tcv=_D("250000.00"),
                    currency="USD",
                    new_end_date=None,
                    reason=None,
                    supporting_email_ref=None,
                )
            )
        finally:
            loop.close()
    finally:
        bob_snapshot_service.BobSnapshotService = OriginalBobService
        org_settings_service.OrgSettingsService = OriginalOrgSettingsService

    # Even though Delivery raised, the mutation succeeded ...
    assert result is fake_opp
    assert fake_opp.tcv_amount == _D("250000.00")
    failing_push.assert_awaited_once()
    # ... and the deferred-push audit row was written.
    actions = [
        c.kwargs.get("action") for c in svc.write_audit.await_args_list
    ]
    assert "opportunity.down_size_push_deferred" in actions, (
        "FR-T-09 / Iron Rule 8: deferred-push audit row required"
    )


# ---------------------------------------------------------------------------
# SC #8 — ClosedLostReason taxonomy expansion
# ---------------------------------------------------------------------------


def test_sc_8_closed_lost_reason_expanded_taxonomy_present() -> None:
    """SC #8: enum carries the seven new values (in addition to the legacy
    8) — analytics + UX no longer collapse distinct losses into 'other'."""
    from src.models.opportunity import ClosedLostReason

    legacy = {
        "price", "budget", "competition", "project_cancelled",
        "decision_maker_change", "lack_of_funding",
        "customer_dislike", "other",
    }
    new = {
        "lost_to_incumbent", "budget_cut", "project_deferred",
        "timing_misaligned", "internal_build", "no_decision",
        "champion_left",
    }
    have = {r.value for r in ClosedLostReason}

    # Legacy preserved (no breakage of pre-0006 rows).
    assert legacy.issubset(have), (
        f"SC #8: legacy ClosedLostReason values regressed — missing "
        f"{legacy - have}"
    )
    # All seven new values present.
    assert new.issubset(have), (
        f"SC #8: expanded ClosedLostReason values missing {new - have}"
    )


def test_sc_8_new_values_are_enum_instances() -> None:
    """Each new value must be a valid ClosedLostReason instance, and the
    enum must reject any unknown string."""
    import pytest as _pytest
    from src.models.opportunity import ClosedLostReason

    for v in (
        "lost_to_incumbent", "budget_cut", "project_deferred",
        "timing_misaligned", "internal_build", "no_decision",
        "champion_left",
    ):
        member = ClosedLostReason(v)
        assert isinstance(member, ClosedLostReason)
        assert member.value == v

    # Unknown strings must fail — protects API surface (Pydantic gate).
    with _pytest.raises(ValueError):
        ClosedLostReason("not_a_real_reason")


def test_sc_8_schema_carries_the_expanded_closed_lost_enum() -> None:
    """The baseline schema ships the seven expanded closed-lost reasons."""
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    mig = repo / "alembic" / "versions" / "0001_baseline.py"
    assert mig.exists(), "SC #8: baseline migration missing"
    body = mig.read_text(encoding="utf-8")
    assert "closed_lost_reason_enum" in body, (
        "SC #8: schema must define closed_lost_reason_enum"
    )
    for v in (
        "lost_to_incumbent", "budget_cut", "project_deferred",
        "timing_misaligned", "internal_build", "no_decision",
        "champion_left",
    ):
        assert v in body, f"SC #8: schema missing enum value {v!r}"


def test_sc_8_seed_no_longer_remaps_lost_to_incumbent() -> None:
    """Seed script uses LOST_TO_INCUMBENT directly — the COMPETITION
    remap workaround has been removed."""
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    seed = (repo / "scripts" / "seed_realistic.py").read_text(encoding="utf-8")
    assert "ClosedLostReason.LOST_TO_INCUMBENT" in seed, (
        "SC #8: seed must use ClosedLostReason.LOST_TO_INCUMBENT directly"
    )
    # The old remap comment ("mapped to COMPETITION reason") must be gone.
    assert "mapped to COMPETITION" not in seed, (
        "SC #8: stale COMPETITION-remap workaround still present in seed"
    )


# ---------------------------------------------------------------------------
# Leadership-math audit #4 (2026-07-21) — currency law + guards reuse
# ---------------------------------------------------------------------------


def test_apply_down_size_rejects_cross_currency() -> None:
    """Money law (rule 5): a down-size is expressed in the deal's OWN
    currency. Raw cross-currency comparison/percentage math is forbidden —
    the old code compared EUR new_tcv against a USD deal and even flipped
    the deal's currency. Must fail closed with Validation."""
    import pytest as _pytest

    from src.core.exceptions import Validation
    from src.models.opportunity import CloseOutcome
    from src.services.opportunity_service import OpportunityService

    svc = OpportunityService(MagicMock(), _mk_actor("sales_manager"))
    opp = MagicMock()
    opp.close_outcome = CloseOutcome.WON
    opp.tcv_amount = _D("1000")
    opp.tcv_currency = "USD"
    svc.get = AsyncMock(return_value=opp)  # type: ignore[method-assign]

    with _pytest.raises(Validation) as exc:
        asyncio.run(
            svc.apply_down_size(
                _uuid.uuid4(), new_tcv=_D("500"), currency="EUR",
                new_end_date=None,
            )
        )
    assert "currency" in str(exc.value).lower()


def test_apply_down_size_threshold_gate_via_revenue_guards(monkeypatch) -> None:
    """The threshold gate must flow through revenue_guards (fail-closed F-05
    math), and a rep exceeding the org threshold is refused with Conflict —
    behavior identical to the old inline math."""
    import pytest as _pytest

    from src.core.exceptions import Conflict
    from src.models.opportunity import CloseOutcome
    from src.services.opportunity_service import OpportunityService

    settings = MagicMock(down_size_approval_threshold=25.0)
    org_svc = MagicMock()
    org_svc.get_settings = AsyncMock(return_value=settings)
    monkeypatch.setattr(
        "src.services.org_settings_service.OrgSettingsService",
        MagicMock(return_value=org_svc),
    )

    svc = OpportunityService(MagicMock(), _mk_actor("sales_rep"))
    opp = MagicMock()
    opp.close_outcome = CloseOutcome.WON
    opp.tcv_amount = _D("1000")
    opp.tcv_currency = "USD"
    svc.get = AsyncMock(return_value=opp)  # type: ignore[method-assign]

    # 50% reduction > 25% threshold, actor is a rep → Conflict.
    with _pytest.raises(Conflict):
        asyncio.run(
            svc.apply_down_size(
                _uuid.uuid4(), new_tcv=_D("500"), currency="USD",
                new_end_date=None,
            )
        )


def test_apply_down_size_uses_revenue_guards_helpers() -> None:
    """Source guard: one downsize formula (revenue_guards), not a second
    inline implementation (rule 12)."""
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    src = (repo / "src" / "services" / "opportunity_service.py").read_text(
        encoding="utf-8"
    )
    seg = src.split("async def apply_down_size", 1)[1].split("async def", 1)[0]
    assert "downsize_reduction_pct(" in seg, (
        "rule 12: apply_down_size must reuse revenue_guards.downsize_reduction_pct"
    )
    assert "requires_exec_approval(" in seg, (
        "rule 12: apply_down_size must reuse revenue_guards.requires_exec_approval"
    )
    assert "/ opp.tcv_amount * 100" not in seg, (
        "rule 12: no inline re-derivation of the reduction percentage"
    )
