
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
    booked = booked_amount(_Opp(tcv_amount=Decimal("250000")))
    assert booked.amount == Decimal("250000")
    assert booked.basis == BASIS_ESTIMATE
    assert not booked.is_captured


def test_a_deal_with_no_amount_at_all_resolves_to_none_not_zero():
    booked = booked_amount(_Opp())
    assert booked.amount is None
    assert booked.basis == BASIS_NONE
    assert booked.currency == "USD"


def test_a_captured_amount_carries_its_own_currency():
    opp = _Opp(
        tcv_amount=Decimal("250000"),
        tcv_currency="USD",
        won_amount=Decimal("200000"),
        won_currency="EUR",
    )
    booked = booked_amount(opp)
    assert (booked.amount, booked.currency) == (Decimal("200000"), "EUR")


def test_the_estimate_currency_is_used_when_only_the_amount_is_captured():
    opp = _Opp(
        tcv_amount=Decimal("1"), tcv_currency="GBP", won_amount=Decimal("2")
    )
    assert booked_amount(opp).currency == "GBP"


def test_none_is_a_no_op_not_a_clear():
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
    assert not supersedes(SOURCE_CLM_CONTRACT, SOURCE_REP_ENTRY)
    assert not supersedes(SOURCE_CLM_CONTRACT, SOURCE_D365_IMPORT)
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
    for src in VALID_SOURCES:
        assert supersedes(None, src), src
        assert supersedes(src, src), src


def test_the_sql_form_coalesces_both_halves():
    amount, currency = booked_amount_sql()
    assert "coalesce" in str(amount).lower()
    assert "won_amount" in str(amount) and "tcv_amount" in str(amount)
    assert "coalesce" in str(currency).lower()
    assert "won_currency" in str(currency) and "tcv_currency" in str(currency)


_ROOT = pathlib.Path(__file__).resolve().parents[1]

_LEDGER: dict[str, dict[str, int]] = {
    "src/services/opportunity_service.py": {
        "\"new\": str(tcv_amount) if tcv_amount is not None else None,": 1,
        "\"prior\": str(opp.tcv_amount) if opp.tcv_amount is not None else None,": 1,
        "\"tcv\": \"tcv_amount\",": 1,
        "changes[\"tcv_amount\"] = {": 1,
        "conds.append(Opportunity.tcv_amount <= tcv_max)": 1,
        "func.coalesce(func.sum(Opportunity.tcv_amount), 0),": 1,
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
    },
    "src/services/sister_company_service.py": {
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
    },
}

def _raw_reads(rel: str) -> collections.Counter:
    counter: collections.Counter = collections.Counter()
    for line in (_ROOT / rel).read_text(encoding="utf-8").splitlines():
        code = " ".join(line.split("#", 1)[0].split())
        if "tcv_amount" in code:
            counter[code] += 1
    return counter


@pytest.mark.parametrize("rel", sorted(_LEDGER))
def test_no_new_raw_tcv_amount_read_appears_in_a_won_consumer(rel: str):
    actual = _raw_reads(rel)
    expected = collections.Counter(_LEDGER[rel])
    added = actual - expected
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
    for rel in (
        "src/services/revenue_intelligence_service.py",
        "src/services/sister_company_service.py",
        "src/agents/agt_08_winloss_mining.py",
    ):
        assert (_ROOT / rel).exists(), rel
        assert not _raw_reads(rel), f"{rel} regained a raw tcv_amount read"


def test_the_ledger_names_files_that_exist():
    for rel in _LEDGER:
        assert (_ROOT / rel).exists(), f"ledger names a missing file: {rel}"
