
from __future__ import annotations

from src.core.exceptions import Conflict, Validation
from src.models.opportunity import CloseOutcome, OppStage

_FORWARD: dict[OppStage, OppStage] = {
    OppStage.QUALIFYING: OppStage.DEVELOPING,
    OppStage.DEVELOPING: OppStage.PROPOSING,
    OppStage.PROPOSING: OppStage.CLOSING,
}

_REGRESSION: dict[OppStage, OppStage] = {
    OppStage.DEVELOPING: OppStage.QUALIFYING,
    OppStage.PROPOSING: OppStage.DEVELOPING,
    OppStage.CLOSING: OppStage.PROPOSING,
}


def allowed_targets(current: OppStage) -> frozenset[OppStage]:
    targets: set[OppStage] = set()
    if current in _FORWARD:
        targets.add(_FORWARD[current])
    if current in _REGRESSION:
        targets.add(_REGRESSION[current])
    return frozenset(targets)


def is_regression(current: OppStage, new: OppStage) -> bool:
    return _REGRESSION.get(current) == new


def validate_stage_transition(
    *,
    current: OppStage,
    new: OppStage,
    close_outcome: CloseOutcome | None,
    reason: str | None,
    tcv_amount: object | None = None,
    expected_close_date: object | None = None,
    check_close_date: bool = False,
) -> None:
    if close_outcome is not None:
        raise Conflict("Cannot change stage of a closed opportunity.")
    if current == new:
        return
    if new not in allowed_targets(current):
        allowed = ", ".join(sorted(s.value for s in allowed_targets(current)))
        raise Conflict(
            f"Stage transition {current.value} → {new.value} is not allowed. "
            f"Allowed from {current.value}: {allowed}.",
        )
    if is_regression(current, new):
        if not (reason or "").strip():
            raise Validation(
                "A reason is required when moving an opportunity to an earlier stage.",
            )
    else:
        if tcv_amount is not None and tcv_amount <= 0:
            raise Validation(
                "This deal has no value yet — set a real expected value before "
                "advancing it. A $0 deal doesn't earn pipeline stages.",
            )
        if check_close_date and expected_close_date is None:
            raise Validation(
                "This deal has no expected close date — set one before "
                "advancing it. Without a close date the deal lands in no "
                "forecast period, so it counts for nothing.",
            )


def validate_close_won(
    *,
    close_outcome: CloseOutcome | None,
    provisional: bool,
) -> None:
    if close_outcome == CloseOutcome.LOST:
        raise Conflict(
            "This opportunity is closed-lost and cannot be closed won. "
            "Use the governed re-open path (sales manager, within the "
            "re-open window), then close it properly.",
        )
    if close_outcome == CloseOutcome.WON:
        raise Conflict("Opportunity already hard-closed-won.")
    if close_outcome == CloseOutcome.WON_PROVISIONAL and provisional:
        raise Conflict(
            "Opportunity is already provisionally closed-won. "
            "Close hard (provisional=false) to finalize it.",
        )


def validate_revert_won(
    *,
    close_outcome: CloseOutcome | None,
    contract_backed: bool,
    has_actuals: bool,
) -> None:
    if close_outcome not in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
        raise Conflict(
            "Only a won opportunity can have its win reverted. "
            "This deal is not closed-won.",
        )
    if contract_backed:
        raise Conflict(
            "This win is backed by an executed contract synced from the CLM "
            "— the contract is the authority and the win cannot be reverted "
            "from the CRM. Handle amendments or termination in the CLM.",
        )
    if has_actuals:
        raise Conflict(
            "Realized revenue (actuals) has been recorded against this deal "
            "— it cannot be un-won. Resolve the actuals ledger with signed "
            "corrections first.",
        )


WON_EXCEPTION_REASONS: frozenset[str] = frozenset(
    {"customer_paper", "clm_unavailable", "legacy_paper", "pass_through_won", "sow_attached"}
)


def validate_close_won_evidence(
    *,
    provisional: bool,
    system_authority: str | None,
    has_contract_ref: bool,
    won_exception_reason: str | None,
    evidence_ref: str | None,
) -> None:
    if provisional or system_authority is not None:
        return
    if has_contract_ref:
        return
    if won_exception_reason:
        if won_exception_reason not in WON_EXCEPTION_REASONS:
            raise Validation(
                f"Unknown won-exception reason {won_exception_reason!r}. "
                f"Expected one of {sorted(WON_EXCEPTION_REASONS)}.",
                details={"allowed": sorted(WON_EXCEPTION_REASONS)},
            )
        if not (evidence_ref and evidence_ref.strip()):
            raise Validation(
                "A won-exception requires an evidence reference (e.g. a signed "
                "PO number, an order-form link, or an interaction id).",
                details={"won_exception_reason": won_exception_reason},
            )
        return
    raise Validation(
        "A hard close-won requires proof: an executed contract (via CLM) or a "
        "governed won-exception with an evidence reference. Provide "
        "won_exception_reason + evidence_ref, or request the contract first.",
        details={"allowed_exceptions": sorted(WON_EXCEPTION_REASONS)},
    )
