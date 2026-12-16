"""The ONE resolver for "what did this deal actually book?".

Before this module every won-revenue read in the product went straight to
`Opportunity.tcv_amount` — the rep's PURSUIT ESTIMATE — and called it revenue.
`close_won` now captures a final amount (`won_amount`, migration 0071), so there
are two candidate figures per deal and exactly one correct way to choose between
them. This module is that way.

WHY IT IS NOT IN `revenue_formulas.py`
--------------------------------------
CLAUDE.md rule 5 puts every revenue FORMULA in `revenue_formulas.py`, and this
deliberately does not go there: every function in that module is
`Decimal in → Decimal out` and none of them touches an ORM object. Per-row FIELD
RESOLUTION is not a formula — it decides *which* number to feed the formulas.
Putting an `Opportunity` inside the Formula Library would make the pure module
depend on the model layer and invite real arithmetic to follow it in.

WHY THERE ARE TWO FORMS
-----------------------
Three of the ~20 won-revenue consumers are SQL aggregates that
`group_by(tcv_currency)` and sum server-side over the full scoped population
(deliberately — no row caps, see F-03). A Python resolver cannot reach inside a
`func.sum`. So the same rule exists twice:

  * `booked_amount(opp)`  — the Python form, for row loops
  * `booked_amount_sql()` — `(amount_expr, currency_expr)` COALESCE pair, for
                            `select()` / `group_by()`

Two implementations of one rule is exactly the duplication rule 12 forbids, and
the only defence is that they are TESTED AGAINST EACH OTHER over the same rows
(`tests/integration/test_booked_amount_live.py`). If they ever disagree the
product reports two different won-revenue numbers, which is the entire risk this
work exists to avoid. Do not add a third form.

THE RULE
--------
A captured `won_amount` wins; otherwise fall back to `tcv_amount`. The fallback
is what makes this deployable: every deal won before 0071 has no captured
amount, so NOT ONE NUMBER MOVES on deploy. It also means the book legitimately
mixes captured outcomes with estimates — `basis` is what makes that mix legible
rather than hidden, and it is why callers that report to a human should surface
it.
"""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import ColumnElement, func

from src.models.opportunity import Opportunity

# ---------------------------------------------------------------- provenance
#
# `won_amount_source` values. Not an enum column: this is a provenance LABEL
# whose set will grow with each importer, and a DB enum would need a migration
# per source for no integrity gain (nothing branches on the value — it is read
# by humans deciding what to trust).
SOURCE_REP_ENTRY = "rep_entry"          # a human typed it at close
SOURCE_CLM_CONTRACT = "clm_contract"    # an executed contract stated it
SOURCE_D365_IMPORT = "d365_import"      # migrated from D365 "Actual Revenue"
SOURCE_SISTER_CO = "sister_co"          # a sister company reported the close

VALID_SOURCES = frozenset(
    {
        SOURCE_REP_ENTRY,
        SOURCE_CLM_CONTRACT,
        SOURCE_D365_IMPORT,
        SOURCE_SISTER_CO,
    }
)

# CLM supersedes a human's figure; a human does not overwrite a contract.
# `close_won` and `apply_contract_executed` both consult this rather than each
# encoding its own precedence — the seam where the two paths meet is precisely
# where a silently-lost contracted amount would hide.
_PRECEDENCE = {
    SOURCE_REP_ENTRY: 1,
    SOURCE_D365_IMPORT: 1,
    SOURCE_SISTER_CO: 1,
    SOURCE_CLM_CONTRACT: 2,
}

# What the resolver fell back to, when it fell back.
BASIS_CAPTURED = "captured"      # a real closed-won figure
BASIS_ESTIMATE = "tcv_estimate"  # the pursuit estimate, standing in
BASIS_NONE = "none"              # no amount at all — the deal has no value


class BookedAmount(NamedTuple):
    """Amount + its currency + what it actually is.

    Three fields rather than a bare `(amount, currency)` pair because the
    currency is never optional (FX conversion needs it and the aggregates group
    by it) and because a caller that shows this to a human needs to know whether
    it is reporting an outcome or an estimate. `basis` being part of the return
    value is what stops "captured or not?" from being re-derived at 20 call
    sites.
    """

    amount: Decimal | None
    currency: str
    basis: str

    @property
    def is_captured(self) -> bool:
        return self.basis == BASIS_CAPTURED


def booked_amount(opp: Opportunity) -> BookedAmount:
    """Resolve one opportunity's booked amount. The Python form of the rule.

    Safe to call on ANY opportunity, won or not — it resolves fields and makes
    no claim about outcome. Callers decide what is won; the caller's own
    `close_outcome` filter is the authority on that, not this function.
    """
    if opp.won_amount is not None:
        # The DB check constraint guarantees a currency alongside the amount,
        # but the fallback stays rather than asserting: a resolver is not the
        # place to raise on data it can still read sensibly.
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
    """The SQL form: `(amount_expr, currency_expr)` for use in `select()`.

    Both halves coalesce INDEPENDENTLY, which is only equivalent to the Python
    form because amount and currency are set together — enforced by the 0071
    check constraint and by `set_won_amount` below. That equivalence is the
    thing the paired test pins.

    Usage — note the currency expression must appear in BOTH the select list and
    the `group_by`, or Postgres rejects the statement:

        amount, currency = booked_amount_sql()
        select(currency, func.sum(amount)).group_by(currency)
    """
    return (
        func.coalesce(Opportunity.won_amount, Opportunity.tcv_amount),
        func.coalesce(Opportunity.won_currency, Opportunity.tcv_currency),
    )


def supersedes(existing_source: str | None, new_source: str) -> bool:
    """May `new_source` overwrite an amount already captured by
    `existing_source`?

    Nothing captured yet ⇒ always yes. Otherwise CLM outranks a human or an
    import, and same-rank sources overwrite freely (a rep correcting their own
    entry is a correction, not a conflict) — but an import or a rep entry NEVER
    silently replaces a contracted figure.
    """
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
    """Write a captured amount, or leave the deal alone. Returns whether it wrote.

    The ONE writer, for the same reason there is one resolver: three call sites
    capture an amount (a human at close, the CLM executed-contract handler, the
    D365 importer) and each of them independently getting both-or-neither,
    currency defaulting and precedence right is three chances to corrupt the
    book.

    `amount is None` is a no-op, not a clear — "the user did not state an
    amount" and "the user wants the captured amount removed" are different
    requests, and only `revert_won` makes the second one (via
    `clear_won_amount`). Without that distinction every close_won call that
    omitted the field would silently wipe a contracted figure.
    """
    if amount is None:
        return False
    if source not in VALID_SOURCES:
        raise ValueError(f"Unknown won_amount_source: {source!r}")
    if not supersedes(opp.won_amount_source, source):
        # A rep re-closing a contract-backed deal does not get to replace the
        # contracted figure with a typed one. Silent rather than raising: the
        # caller asked to close a deal, not to fight over an amount, and the
        # contracted number is already the right answer.
        return False
    opp.won_amount = amount
    # Currency defaults to the estimate's, which is the honest inference: the
    # overwhelmingly common case is a deal that closes in the currency it was
    # pursued in, and the DB constraint forbids leaving it NULL beside an
    # amount. A caller that knows better states it.
    resolved_ccy = (currency or opp.tcv_currency or "").strip().upper()[:3]
    if not resolved_ccy:
        # Unreachable through the models (`tcv_currency` is NOT NULL) but
        # raising here names the problem, where letting it through would fail
        # as an opaque check-constraint violation on flush with no hint that a
        # currency was what was missing.
        raise ValueError(
            "A captured won amount needs a currency and none could be resolved."
        )
    opp.won_currency = resolved_ccy
    opp.won_amount_source = source
    return True


def clear_won_amount(opp: Opportunity) -> None:
    """Unset all three fields together — used by `revert_won`.

    Its own function because clearing two of three leaves the row outside the
    check constraint or, worse, inside it with a stale provenance label saying a
    contract stated a figure that is no longer there.
    """
    opp.won_amount = None
    opp.won_currency = None
    opp.won_amount_source = None
