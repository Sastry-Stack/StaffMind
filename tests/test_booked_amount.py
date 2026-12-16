"""The won-amount resolver, and the tripwire that keeps it the ONLY way in.

Two jobs in this file.

1. **The rule itself.** `booked_amount` is a handful of branches, but they are
   the branches that decide what every revenue number in the product means, so
   each one is pinned — including the ones that look too obvious to test
   (`None` is a no-op, not a clear) because those are exactly the ones a future
   "simplification" removes.

2. **The tripwire.** ~20 reads had to move to the resolver at once. Miss one and
   the product reports two different won-revenue figures — the defect CLAUDE.md
   rule 5 exists to prevent, and the kind that shows up as a leadership
   complaint months later rather than as a failing test. So this file carries an
   explicit LEDGER of every remaining raw `tcv_amount` read in the consumer
   files, and fails when a new one appears.

Why a ledger and not a grep for zero: `tcv_amount` is a legitimate, load-bearing
field — it is the pursuit estimate, and open-pipeline reads, weighted pipeline,
the multi-currency rollup and the downsize guard MUST keep using it. "No
`tcv_amount` anywhere" would be wrong. What must never happen again is a
*won-scoped* read of it. That distinction cannot be grepped, so the ledger makes
every surviving read a deliberate, reviewed entry instead.
"""

from __future__ import annotations

import collections
import pathlib
from decimal import Decimal

import pytest

from src.services.booked_amount import (
    BASIS_CAPTURED,
    BASIS_ESTIMATE,
    BASIS_NONE,
    SOURCE_CLM_CONTRACT,
    SOURCE_D365_IMPORT,
    SOURCE_REP_ENTRY,
    SOURCE_SISTER_CO,
    VALID_SOURCES,
    booked_amount,
    booked_amount_sql,
    clear_won_amount,
    set_won_amount,
    supersedes,
)


class _Opp:
    """A field bag, not a model.

    Deliberately not an `Opportunity()`: the resolver reads five attributes and
    must keep working on anything that has them (a SQLAlchemy row, a detached
    instance, a migration-time stub). Constructing the real model here would
    couple these tests to unrelated NOT NULL columns and turn a resolver test
    into a model test.
    """

    def __init__(
        self,
        *,
        tcv_amount=None,
        tcv_currency="USD",
        won_amount=None,
        won_currency=None,
        won_amount_source=None,
    ):
        self.tcv_amount = tcv_amount
        self.tcv_currency = tcv_currency
        self.won_amount = won_amount
        self.won_currency = won_currency
        self.won_amount_source = won_amount_source


# --------------------------------------------------------------- the rule


def test_a_captured_amount_beats_the_estimate():
    opp = _Opp(
        tcv_amount=Decimal("250000"),
        won_amount=Decimal("220000"),
        won_currency="USD",
    )
    booked = booked_amount(opp)
    assert booked.amount == Decimal("220000")
    assert booked.basis == BASIS_CAPTURED
    assert booked.is_captured


def test_no_captured_amount_falls_back_to_the_estimate():
    """The whole reason this ships without moving a single number.

    Every deal won before migration 0071 has `won_amount IS NULL`, so the
    fallback is what makes the change deployable. If this ever stops holding,
    the entire historical book reads as zero.
    """
    booked = booked_amount(_Opp(tcv_amount=Decimal("250000")))
    assert booked.amount == Decimal("250000")
    assert booked.basis == BASIS_ESTIMATE
    assert not booked.is_captured


def test_a_deal_with_no_amount_at_all_resolves_to_none_not_zero():
    """`None` and `Decimal("0")` are different facts.

    A deal nobody has valued is not a deal worth nothing. Callers that need a
    number for arithmetic coerce with `or Decimal("0")` at their own site, which
    keeps the "was it ever valued?" question answerable here.
    """
    booked = booked_amount(_Opp())
    assert booked.amount is None
    assert booked.basis == BASIS_NONE
    assert booked.currency == "USD"  # never None — FX needs something real


def test_a_captured_amount_carries_its_own_currency():
    """A deal pursued in USD can contract in EUR.

    This is the case that makes `won_currency` a real column rather than a
    convenience: returning the estimate's currency beside a captured EUR figure
    would make every downstream FX conversion wrong in the same direction.
    """
    opp = _Opp(
        tcv_amount=Decimal("250000"),
        tcv_currency="USD",
        won_amount=Decimal("200000"),
        won_currency="EUR",
    )
    booked = booked_amount(opp)
    assert (booked.amount, booked.currency) == (Decimal("200000"), "EUR")


def test_the_estimate_currency_is_used_when_only_the_amount_is_captured():
    """Defence in depth behind the 0071 check constraint.

    The DB forbids this row, but a resolver that crashed on it would take down
    a revenue page rather than degrade — so it reads what it can.
    """
    opp = _Opp(
        tcv_amount=Decimal("1"), tcv_currency="GBP", won_amount=Decimal("2")
    )
    assert booked_amount(opp).currency == "GBP"


# ---------------------------------------------------------------- the writer


def test_none_is_a_no_op_not_a_clear():
    """The single most dangerous branch in this module.

    Every `close_won` caller that does not pass an amount reaches
    `set_won_amount(amount=None)`. If that cleared the field, a CLM-executed
    deal re-closed by any other path would silently lose its contracted figure
    — and nothing would fail. Clearing is `revert_won`'s job alone.
    """
    opp = _Opp(
        won_amount=Decimal("5"),
        won_currency="USD",
        won_amount_source=SOURCE_CLM_CONTRACT,
    )
    wrote = set_won_amount(
        opp, amount=None, currency=None, source=SOURCE_REP_ENTRY
    )
    assert wrote is False
    assert opp.won_amount == Decimal("5")
    assert opp.won_amount_source == SOURCE_CLM_CONTRACT


def test_the_writer_sets_all_three_fields_together():
    opp = _Opp(tcv_amount=Decimal("100"), tcv_currency="USD")
    assert set_won_amount(
        opp, amount=Decimal("90"), currency=None, source=SOURCE_REP_ENTRY
    )
    assert (opp.won_amount, opp.won_currency, opp.won_amount_source) == (
        Decimal("90"),
        "USD",
        SOURCE_REP_ENTRY,
    )


def test_the_writer_normalises_the_currency():
    opp = _Opp(tcv_currency="USD")
    set_won_amount(
        opp, amount=Decimal("1"), currency=" eur ", source=SOURCE_REP_ENTRY
    )
    assert opp.won_currency == "EUR"


def test_an_unknown_source_is_refused():
    """Provenance is the field's reason for existing. A typo'd label would make
    a row untrustable without making anything fail, so it fails here."""
    opp = _Opp(tcv_currency="USD")
    with pytest.raises(ValueError, match="won_amount_source"):
        set_won_amount(
            opp, amount=Decimal("1"), currency="USD", source="guess"
        )


def test_a_contract_supersedes_a_human_but_not_the_reverse():
    assert supersedes(None, SOURCE_REP_ENTRY)
    assert supersedes(SOURCE_REP_ENTRY, SOURCE_CLM_CONTRACT)
    assert supersedes(SOURCE_D365_IMPORT, SOURCE_CLM_CONTRACT)
    assert supersedes(SOURCE_SISTER_CO, SOURCE_CLM_CONTRACT)
    # The direction that matters: a rep re-closing a contract-backed deal must
    # not replace the signed figure with a typed one.
    assert not supersedes(SOURCE_CLM_CONTRACT, SOURCE_REP_ENTRY)
    assert not supersedes(SOURCE_CLM_CONTRACT, SOURCE_D365_IMPORT)
    # Same rank overwrites freely — a correction, not a conflict.
    assert supersedes(SOURCE_REP_ENTRY, SOURCE_REP_ENTRY)


def test_a_rep_entry_cannot_overwrite_a_contracted_amount_through_the_writer():
    opp = _Opp(
        tcv_currency="USD",
        won_amount=Decimal("500000"),
        won_currency="USD",
        won_amount_source=SOURCE_CLM_CONTRACT,
    )
    wrote = set_won_amount(
        opp, amount=Decimal("1"), currency="USD", source=SOURCE_REP_ENTRY
    )
    assert wrote is False
    assert opp.won_amount == Decimal("500000")


def test_clearing_removes_the_provenance_too():
    """A stale `won_amount_source` beside a cleared amount would claim a
    contract stated a figure the deal no longer has."""
    opp = _Opp(
        won_amount=Decimal("5"),
        won_currency="EUR",
        won_amount_source=SOURCE_CLM_CONTRACT,
    )
    clear_won_amount(opp)
    assert (opp.won_amount, opp.won_currency, opp.won_amount_source) == (
        None,
        None,
        None,
    )


def test_every_declared_source_has_a_precedence():
    """A source with no precedence entry defaults to rank 0 in `supersedes`,
    which means it could never overwrite anything — including a NULL. Silent
    and total.
    """
    for src in VALID_SOURCES:
        assert supersedes(None, src), src
        assert supersedes(src, src), src


# ------------------------------------------------------------- the SQL form


def test_the_sql_form_coalesces_both_halves():
    """The Python and SQL forms are two implementations of one rule; their
    agreement over real rows is pinned in
    `tests/integration/test_booked_amount_live.py`. This only asserts the SQL
    is SHAPED right — in particular that the currency coalesces too, because a
    `group_by(tcv_currency)` beside a coalesced amount is the FX bug this
    module exists to prevent.
    """
    amount, currency = booked_amount_sql()
    assert "coalesce" in str(amount).lower()
    assert "won_amount" in str(amount) and "tcv_amount" in str(amount)
    assert "coalesce" in str(currency).lower()
    assert "won_currency" in str(currency) and "tcv_currency" in str(currency)


# ------------------------------------------------------------- the tripwire

_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Every remaining raw `tcv_amount` read in the won-consumer files, with its
# exact source text and how many times it appears. Generated from the tree at
# the time the ~20 consumers were migrated.
#
# TO ADD AN ENTRY you must first answer: is this read WON-SCOPED? If a won or
# won_provisional deal can reach this line, it must go through
# `booked_amount()` and NOT into this ledger. Only estimate-scoped reads belong
# here — open pipeline, weighted pipeline, the multi-currency rollup over all
# deals, the downsize guard, the create/update field plumbing, and the
# deliberate estimate-vs-outcome comparisons.
_LEDGER: dict[str, dict[str, int]] = {
    "src/services/opportunity_service.py": {
        "\"new\": str(tcv_amount) if tcv_amount is not None else None,": 1,
        "\"prior\": str(opp.tcv_amount) if opp.tcv_amount is not None else None,": 1,
        "\"tcv\": \"tcv_amount\",": 1,
        "changes[\"tcv_amount\"] = {": 1,
        "conds.append(Opportunity.tcv_amount <= tcv_max)": 1,
        # summarize(): the ESTIMATE rollup, reported as `tcv` and always
        # accompanied by a `booked` measure built from booked_amount_sql() —
        # so a won population is never described by what it was hoped to be
        # worth. Same split the grid shows as Expected value vs Closed Amount.
        "func.coalesce(func.sum(Opportunity.tcv_amount), 0),": 1,
        # summarize(): the (amount, probability) column fetch the Formula
        # Library weights. Weighted pipeline is estimate-scoped by definition
        # — a closed deal has no pipeline value left to weight.
        "Opportunity.tcv_amount,": 1,
        "conds.append(Opportunity.tcv_amount >= tcv_min)": 1,
        "delta_pct = downsize_reduction_pct(opp.tcv_amount, new_tcv)": 1,
        "elif opp.tcv_amount is None:": 1,
        "existing.tcv_amount = opp.tcv_amount or Decimal(\"0\")": 1,
        "forecast_amount = rf.weighted_pipeline([(opp.tcv_amount, opp.probability_pct)])": 1,
        "if \"tcv_amount\" in changes:": 1,
        "if kwargs.get(\"tcv_amount\") is None and lead.estimated_value is not None:": 1,
        "if new_tcv >= opp.tcv_amount:": 1,
        "if opp.tcv_amount is None:": 1,
        "if tcv_amount_set and opp.tcv_amount != tcv_amount:": 1,
        "kwargs[\"tcv_amount\"] = lead.estimated_value": 1,
        "opp.tcv_amount = new_tcv": 1,
        "opp.tcv_amount = tcv_amount": 1,
        "original_tcv = opp.tcv_amount": 1,
        "tcv_amount: Decimal | None = None,": 2,
        "tcv_amount=opp.tcv_amount if opp.tcv_amount is not None else Decimal(\"0\"),": 1,
        "tcv_amount=opp.tcv_amount or Decimal(\"0\"),": 1,
        "tcv_amount=tcv_amount,": 1,
        "tcv_amount_set: bool = False,": 1,
    },
    "src/services/target_forecast_service.py": {
        "\"opp_tcv_amount\": str(opp.tcv_amount) if opp.tcv_amount is not None else None,": 1,
        "Opportunity.tcv_amount,": 2,
        "opp.tcv_amount is not None and Decimal(total_amount) == Decimal(opp.tcv_amount)": 1,
        "rf.weighted_pipeline([(o.tcv_amount, o.probability_pct)]),": 1,
    },
    "src/services/goal_service.py": {
        "if o.tcv_amount is None:": 1,
        "open_pairs.append((o.tcv_amount, o.probability_pct))": 1,
    },
    "src/services/export_service.py": {
        "amount=o.tcv_amount,": 1,
        "by_currency.get(o.tcv_currency, Decimal(\"0\")) + o.tcv_amount": 1,
        "if o.tcv_amount is None:": 1,
        "tcv = o.tcv_amount or Decimal(\"0\")": 1,
    },
    "src/services/revenue_intelligence_service.py": {
        # Fully migrated — every read here goes through the resolver.
    },
    "src/services/sister_company_service.py": {
        # Fully migrated — every read here goes through the resolver.
    },
    "src/services/bob_snapshot_service.py": {
        "\"estimated_tcv_amount\": (": 1,
        "\"tcv_amount\": (": 1,
        "str(opp.tcv_amount) if opp.tcv_amount is not None else None": 1,
    },
    "src/services/delivery_pmo_handoff_service.py": {
        "str(opp.tcv_amount) if opp.tcv_amount is not None else None": 1,
    },
    "src/routers/reports.py": {
        "\"tcv\": str(o.tcv_amount or Decimal(\"0\")),": 2,
        "amount=o.tcv_amount,": 1,
        "bucket[\"in_pipeline\"] += rf.weighted_pipeline([(o.tcv_amount, o.probability_pct)])": 1,
        "by_currency.get(o.tcv_currency, Decimal(\"0\")) + o.tcv_amount": 1,
        "if o.tcv_amount is None:": 1,
        "if o.tcv_amount is not None:": 1,
        "tcv = await _to_reporting(o.tcv_amount or Decimal(\"0\"), o.tcv_currency)": 1,
        "tcv = o.tcv_amount or Decimal(\"0\")": 2,
    },
    "src/jobs/tasks.py": {
        "elif opp.has_promise and opp.tcv_amount is not None:": 1,
        "expected = rf.weighted_pipeline([(opp.tcv_amount, opp.probability_pct)])": 1,
    },
    "src/agents/agt_08_winloss_mining.py": {
        # Fully migrated — every read here goes through the resolver.
    },
}

def _raw_reads(rel: str) -> collections.Counter:
    """Count non-comment source lines mentioning `tcv_amount`, normalised.

    Comments are stripped so that DOCUMENTING this work (which necessarily
    names the field) cannot trip the tripwire, and whitespace is collapsed so
    that reformatting cannot either. Both are deliberate: a tripwire that fires
    on a re-indent gets deleted by the third person who hits it, and then it
    protects nothing.
    """
    counter: collections.Counter = collections.Counter()
    for line in (_ROOT / rel).read_text(encoding="utf-8").splitlines():
        code = " ".join(line.split("#", 1)[0].split())
        if "tcv_amount" in code:
            counter[code] += 1
    return counter


@pytest.mark.parametrize("rel", sorted(_LEDGER))
def test_no_new_raw_tcv_amount_read_appears_in_a_won_consumer(rel: str):
    """The tripwire. A NEW raw `tcv_amount` read here is a defect until proven
    otherwise.

    Read the failure message, then answer one question: can a WON or
    WON_PROVISIONAL deal reach the line you added?

      - yes  ⇒ it is a bug. Use `booked_amount(opp)` (or `booked_amount_sql()`
               inside a `select`). Do not add it below.
      - no   ⇒ it is an estimate-scoped read. Add it to `_LEDGER` with a
               comment saying which scope it serves.

    Removals are NOT failures — a read leaving this ledger means someone routed
    it through the resolver, which is the direction of travel.
    """
    actual = _raw_reads(rel)
    expected = collections.Counter(_LEDGER[rel])
    added = actual - expected
    # NOTE the message is assembled with an explicit newline constant
    # rather than an escape: a tripwire whose FAILURE MESSAGE is the whole
    # point is worth making unbreakable by copy-paste.
    nl = chr(10)
    detail = nl.join(
        f"  ({n}x) {t}" for t, n in sorted(added.items())
    )
    assert not added, (
        f"{rel} gained {sum(added.values())} raw `tcv_amount` read(s) "
        f"not in the ledger:" + nl + detail + nl + nl
        + "If a won/won_provisional deal can reach it, route it through "
        "booked_amount() instead. If it is estimate-scoped (open "
        "pipeline, weighted pipeline, the all-deals currency rollup, the "
        "downsize guard, field plumbing), add it to _LEDGER in "
        "tests/test_booked_amount.py with a comment naming the scope it "
        "serves."
    )


def test_the_fully_migrated_consumers_stay_fully_migrated():
    """Three files have ZERO raw reads left. That is worth asserting on its own
    — an empty dict in the ledger reads like an oversight, and the
    parametrised test above would pass vacuously if the file were deleted or
    renamed."""
    for rel in (
        "src/services/revenue_intelligence_service.py",
        "src/services/sister_company_service.py",
        "src/agents/agt_08_winloss_mining.py",
    ):
        assert (_ROOT / rel).exists(), rel
        assert not _raw_reads(rel), f"{rel} regained a raw tcv_amount read"


def test_the_ledger_names_files_that_exist():
    """A renamed consumer would silently drop out of coverage: the
    parametrised test would try to read a missing path and error, but a ledger
    entry pointing nowhere is the more likely and quieter failure."""
    for rel in _LEDGER:
        assert (_ROOT / rel).exists(), f"ledger names a missing file: {rel}"
