"""RD §C.3 — the opportunity stage transition matrix (basic tier).

Pure module: no DB access, no service imports. `OpportunityService` calls
these validators on every stage change and close; nothing else may implement
transition rules (one place, per 003-REVENUE-DOMAIN §C.3 / CLAUDE.md).

MISSION-001 scope — the structural rules that must never be violated:
  - adjacency (no stage skips),
  - closed-deal immutability,
  - regression requires a recorded reason,
  - close-outcome guards: a closed-Lost pursuit can NEVER become Won
    (RD §N.12 — the F-02 flip, forbidden at the domain layer forever).

The evidence-gate system (OpportunityStageEvidence, RD §C.2) supersedes the
soft criteria later; it composes with — never replaces — these rules.
"""

from __future__ import annotations

from src.core.exceptions import Conflict, Validation
from src.models.opportunity import CloseOutcome, OppStage

# Adjacent-forward and adjacent-backward moves only (RD §C.3). Anything not
# listed is rejected. Creation may start at any stage; transitions may not skip.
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
    """Raise Conflict/Validation if the move is not permitted. No-op if it is.

    `tcv_amount` — pass the deal's value (Decimal; use 0 for "not set") to
    enforce the pipeline-hygiene gate: a deal may be CAPTURED at $0, but a
    FORWARD move requires a real value ("if the value is zero, why are we
    spending pipeline on it?"). Pass None only from money-blind callers;
    `OpportunityService.change_stage` always supplies it.

    `expected_close_date` / `check_close_date` — the same shape of gate for the
    close date (UAT 2026-08-26). A deal may be CAPTURED without one: at
    lead-convert time the rep genuinely may not know, and forcing a guess there
    would manufacture a fake date that lands in a real forecast period, which is
    worse than a null. A FORWARD move is where the rep does know, so that is
    where it is required.

    Two parameters rather than one because `None` is the very value being
    tested: a caller that simply forgot to pass the date would otherwise look
    identical to a deal that has none, and the gate would silently pass. Callers
    that can see the date pass `check_close_date=True`; money-blind/date-blind
    callers leave it False and the gate is skipped rather than faked.
    """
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
        # Forward move. Both hygiene gates apply. Value first: a deal with no
        # value at all is the more basic omission, and naming one problem at a
        # time beats a compound sentence the rep has to unpick.
        if tcv_amount is not None and tcv_amount <= 0:  # value gate
            raise Validation(
                "This deal has no value yet — set a real expected value before "
                "advancing it. A $0 deal doesn't earn pipeline stages.",
            )
        if check_close_date and expected_close_date is None:  # close-date gate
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
    """RD §C.5 outcome guards for any close-won attempt.

    Lost → Won is forbidden forever; the only path back from Lost is the
    governed re-open (sales_manager+, windowed) and then a normal close.
    """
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
    """The governed Won-correction (mirror of the closed-lost re-open).

    A mis-booked win must be correctable — but only where StaffMind is the
    authority and no realized revenue exists:
      * a CLM/contract-backed win is IRREVERTIBLE from StaffMind — the executed
        contract is the authority; disputes belong in the CLM;
      * a win with recorded actuals is blocked — realized revenue cannot
        be un-won; resolve the actuals ledger (signed corrections) first.
    Role + window checks live in the service (same split as re-open).
    """
    if close_outcome not in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
        raise Conflict(
            "Only a won opportunity can have its win reverted. "
            "This deal is not closed-won.",
        )
    if contract_backed:
        raise Conflict(
            "This win is backed by an executed contract synced from the CLM "
            "— the contract is the authority and the win cannot be reverted "
            "from the StaffMind. Handle amendments or termination in the CLM.",
        )
    if has_actuals:
        raise Conflict(
            "Realized revenue (actuals) has been recorded against this deal "
            "— it cannot be un-won. Resolve the actuals ledger with signed "
            "corrections first.",
        )


# RD §C.5 / StageException — the governed exceptions that justify a HARD
# close-won without an executed contract. Each demands an evidence reference.
# §C.5(b)'s three concrete reasons are kept DISTINCT (not one generic bucket)
# because Governance Auditor reports exception rate BY reason monthly — a
# merged bucket can't tell "no CLM used at all" from "CLM was down" from
# "old paper contract surfacing", which is exactly the signal that reporting
# needs. `pass_through_won` (§C.5d) and `sow_attached` (legacy Phase-1
# SOW-attach promotion, pre-dating the CLM integration) are separate,
# already-specific paths and stay as-is.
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
    """RD §C.2 — the close-won evidence gate. A HARD win is a
    revenue-recognition event and must be BACKED by proof:

      * the standard path — an executed contract from CLM (carried as
        `system_authority`, or the opportunity's synced contract ref); or
      * a governed exception (`customer_paper` / `clm_unavailable` /
        `legacy_paper` / `pass_through_won`) that names an `evidence_ref`
        (a doc / PO / interaction reference).

    Exempt: provisional wins (soft, reversible) and the CLM-authority path
    (the executed contract IS the evidence). A hard win with neither a
    contract nor a valid exception+evidence is REFUSED — no unbacked wins
    inflating the book. Autonomy may propose the close; a human supplies the
    evidence and approves.
    """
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
