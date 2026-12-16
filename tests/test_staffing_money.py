"""Staffing money — the pure formulas (revenue_formulas, Staffing section) and
the per-type vocabulary (staffing_rules). Tombstone for the V2 screens
(2026-11-27): every Staffing money figure on every screen comes from here.

The worked numbers are the ones on the signed V2 screens, so a change that
moves a figure on paper moves it here first.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.services import revenue_formulas as rf
from src.services import staffing_rules as rules

D = Decimal


# ── profit per hour / margin / fee ───────────────────────────────────────────


def test_tm_profit_is_bill_minus_pay() -> None:
    assert rf.staffing_profit_per_hour(95, 70) == D("25.00")
    assert rf.staffing_margin(D("25"), D("95")) == D("0.2632")


def test_the_vms_fee_comes_off_the_bill_before_profit() -> None:
    # $80 billed, 3% to the VMS ⇒ $77.60 reaches us; minus $62 pay.
    assert rf.staffing_profit_per_hour(80, 62, 3) == D("15.60")


def test_a_missing_rate_is_unknown_not_zero() -> None:
    assert rf.staffing_profit_per_hour(None, 70) is None
    assert rf.staffing_profit_per_hour(95, None) is None
    assert rf.staffing_margin(None, D("95")) is None
    assert rf.staffing_margin(D("10"), D("0")) is None


def test_a_loss_making_rate_shows_as_a_loss() -> None:
    assert rf.staffing_profit_per_hour(60, 70) == D("-10.00")


def test_hiring_fee_is_salary_times_fee_pct() -> None:
    assert rf.staffing_hiring_fee(150_000, 20) == D("30000.00")
    assert rf.staffing_hiring_fee(None, 20) is None


# ── one requirement ──────────────────────────────────────────────────────────


def test_tm_requirement_won_and_open_per_month() -> None:
    m = rf.staffing_requirement_money(
        "tm_consulting", bill_rate=95, pay_rate=70, won=2, open_=1, total=4
    )
    assert m["has_rates"] is True
    assert m["profit_per_hour"] == D("25.00")
    assert m["monthly_billing_won"] == D("30400.00")  # 95 x 160 x 2
    assert m["monthly_profit_won"] == D("8000.00")  # 25 x 160 x 2
    assert m["monthly_profit_open"] == D("4000.00")  # 25 x 160 x 1
    assert m["hiring_fees_won"] is None


def test_enterprise_uses_the_vms_fee_and_tm_ignores_it() -> None:
    ent = rf.staffing_requirement_money(
        "enterprise_account", bill_rate=80, pay_rate=62, vms_fee_pct=3, won=3, total=10, open_=7
    )
    assert ent["profit_per_hour"] == D("15.60")
    assert ent["monthly_profit_won"] == D("7488.00")  # 15.60 x 160 x 3
    assert ent["monthly_billing_won"] == D("38400.00")  # the client still pays $80
    tm = rf.staffing_requirement_money("tm_consulting", bill_rate=80, pay_rate=62, vms_fee_pct=3)
    assert tm["profit_per_hour"] == D("18.00")


def test_full_time_earns_one_time_fees_not_monthly_profit() -> None:
    m = rf.staffing_requirement_money(
        "full_time", salary=150_000, fee_pct=20, won=1, open_=1, total=2
    )
    assert m["hiring_fee"] == D("30000.00")
    assert m["hiring_fees_won"] == D("30000.00")
    assert m["hiring_fees_open"] == D("30000.00")
    assert m["monthly_profit_won"] is None and m["margin"] is None


def test_sow_profit_is_spread_over_its_months_and_shared_by_seats() -> None:
    m = rf.staffing_requirement_money(
        "sow_package", project_value=640_000, project_cost=522_000,
        duration_months=10, won=2, open_=3, total=5,
    )
    assert m["project_profit"] == D("118000.00")
    assert m["margin"] == D("0.1844")
    assert m["monthly_profit_won"] == D("4720.00")  # 11,800/mo x 2/5
    assert m["monthly_profit_open"] == D("7080.00")  # 11,800/mo x 3/5
    assert m["monthly_billing_won"] == D("25600.00")  # 64,000/mo x 2/5


def test_sow_without_a_duration_has_no_monthly_figure() -> None:
    m = rf.staffing_requirement_money(
        "sow_package", project_value=640_000, project_cost=522_000, won=1, total=5
    )
    assert m["project_profit"] == D("118000.00")
    assert m["monthly_profit_won"] is None


@pytest.mark.parametrize("stype", sorted(rules.STAFFING_TYPES))
def test_no_rates_means_no_money_for_every_type(stype: str) -> None:
    m = rf.staffing_requirement_money(stype, won=3, open_=1, total=4, duration_months=12)
    assert m["has_rates"] is False
    assert all(v is None for k, v in m.items() if k != "has_rates")


def test_unknown_type_has_no_money() -> None:
    assert rf.staffing_requirement_money("nonsense", bill_rate=1, pay_rate=1)["has_rates"] is False


# ── leads ────────────────────────────────────────────────────────────────────


def test_lead_estimate_hourly() -> None:
    e = rf.staffing_lead_estimate("tm_consulting", est_positions=5, bill_rate=115, pay_rate=85)
    assert e["est_profit_per_hour"] == D("30.00")
    assert e["est_monthly_profit"] == D("24000.00")  # 30 x 160 x 5


def test_lead_estimate_without_positions_keeps_the_rate_but_no_total() -> None:
    e = rf.staffing_lead_estimate("tm_consulting", est_positions=None, bill_rate=115, pay_rate=85)
    assert e["est_profit_per_hour"] == D("30.00")
    assert e["est_monthly_profit"] is None


def test_lead_estimate_full_time_and_sow() -> None:
    ft = rf.staffing_lead_estimate("full_time", est_positions=2, salary=120_000, fee_pct=20)
    assert ft["est_hiring_fee"] == D("24000.00")
    assert ft["est_hiring_fees"] == D("48000.00")
    sow = rf.staffing_lead_estimate(
        "sow_package", est_positions=5, project_value=640_000, project_cost=522_000
    )
    assert sow["est_project_profit"] == D("118000.00")
    assert sow["est_monthly_profit"] is None


def test_lead_estimate_missing_rates_is_unknown() -> None:
    e = rf.staffing_lead_estimate("tm_consulting", est_positions=3, bill_rate=100)
    assert all(v is None for v in e.values())


# ── vocabulary and validation ────────────────────────────────────────────────


def test_every_type_has_its_money_fields() -> None:
    assert set(rules.TYPE_MONEY_FIELDS) == set(rules.STAFFING_TYPES)
    for t, required in rules.TYPE_REQUIRED_MONEY.items():
        assert set(required) <= set(rules.TYPE_MONEY_FIELDS[t])
    assert "vms_fee_pct" not in rules.TYPE_REQUIRED_MONEY["enterprise_account"]
    assert "vms_fee_pct" not in rules.TYPE_MONEY_FIELDS["tm_consulting"]


def test_missing_money_lists_the_blank_required_fields() -> None:
    assert rules.missing_money("tm_consulting", {"bill_rate": 95}) == ["pay_rate"]
    assert rules.missing_money("enterprise_account", {"bill_rate": 80, "pay_rate": 62}) == []
    assert rules.missing_money("full_time", {}) == ["salary", "fee_pct"]


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"bill_rate": -1}, "bill_rate"),
        ({"fee_pct": 120}, "fee_pct"),
        ({"vms_fee_pct": 60}, "vms_fee_pct"),
        ({"pay_rate": "abc"}, "pay_rate"),
    ],
)
def test_validate_money_refuses_bad_values(values: dict, field: str) -> None:
    problems = rules.validate_money(values)
    assert problems and problems[0][0] == field


def test_validate_money_allows_blanks_and_zero() -> None:
    assert rules.validate_money({"bill_rate": None, "pay_rate": "", "vms_fee_pct": 0}) == []


# ── stage ────────────────────────────────────────────────────────────────────


def test_a_closed_requirement_always_shows_closed() -> None:
    assert rules.effective_stage("interviewing", "closed") == "closed"
    assert rules.effective_stage("interviewing", "open") == "interviewing"
    assert rules.effective_stage(None, "open") == "open"
    assert rules.effective_stage("bogus", "open") == "open"


def test_next_stage_stops_at_offer() -> None:
    assert rules.next_stage("open") == "sourcing"
    assert rules.next_stage("interviewing") == "offer"
    assert rules.next_stage("offer") is None  # only the positions close it
    assert rules.next_stage("closed") is None


def test_closed_is_never_a_stage_a_person_sets() -> None:
    assert "closed" not in rules.REQUIREMENT_STAGES
    assert rules.STAGE_FLOW[-1] == "closed"


@pytest.mark.parametrize(
    ("stage", "after"),
    [
        ("offer", "sourcing"),
        ("interviewing", "sourcing"),
        ("submitted", "sourcing"),
        ("sourcing", "sourcing"),
        ("open", "open"),
        (None, "open"),
    ],
)
def test_a_reopened_requirement_restarts_at_sourcing(stage, after) -> None:
    assert rules.stage_after_reopen(stage) == after


def test_only_enterprise_may_go_without_a_hiring_manager() -> None:
    assert rules.needs_hiring_manager(["tm_consulting"])
    assert rules.needs_hiring_manager(["full_time"])
    assert rules.needs_hiring_manager(["sow_package"])
    assert not rules.needs_hiring_manager(["enterprise_account"])
    # A conversion with any non-Enterprise role needs one.
    assert rules.needs_hiring_manager(["enterprise_account", "full_time"])
    assert not rules.needs_hiring_manager(["enterprise_account", "enterprise_account"])


@pytest.mark.parametrize(
    ("stage", "after"),
    [
        ("open", "offer"),
        ("sourcing", "offer"),
        ("submitted", "offer"),
        ("interviewing", "offer"),
        ("offer", "offer"),
        (None, "offer"),
    ],
)
def test_a_won_position_brings_the_stage_up_to_offer(stage, after) -> None:
    assert rules.stage_after_won(stage) == after


# ── The (i) working behind a requirement's money card ─────────────────────
# Every RESULT line must be the card's own figure (staffing_requirement_money),
# so the working can never disagree with the number it explains.


def _results(w):
    return {s["label"]: s["result"] for s in w["steps"]}


def test_working_enterprise_explains_the_vms_fee_and_the_open_month():
    w = rf.staffing_requirement_working(
        "enterprise_account", bill_rate=95, pay_rate=70, vms_fee_pct=10, won=0, open_=2, total=2,
    )
    r = _results(w)
    assert r["Bill rate after VMS fee"] == "$85.50 / hr"
    assert r["Profit per hour"] == "$15.50 / hr"
    assert r["Margin"] == "16.3%"
    assert r["One position, per month"] == "$2,480"
    assert r["Won, per month"] == "$0 / mo"
    assert r["Open, per month"] == "$4,960 / mo"
    how = {s["label"]: s["how"] for s in w["steps"]}
    assert how["Bill rate after VMS fee"] == "$95 − 10% VMS fee ($9.50)"
    assert how["Open, per month"] == "$2,480 × 2 open"


def test_working_tm_has_no_vms_line():
    w = rf.staffing_requirement_working("tm_consulting", bill_rate=95, pay_rate=70, won=3, open_=1, total=4)
    r = _results(w)
    assert "Bill rate after VMS fee" not in r
    assert r["Profit per hour"] == "$25 / hr"
    assert r["Won, per month"] == "$12,000 / mo"
    assert r["Open, per month"] == "$4,000 / mo"


def test_working_sow_spreads_profit_over_months_and_seats():
    w = rf.staffing_requirement_working(
        "sow_package", project_value=650000, project_cost=550000, duration_months=12, won=1, open_=0, total=1,
    )
    r = _results(w)
    assert r["Project profit"] == "$100,000"
    assert r["Margin"] == "15.4%"
    assert r["Profit per month"] == "$8,333.33"
    assert r["Won, per month"] == "$8,333.33 / mo"
    assert r["Open, per month"] == "$0 / mo"


def test_working_sow_without_duration_says_so():
    w = rf.staffing_requirement_working("sow_package", project_value=650000, project_cost=550000, won=0, open_=1, total=1)
    assert "Profit per month" not in _results(w)
    assert "duration" in w["note"]


def test_working_full_time_hiring_fee():
    w = rf.staffing_requirement_working("full_time", salary=120000, fee_pct=15, won=1, open_=2, total=3)
    r = _results(w)
    assert r["Hiring fee, one hire"] == "$18,000"
    assert r["Earned"] == "$18,000"
    assert r["Still open"] == "$36,000"
    assert "once" in w["note"]


def test_working_is_absent_without_rates():
    assert rf.staffing_requirement_working("tm_consulting", bill_rate=95, won=0, open_=1, total=1) is None
