
from __future__ import annotations

import pytest

from src.core.exceptions import Conflict, Validation
from src.models.opportunity import CloseOutcome, OppStage
from src.services.stage_transitions import (
    allowed_targets,
    is_regression,
    validate_close_won,
    validate_close_won_evidence,
    validate_stage_transition,
)


class TestCloseWonEvidenceGate:
    def test_provisional_is_exempt(self) -> None:
        validate_close_won_evidence(
            provisional=True, system_authority=None,
            has_contract_ref=False, won_exception_reason=None, evidence_ref=None,
        )

    def test_clm_authority_is_exempt(self) -> None:
        validate_close_won_evidence(
            provisional=False, system_authority="clm_executed",
            has_contract_ref=False, won_exception_reason=None, evidence_ref=None,
        )

    def test_contract_ref_satisfies_gate(self) -> None:
        validate_close_won_evidence(
            provisional=False, system_authority=None,
            has_contract_ref=True, won_exception_reason=None, evidence_ref=None,
        )

    def test_hard_win_without_proof_is_refused(self) -> None:
        with pytest.raises(Validation):
            validate_close_won_evidence(
                provisional=False, system_authority=None,
                has_contract_ref=False, won_exception_reason=None, evidence_ref=None,
            )

    def test_exception_requires_evidence_ref(self) -> None:
        with pytest.raises(Validation):
            validate_close_won_evidence(
                provisional=False, system_authority=None, has_contract_ref=False,
                won_exception_reason="customer_paper", evidence_ref="  ",
            )

    def test_unknown_exception_reason_refused(self) -> None:
        with pytest.raises(Validation):
            validate_close_won_evidence(
                provisional=False, system_authority=None, has_contract_ref=False,
                won_exception_reason="because_i_said_so", evidence_ref="PO-1",
            )

    def test_generic_manual_won_exception_no_longer_accepted(self) -> None:
        with pytest.raises(Validation):
            validate_close_won_evidence(
                provisional=False, system_authority=None, has_contract_ref=False,
                won_exception_reason="manual_won_exception", evidence_ref="Signed PO #4471",
            )

    @pytest.mark.parametrize(
        "reason", ["customer_paper", "clm_unavailable", "legacy_paper"]
    )
    def test_valid_exception_with_evidence_passes(self, reason: str) -> None:
        validate_close_won_evidence(
            provisional=False, system_authority=None, has_contract_ref=False,
            won_exception_reason=reason, evidence_ref="Signed PO #4471",
        )


class TestCloseWonGuards:
    def test_closed_lost_cannot_be_closed_won(self) -> None:
        with pytest.raises(Conflict, match="closed-lost"):
            validate_close_won(close_outcome=CloseOutcome.LOST, provisional=False)

    def test_closed_lost_cannot_be_closed_won_provisionally_either(self) -> None:
        with pytest.raises(Conflict, match="closed-lost"):
            validate_close_won(close_outcome=CloseOutcome.LOST, provisional=True)

    def test_already_hard_won_cannot_close_again(self) -> None:
        with pytest.raises(Conflict, match="already"):
            validate_close_won(close_outcome=CloseOutcome.WON, provisional=False)

    def test_provisional_can_promote_to_hard_won(self) -> None:
        validate_close_won(close_outcome=CloseOutcome.WON_PROVISIONAL, provisional=False)

    def test_provisional_cannot_reclose_provisional(self) -> None:
        with pytest.raises(Conflict, match="provisional"):
            validate_close_won(close_outcome=CloseOutcome.WON_PROVISIONAL, provisional=True)

    @pytest.mark.parametrize("provisional", [True, False])
    def test_open_opportunity_can_close_won(self, provisional: bool) -> None:
        validate_close_won(close_outcome=None, provisional=provisional)


FORWARD_ADJACENT = [
    (OppStage.QUALIFYING, OppStage.DEVELOPING),
    (OppStage.DEVELOPING, OppStage.PROPOSING),
    (OppStage.PROPOSING, OppStage.CLOSING),
]

BACKWARD_ADJACENT = [
    (OppStage.DEVELOPING, OppStage.QUALIFYING),
    (OppStage.PROPOSING, OppStage.DEVELOPING),
    (OppStage.CLOSING, OppStage.PROPOSING),
]

SKIPS = [
    (OppStage.QUALIFYING, OppStage.PROPOSING),
    (OppStage.QUALIFYING, OppStage.CLOSING),
    (OppStage.DEVELOPING, OppStage.CLOSING),
    (OppStage.CLOSING, OppStage.DEVELOPING),
    (OppStage.CLOSING, OppStage.QUALIFYING),
    (OppStage.PROPOSING, OppStage.QUALIFYING),
]


class TestTransitionMatrix:
    @pytest.mark.parametrize("current,new", FORWARD_ADJACENT)
    def test_forward_adjacent_allowed_without_reason(
        self, current: OppStage, new: OppStage
    ) -> None:
        validate_stage_transition(current=current, new=new, close_outcome=None, reason=None)

    @pytest.mark.parametrize("current,new", FORWARD_ADJACENT)
    def test_forward_move_requires_positive_value(
        self, current: OppStage, new: OppStage
    ) -> None:
        from decimal import Decimal

        with pytest.raises(Validation, match="value"):
            validate_stage_transition(
                current=current, new=new, close_outcome=None, reason=None,
                tcv_amount=Decimal("0"),
            )
        validate_stage_transition(
            current=current, new=new, close_outcome=None, reason=None,
            tcv_amount=Decimal("50000"),
        )

    @pytest.mark.parametrize("current,new", BACKWARD_ADJACENT)
    def test_backward_move_not_value_gated(self, current: OppStage, new: OppStage) -> None:
        from decimal import Decimal

        validate_stage_transition(
            current=current, new=new, close_outcome=None,
            reason="requalifying", tcv_amount=Decimal("0"),
        )


    @pytest.mark.parametrize("current,new", FORWARD_ADJACENT)
    def test_forward_move_requires_a_close_date(
        self, current: OppStage, new: OppStage
    ) -> None:
        from datetime import date
        from decimal import Decimal

        with pytest.raises(Validation, match="close date"):
            validate_stage_transition(
                current=current, new=new, close_outcome=None, reason=None,
                tcv_amount=Decimal("50000"),
                expected_close_date=None, check_close_date=True,
            )
        validate_stage_transition(
            current=current, new=new, close_outcome=None, reason=None,
            tcv_amount=Decimal("50000"),
            expected_close_date=date(2026, 12, 31), check_close_date=True,
        )

    @pytest.mark.parametrize("current,new", BACKWARD_ADJACENT)
    def test_backward_move_not_close_date_gated(
        self, current: OppStage, new: OppStage
    ) -> None:
        from decimal import Decimal

        validate_stage_transition(
            current=current, new=new, close_outcome=None, reason="requalifying",
            tcv_amount=Decimal("50000"),
            expected_close_date=None, check_close_date=True,
        )

    @pytest.mark.parametrize("current,new", FORWARD_ADJACENT)
    def test_a_date_blind_caller_is_not_silently_gated(
        self, current: OppStage, new: OppStage
    ) -> None:
        from decimal import Decimal

        validate_stage_transition(
            current=current, new=new, close_outcome=None, reason=None,
            tcv_amount=Decimal("50000"),
        )

    @pytest.mark.parametrize("current,new", FORWARD_ADJACENT)
    def test_the_value_gate_is_named_before_the_date_gate(
        self, current: OppStage, new: OppStage
    ) -> None:
        from decimal import Decimal

        with pytest.raises(Validation, match="value"):
            validate_stage_transition(
                current=current, new=new, close_outcome=None, reason=None,
                tcv_amount=Decimal("0"),
                expected_close_date=None, check_close_date=True,
            )

    @pytest.mark.parametrize("current,new", SKIPS)
    def test_stage_skips_rejected(self, current: OppStage, new: OppStage) -> None:
        with pytest.raises(Conflict, match="not allowed"):
            validate_stage_transition(
                current=current, new=new, close_outcome=None, reason="irrelevant"
            )

    @pytest.mark.parametrize("current,new", BACKWARD_ADJACENT)
    def test_regression_without_reason_rejected(self, current: OppStage, new: OppStage) -> None:
        with pytest.raises(Validation, match="reason"):
            validate_stage_transition(current=current, new=new, close_outcome=None, reason=None)

    @pytest.mark.parametrize("current,new", BACKWARD_ADJACENT)
    def test_regression_with_blank_reason_rejected(self, current: OppStage, new: OppStage) -> None:
        with pytest.raises(Validation, match="reason"):
            validate_stage_transition(current=current, new=new, close_outcome=None, reason="   ")

    @pytest.mark.parametrize("current,new", BACKWARD_ADJACENT)
    def test_regression_with_reason_allowed(self, current: OppStage, new: OppStage) -> None:
        validate_stage_transition(
            current=current,
            new=new,
            close_outcome=None,
            reason="evaluation restarted after champion change",
        )

    def test_closed_opportunity_cannot_change_stage(self) -> None:
        with pytest.raises(Conflict, match="closed"):
            validate_stage_transition(
                current=OppStage.CLOSING,
                new=OppStage.PROPOSING,
                close_outcome=CloseOutcome.LOST,
                reason="does not matter",
            )

    def test_won_opportunity_cannot_change_stage(self) -> None:
        with pytest.raises(Conflict, match="closed"):
            validate_stage_transition(
                current=OppStage.CLOSING,
                new=OppStage.PROPOSING,
                close_outcome=CloseOutcome.WON,
                reason="does not matter",
            )


class TestMatrixHelpers:
    def test_allowed_targets_shape(self) -> None:
        assert allowed_targets(OppStage.QUALIFYING) == frozenset({OppStage.DEVELOPING})
        assert allowed_targets(OppStage.DEVELOPING) == frozenset(
            {OppStage.PROPOSING, OppStage.QUALIFYING}
        )
        assert allowed_targets(OppStage.PROPOSING) == frozenset(
            {OppStage.CLOSING, OppStage.DEVELOPING}
        )
        assert allowed_targets(OppStage.CLOSING) == frozenset({OppStage.PROPOSING})

    def test_is_regression(self) -> None:
        assert is_regression(OppStage.PROPOSING, OppStage.DEVELOPING) is True
        assert is_regression(OppStage.QUALIFYING, OppStage.DEVELOPING) is False
