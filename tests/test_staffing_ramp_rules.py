"""AE ramp & recency — the pure rules (0113, the client's "StaffMind Dashboard Outline").

Tombstone for `services/staffing_ramp_rules.py` and the weekly-GP formulas in
`revenue_formulas`. Every example below is the client's own (Jordan day 38,
Maya day 112 with 1 net-new meeting and 12 days since an interview, the
FinCore roll-off), so a change that breaks their reading of the dashboard
breaks here first.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.services import revenue_formulas as rf
from src.services import staffing_ramp_rules as ramp

TODAY = date(2026, 12, 5)


# ---------------------------------------------------------------- tenure & cohort


@pytest.mark.parametrize(
    ("hired", "tenure", "cohort"),
    [
        (date(2026, 10, 28), 38, "days_1_90"),  # Jordan
        (date(2026, 8, 15), 112, "days_91_180"),  # Maya
        (date(2026, 6, 30), 158, "days_91_180"),  # Devon
        (date(2026, 4, 9), 240, "days_181_plus"),  # Elena
        (TODAY, 0, "days_1_90"),  # first day
    ],
)
def test_the_clients_four_aes_land_in_their_cohorts(hired, tenure, cohort) -> None:
    t = ramp.tenure_days(hired, TODAY)
    assert t == tenure
    assert ramp.cohort_for(t) == cohort


def test_cohort_edges_are_inclusive() -> None:
    assert ramp.cohort_for(90) == "days_1_90"
    assert ramp.cohort_for(91) == "days_91_180"
    assert ramp.cohort_for(180) == "days_91_180"
    assert ramp.cohort_for(181) == "days_181_plus"


def test_no_hire_date_or_a_future_one_is_no_tenure_never_a_guess() -> None:
    assert ramp.tenure_days(None, TODAY) is None
    assert ramp.tenure_days(date(2027, 1, 4), TODAY) is None
    assert ramp.cohort_for(None) is None


# ---------------------------------------------------------------- benchmarks


def test_no_stored_config_is_the_clients_defaults() -> None:
    cfg = ramp.normalize_benchmarks(None)
    assert cfg["cohorts"]["days_91_180"]["net_new_meetings_per_week"] == [2, 3]
    assert cfg["cohorts"]["days_91_180"]["flag_days_no_interview"] == 10
    assert cfg["cohorts"]["days_181_plus"]["interviews_per_month"] == [8, None]
    assert cfg["win_pct"] == {"leads": 10, "released": 50, "interviews": 75, "offer": 90}
    assert cfg["alerts"]["rolloff_days"] == 30


def test_a_partial_config_keeps_the_defaults_for_what_it_omits() -> None:
    cfg = ramp.normalize_benchmarks({"win_pct": {"offer": 80}})
    assert cfg["win_pct"]["offer"] == 80
    assert cfg["win_pct"]["released"] == 50
    assert cfg["cohorts"]["days_1_90"]["flag_days_no_net_new"] == 5


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"win_pct": {"offer": 120}}, "win_pct.offer"),
        ({"win_pct": {"offer": "high"}}, "win_pct.offer"),
        ({"alerts": {"rolloff_days": 0}}, "alerts.rolloff_days"),
        ({"cohorts": {"days_1_90": {"net_new_meetings_per_week": [4, 3]}}}, "days_1_90.net_new_meetings_per_week"),
        ({"cohorts": {"days_1_90": {"deals_per_month": [1]}}}, "days_1_90.deals_per_month"),
        ({"cohorts": {"days_91_180": {"flag_days_no_deal": 2.5}}}, "days_91_180.flag_days_no_deal"),
    ],
)
def test_a_bad_edit_is_refused_naming_its_field(raw, field) -> None:
    with pytest.raises(ramp.BenchmarkError) as e:
        ramp.normalize_benchmarks(raw)
    assert e.value.field == field


def test_a_red_flag_can_be_switched_off_with_none() -> None:
    cfg = ramp.normalize_benchmarks({"cohorts": {"days_91_180": {"flag_days_no_deal": None}}})
    assert cfg["cohorts"]["days_91_180"]["flag_days_no_deal"] is None


# ---------------------------------------------------------------- the verdict


def _m(**kw) -> ramp.AeMetrics:
    base = dict(
        tenure=112,
        net_new_last_7=3,
        interviews_last_30=6,
        deals_last_30=2,
        days_since_net_new=1,
        days_since_interview=2,
        days_since_deal=3,
    )
    base.update(kw)
    return ramp.AeMetrics(**base)


def test_maya_is_two_behind_and_the_reasons_say_which() -> None:
    """The client's own diagnosis: 1 net-new meeting and 12 days since her
    last interview, in Days 91–180. (Interviews and deals are kept on target
    here so the example isolates the two misses the client named.)"""
    v = ramp.verdict(_m(net_new_last_7=1, days_since_interview=12), ramp.normalize_benchmarks(None))
    assert v["status"] == "behind"
    assert v["cohort"] == "days_91_180"
    codes = [x["code"] for x in v["misses"]]
    assert codes == ["net_new_meetings", "flag_interview"]
    assert "1 (target 2–3 a week)" in v["misses"][0]["text"]
    assert "12 days" in v["misses"][1]["text"] and "after 10" in v["misses"][1]["text"]
    assert v["flags"] == ["interview"]


def test_an_ae_meeting_every_target_is_on_track() -> None:
    v = ramp.verdict(_m(), ramp.normalize_benchmarks(None))
    assert v == {"status": "on_track", "cohort": "days_91_180", "misses": [], "flags": []}


def test_zero_deals_at_day_38_is_normal() -> None:
    """Jordan: Days 1–90 expects 0–1 deals a month and has no deal red flag."""
    v = ramp.verdict(
        _m(tenure=38, net_new_last_7=4, interviews_last_30=2, deals_last_30=0, days_since_deal=None),
        ramp.normalize_benchmarks(None),
    )
    assert v["status"] == "on_track", v


def test_interview_targets_start_at_day_30_and_the_flag_at_day_45() -> None:
    cfg = ramp.normalize_benchmarks(None)
    early = ramp.verdict(_m(tenure=20, net_new_last_7=4, interviews_last_30=0, days_since_interview=None), cfg)
    assert "interviews" not in [x["code"] for x in early["misses"]]
    assert "flag_interview" not in [x["code"] for x in early["misses"]]
    later = ramp.verdict(_m(tenure=50, net_new_last_7=4, interviews_last_30=0, days_since_interview=None), cfg)
    assert {"interviews", "flag_interview"} <= {x["code"] for x in later["misses"]}


def test_never_having_done_it_counts_from_the_hire_date() -> None:
    """No deal ever, at day 120: that is 120 days without one, not "unknown"."""
    v = ramp.verdict(_m(tenure=120, days_since_deal=None), ramp.normalize_benchmarks(None))
    flag = next(x for x in v["misses"] if x["code"] == "flag_deal")
    assert "120 days" in flag["text"]


def test_no_hire_date_is_not_set_with_no_reasons() -> None:
    v = ramp.verdict(_m(tenure=None), ramp.normalize_benchmarks(None))
    assert v == {"status": "not_set", "cohort": None, "misses": [], "flags": []}


def test_the_verdict_reads_the_orgs_own_limits() -> None:
    tight = ramp.normalize_benchmarks({"cohorts": {"days_91_180": {"flag_days_no_interview": 8}}})
    v = ramp.verdict(_m(days_since_interview=9), tight)
    assert "flag_interview" in [x["code"] for x in v["misses"]]
    loose = ramp.verdict(_m(days_since_interview=9), ramp.normalize_benchmarks(None))
    assert "flag_interview" not in [x["code"] for x in loose["misses"]]


# ---------------------------------------------------------------- attention rules


def test_role_aging_needs_zero_submittals_and_the_limit_passed() -> None:
    assert ramp.role_aging_days(date(2026, 11, 24), 0, TODAY, 7) == 11
    assert ramp.role_aging_days(date(2026, 11, 24), 3, TODAY, 7) is None
    assert ramp.role_aging_days(date(2026, 11, 30), 0, TODAY, 7) is None


def test_feedback_stall_clears_once_a_seat_is_decided_after_the_interview() -> None:
    iv = date(2026, 11, 29)
    assert ramp.feedback_stall_days(iv, None, 1, TODAY, 5) == 6
    assert ramp.feedback_stall_days(iv, date(2026, 12, 1), 1, TODAY, 5) is None
    assert ramp.feedback_stall_days(iv, date(2026, 11, 1), 1, TODAY, 5) == 6  # older decision
    assert ramp.feedback_stall_days(iv, None, 0, TODAY, 5) is None  # nothing left to decide
    assert ramp.feedback_stall_days(date(2026, 12, 2), None, 1, TODAY, 5) is None


def test_rolloff_is_inside_the_window_and_not_already_ended() -> None:
    assert ramp.rolloff_days(date(2026, 12, 31), TODAY, 30) == 26  # FinCore
    assert ramp.rolloff_days(date(2027, 2, 1), TODAY, 30) is None
    assert ramp.rolloff_days(date(2026, 12, 1), TODAY, 30) is None
    assert ramp.rolloff_days(None, TODAY, 30) is None  # Full-Time


def test_the_ae_quiet_limits_are_gone_and_a_stored_one_is_ignored() -> None:
    """2026-12-14: AE gone quiet left the attention queue (the scorecard shows
    an AE's activity). Its two limits went with it; an org that saved them
    earlier is not refused - the values are simply not read."""
    cfg = ramp.normalize_benchmarks({"alerts": {"quiet_no_net_new_days": 9, "rolloff_days": 21}})
    assert set(cfg["alerts"]) == {"role_aging_days", "feedback_stall_days", "rolloff_days"}
    assert cfg["alerts"]["rolloff_days"] == 21
    assert not hasattr(ramp, "quiet_reasons")


# ---------------------------------------------------------------- tags


@pytest.mark.parametrize(
    ("state", "prior", "market"),
    [
        ("active", 0, "existing_msa"),
        ("expiring", 5, "existing_msa"),
        ("expired", 0, "net_new"),
        ("none", 0, "net_new"),
        ("personal_connect", 0, "net_new"),
        ("previously_pursued", 2, "existing_no_msa"),
    ],
)
def test_lead_market(state, prior, market) -> None:
    assert ramp.lead_market(state, prior) == market


def test_meeting_source_suggestion() -> None:
    assert ramp.suggest_meeting_source("net_new", True) == "net_new_lead_list"
    assert ramp.suggest_meeting_source("existing_no_msa", False) == "net_new_lead_list"
    assert ramp.suggest_meeting_source("existing_msa", True) == "msa_new_manager"
    assert ramp.suggest_meeting_source("existing_msa", False) == "msa_check_in"


# ---------------------------------------------------------------- periods


def test_periods_respect_the_fiscal_year() -> None:
    assert ramp.period_start(TODAY, "week") == date(2026, 11, 30)  # Monday
    assert ramp.period_start(TODAY, "mtd") == date(2026, 12, 1)
    assert ramp.period_start(TODAY, "qtd", 1) == date(2026, 10, 1)
    assert ramp.period_start(TODAY, "qtd", 4) == date(2026, 10, 1)  # Apr fiscal: Q3 = Oct–Dec
    assert ramp.period_start(TODAY, "qtd", 2) == date(2026, 11, 1)  # Feb fiscal: Nov–Jan
    assert ramp.period_start(date(2027, 1, 10), "qtd", 2) == date(2026, 11, 1)
    with pytest.raises(ValueError):
        ramp.period_start(TODAY, "year")


def test_fiscal_quarter_label_names_the_year_it_ends_in() -> None:
    assert ramp.fiscal_quarter_label(TODAY, 1) == "Q4 FY2026"
    assert ramp.fiscal_quarter_label(TODAY, 4) == "Q3 FY2027"  # Apr–Mar year ending Mar 2027
    assert ramp.fiscal_quarter_label(date(2026, 3, 10), 4) == "Q4 FY2026"


def test_add_months_clamps_to_the_month_end() -> None:
    assert ramp.add_months(date(2027, 1, 5), 6) == date(2027, 7, 5)
    assert ramp.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert ramp.add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)


# ---------------------------------------------------------------- formulas


def test_weekly_gp_is_the_monthly_rule_at_40_hours() -> None:
    assert rf.staffing_profit_per_week("tm_consulting", 95, 67) == Decimal("1120.00")
    # Enterprise: the VMS fee comes off the bill rate first.
    assert rf.staffing_profit_per_week("enterprise_account", 110, 78, 3) == Decimal("1148.00")
    # Four weeks of the weekly figure is the monthly figure.
    month = rf.staffing_requirement_money("tm_consulting", bill_rate=95, pay_rate=67, won=1)
    assert rf.staffing_profit_per_week("tm_consulting", 95, 67) * 4 == month["monthly_profit_won"]


def test_types_that_do_not_earn_weekly_have_no_weekly_figure() -> None:
    assert rf.staffing_profit_per_week("full_time", 95, 67) is None
    assert rf.staffing_profit_per_week("sow_package", 95, 67) is None
    assert rf.staffing_profit_per_week("tm_consulting", 95, None) is None


def test_project_profit_and_weighting() -> None:
    assert rf.staffing_project_profit(200000, 160000) == Decimal("40000.00")
    assert rf.staffing_project_profit(None, 1) is None
    assert rf.staffing_weighted(6250, 75) == Decimal("4687.50")
    assert rf.staffing_weighted(None, 75) is None


def test_money_targets_default_to_none_and_validate() -> None:
    assert ramp.normalize_benchmarks(None)["targets"] == {
        "weekly_gp_per_week": None, "hiring_fees_per_quarter": None, "sow_profit_per_quarter": None,
    }
    cfg = ramp.normalize_benchmarks({"targets": {"weekly_gp_per_week": 50000, "sow_profit_per_quarter": ""}})
    assert cfg["targets"]["weekly_gp_per_week"] == 50000 and cfg["targets"]["sow_profit_per_quarter"] is None
    for bad in (-1, 1.5, "ten", ramp.TARGET_MAX + 1):
        with pytest.raises(ramp.BenchmarkError) as e:
            ramp.normalize_benchmarks({"targets": {"hiring_fees_per_quarter": bad}})
        assert e.value.field == "targets.hiring_fees_per_quarter"


def test_a_target_restates_between_week_and_quarter_at_13_weeks() -> None:
    assert rf.staffing_target_for_period(1000, "week", "week") == Decimal("1000.00")
    assert rf.staffing_target_for_period(1000, "week", "quarter") == Decimal("13000.00")
    assert rf.staffing_target_for_period(13000, "quarter", "week") == Decimal("1000.00")
    assert rf.staffing_target_for_period(None, "week", "quarter") is None
    # 2026-12-11: a MONTH is a third of a quarter - 13/3 weeks.
    assert rf.staffing_target_for_period(30000, "quarter", "month") == Decimal("10000.00")
    assert rf.staffing_target_for_period(3000, "week", "month") == Decimal("13000.00")
    assert ramp.TARGET_PERIODS == ("week", "month", "quarter")
    assert ramp.TARGET_PERIOD_START["month"] == "mtd"


def test_target_progress_gap_and_percent() -> None:
    p = rf.staffing_target_progress(1000, 200, 300)
    assert p == {"covered": Decimal("500.00"), "gap": Decimal("500.00"), "pct": 50, "won_pct": 20}
    beaten = rf.staffing_target_progress(100, 150, 0)
    assert beaten["gap"] == 0 and beaten["pct"] == 150
    # No target (or a zero one): no gap, no percent — never a division by zero.
    for t in (None, 0):
        none = rf.staffing_target_progress(t, 10, 5)
        assert none["covered"] == Decimal("15.00") and none["gap"] is None and none["pct"] is None


def test_position_steps_and_the_stage_each_reaches() -> None:
    assert list(ramp.POSITION_STEPS) == ["sourcing", "submittal", "interview_completed", "offer"]
    assert ramp.STAGE_FOR_KIND["offer"] == "offer" and ramp.STAGE_FOR_KIND["sourcing"] == "sourcing"
    assert ramp.progress_label("sourcing", None) == "Sourcing"
    assert ramp.progress_label("offer", None) == "Offer"
    assert ramp.progress_label("interview_completed", None) == "Interview"


def test_the_role_shows_the_furthest_open_position_back_as_well_as_forward() -> None:
    f = ramp.role_stage_from_positions
    # The user's case: position 1 put back from Offer to Interview, 2 submitted.
    assert f(["interview_completed", "submittal"]) == "interviewing"
    assert f(["offer", "submittal"]) == "offer"
    assert f(["sourcing", None]) == "sourcing"  # nothing logged = Sourcing
    assert f(["interview_scheduled"]) == "interviewing"
    assert f([]) is None  # no open position: leave the stage alone


def test_an_interview_names_its_round_up_to_third() -> None:
    assert ramp.progress_label("interview_scheduled", "third") == "Third round interview scheduled"
    assert ramp.progress_label("interview_completed", "second") == "Second round interview completed"
    assert "third" in ramp.ROUNDS


def test_progress_label_is_one_wording() -> None:
    assert ramp.progress_label("submittal", None) == "Submitted"
    assert ramp.progress_label("interview_completed", "first") == "First round interview completed"
    assert ramp.progress_label("interview_scheduled", "second") == "Second round interview scheduled"
    assert ramp.progress_label("interview_completed", "final") == "Final round interview completed"
    assert ramp.progress_label("interview_scheduled", None) == "Interview scheduled"
    assert ramp.progress_label("interview_completed", "other") == "Interview completed"
