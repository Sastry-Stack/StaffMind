
from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import ColumnElement, func

from src.models.opportunity import Opportunity

SOURCE_REP_ENTRY = "rep_entry"
SOURCE_CLM_CONTRACT = "clm_contract"
SOURCE_D365_IMPORT = "d365_import"
SOURCE_SISTER_CO = "sister_co"

VALID_SOURCES = frozenset(
    {
        SOURCE_REP_ENTRY,
        SOURCE_CLM_CONTRACT,
        SOURCE_D365_IMPORT,
        SOURCE_SISTER_CO,
    }
)

_PRECEDENCE = {
    SOURCE_REP_ENTRY: 1,
    SOURCE_D365_IMPORT: 1,
    SOURCE_SISTER_CO: 1,
    SOURCE_CLM_CONTRACT: 2,
}

BASIS_CAPTURED = "captured"
BASIS_ESTIMATE = "tcv_estimate"
BASIS_NONE = "none"


class BookedAmount(NamedTuple):

    amount: Decimal | None
    currency: str
    basis: str

    @property
    def is_captured(self) -> bool:
        return self.basis == BASIS_CAPTURED


def booked_amount(opp: Opportunity) -> BookedAmount:
    if opp.won_amount is not None:
        return BookedAmount(
            amount=opp.won_amount,
            currency=opp.won_currency or opp.tcv_currency,
            basis=BASIS_CAPTURED,
        )
    if opp.tcv_amount is not None:
        return BookedAmount(
            amount=opp.tcv_amount,
            currency=opp.tcv_currency,
            basis=BASIS_ESTIMATE,
        )
    return BookedAmount(amount=None, currency=opp.tcv_currency, basis=BASIS_NONE)


def booked_amount_sql() -> tuple[ColumnElement[Decimal], ColumnElement[str]]:
    return (
        func.coalesce(Opportunity.won_amount, Opportunity.tcv_amount),
        func.coalesce(Opportunity.won_currency, Opportunity.tcv_currency),
    )


def supersedes(existing_source: str | None, new_source: str) -> bool:
    if existing_source is None:
        return True
    return _PRECEDENCE.get(new_source, 0) >= _PRECEDENCE.get(existing_source, 0)


def set_won_amount(
    opp: Opportunity,
    *,
    amount: Decimal | None,
    currency: str | None,
    source: str,
) -> bool:
    if amount is None:
        return False
    if source not in VALID_SOURCES:
        raise ValueError(f"Unknown won_amount_source: {source!r}")
    if not supersedes(opp.won_amount_source, source):
        return False
    opp.won_amount = amount
    resolved_ccy = (currency or opp.tcv_currency or "").strip().upper()[:3]
    if not resolved_ccy:
        raise ValueError(
            "A captured won amount needs a currency and none could be resolved."
        )
    opp.won_currency = resolved_ccy
    opp.won_amount_source = source
    return True


def clear_won_amount(opp: Opportunity) -> None:
    opp.won_amount = None
    opp.won_currency = None
    opp.won_amount_source = None
