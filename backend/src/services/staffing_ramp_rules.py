
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


MEETING_SOURCES: dict[str, str] = {
    "net_new_lead_list": "Net-new lead list",
    "msa_new_manager": "Existing MSA: new manager",
    "msa_check_in": "Existing MSA: check-in",
}
NET_NEW_SOURCE = "net_new_lead_list"

LOSS_REASONS: dict[str, str] = {
    "rate": "Rate",
    "competitor": "Competitor",
    "client_hold": "Client hold",
    "other": "Other",
}

EVENT_KINDS: dict[str, str] = {
    "sourcing": "Sourcing",
    "submittal": "Submittals sent",
    "interview_scheduled": "Interview scheduled",
    "interview_completed": "Interview completed",
    "offer": "Offer",
}
POSITION_STEPS: dict[str, str] = {
    "sourcing": "sourcing",
    "submittal": "submitted",
    "interview_completed": "interviewing",
    "offer": "offer",
}
STAGE_FOR_KIND: dict[str, str] = {**POSITION_STEPS, "interview_scheduled": "interviewing"}
INTERVIEW_KINDS = frozenset({"interview_scheduled", "interview_completed"})

_POSITION_STAGE_ORDER: tuple[str, ...] = ("sourcing", "submitted", "interviewing", "offer")


def role_stage_from_positions(latest_kinds: list[str | None]) -> str | None:
    if not latest_kinds:
        return None
    stages = [STAGE_FOR_KIND.get(k or "", "sourcing") for k in latest_kinds]
    return max(stages, key=_POSITION_STAGE_ORDER.index)

ROUNDS: dict[str, str] = {
    "first": "First", "second": "Second", "third": "Third", "final": "Final", "other": "Other",
}


def progress_label(kind: str, interview_round: str | None) -> str:
    if kind == "submittal":
        return "Submitted"
    if kind == "sourcing":
        return "Sourcing"
    if kind == "offer":
        return "Offer"
    state = "completed" if kind == "interview_completed" else "scheduled"
    if interview_round in ("first", "second", "third", "final"):
        return f"{ROUNDS[interview_round]} round interview {state}"
    if kind == "interview_completed" and interview_round is None:
        return "Interview"
    return f"Interview {state}"

LEAD_MARKETS: dict[str, str] = {
    "net_new": "Net-new",
    "existing_msa": "Existing MSA",
    "existing_no_msa": "Existing, no MSA",
}

MAX_CANDIDATES = 100


COHORTS: tuple[tuple[str, str, int, int | None], ...] = (
    ("days_1_90", "Days 1–90", 0, 90),
    ("days_91_180", "Days 91–180", 91, 180),
    ("days_181_plus", "Days 181+", 181, None),
)
COHORT_LABELS: dict[str, str] = {k: label for k, label, _lo, _hi in COHORTS}


def tenure_days(hire_date: date | None, today: date) -> int | None:
    if hire_date is None or hire_date > today:
        return None
    return (today - hire_date).days


def cohort_for(tenure: int | None) -> str | None:
    if tenure is None:
        return None
    for key, _label, lo, hi in COHORTS:
        if tenure >= lo and (hi is None or tenure <= hi):
            return key
    return None  # pragma: no cover - the last cohort is open-ended


DEFAULT_BENCHMARKS: dict[str, Any] = {
    "cohorts": {
        "days_1_90": {
            "net_new_meetings_per_week": [3, 4],
            "interviews_per_month": [2, 4],
            "interviews_from_day": 30,
            "deals_per_month": [0, 1],
            "flag_days_no_net_new": 5,
            "flag_days_no_interview": 12,
            "flag_interview_after_day": 45,
            "flag_days_no_deal": None,
        },
        "days_91_180": {
            "net_new_meetings_per_week": [2, 3],
            "interviews_per_month": [5, 7],
            "interviews_from_day": None,
            "deals_per_month": [1, 2],
            "flag_days_no_net_new": None,
            "flag_days_no_interview": 10,
            "flag_interview_after_day": None,
            "flag_days_no_deal": 25,
        },
        "days_181_plus": {
            "net_new_meetings_per_week": [2, 2],
            "interviews_per_month": [8, None],
            "interviews_from_day": None,
            "deals_per_month": [3, None],
            "flag_days_no_net_new": None,
            "flag_days_no_interview": 5,
            "flag_interview_after_day": None,
            "flag_days_no_deal": 14,
        },
    },
    "win_pct": {"leads": 10, "released": 50, "interviews": 75, "offer": 90},
    "targets": {
        "weekly_gp_per_week": None,
        "hiring_fees_per_quarter": None,
        "sow_profit_per_quarter": None,
    },
    "alerts": {
        "role_aging_days": 7,
        "feedback_stall_days": 5,
        "rolloff_days": 30,
    },
}

_RANGE_KEYS = ("net_new_meetings_per_week", "interviews_per_month", "deals_per_month")
_DAY_KEYS = (
    "interviews_from_day",
    "flag_days_no_net_new",
    "flag_days_no_interview",
    "flag_interview_after_day",
    "flag_days_no_deal",
)
WIN_PCT_KEYS = ("leads", "released", "interviews", "offer")
ALERT_KEYS = tuple(DEFAULT_BENCHMARKS["alerts"])
TARGET_KEYS = tuple(DEFAULT_BENCHMARKS["targets"])
TARGET_MAX = 100_000_000

TARGET_MEASURES: tuple[tuple[str, str, str, str], ...] = (
    ("weekly_gp", "Weekly GP (T&M + Enterprise)", "weekly_gp_per_week", "week"),
    ("hiring_fees", "Hiring fees (Full-Time)", "hiring_fees_per_quarter", "quarter"),
    ("sow_profit", "SOW profit", "sow_profit_per_quarter", "quarter"),
)
TARGET_PERIODS = ("week", "month", "quarter")
TARGET_PERIOD_START = {"week": "week", "month": "mtd", "quarter": "qtd"}


class BenchmarkError(ValueError):

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


def _int_or_none(v: Any, field: str, *, lo: int, hi: int, allow_none: bool) -> int | None:
    if v is None or v == "":
        if allow_none:
            return None
        raise BenchmarkError("A number is needed here.", field)
    if isinstance(v, bool):
        raise BenchmarkError("A whole number is needed here.", field)
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BenchmarkError("A whole number is needed here.", field) from None
    if float(v) != n:
        raise BenchmarkError("A whole number is needed here.", field)
    if n < lo or n > hi:
        raise BenchmarkError(f"Must be between {lo} and {hi}.", field)
    return n


def normalize_benchmarks(raw: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_BENCHMARKS)
    raw = raw or {}
    for ck, _label, _lo, _hi in COHORTS:
        src = (raw.get("cohorts") or {}).get(ck) or {}
        dst = out["cohorts"][ck]
        for key in _RANGE_KEYS:
            if key not in src:
                continue
            val = src[key]
            if not isinstance(val, (list, tuple)) or len(val) != 2:
                raise BenchmarkError("A range is two numbers: at least, and at most.", f"{ck}.{key}")
            lo_v = _int_or_none(val[0], f"{ck}.{key}", lo=0, hi=999, allow_none=False)
            hi_v = _int_or_none(val[1], f"{ck}.{key}", lo=0, hi=999, allow_none=True)
            if hi_v is not None and lo_v is not None and hi_v < lo_v:
                raise BenchmarkError("The upper number can't be below the lower one.", f"{ck}.{key}")
            dst[key] = [lo_v, hi_v]
        for key in _DAY_KEYS:
            if key in src:
                dst[key] = _int_or_none(src[key], f"{ck}.{key}", lo=0, hi=999, allow_none=True)
    for key in WIN_PCT_KEYS:
        if key in (raw.get("win_pct") or {}):
            out["win_pct"][key] = _int_or_none(
                raw["win_pct"][key], f"win_pct.{key}", lo=0, hi=100, allow_none=False
            )
    for key in ALERT_KEYS:
        if key in (raw.get("alerts") or {}):
            out["alerts"][key] = _int_or_none(
                raw["alerts"][key], f"alerts.{key}", lo=1, hi=365, allow_none=False
            )
    for key in TARGET_KEYS:
        if key in (raw.get("targets") or {}):
            out["targets"][key] = _int_or_none(
                raw["targets"][key], f"targets.{key}", lo=0, hi=TARGET_MAX, allow_none=True
            )
    return out


STAGE_BUCKETS: dict[str, str] = {
    "open": "released",
    "sourcing": "released",
    "submitted": "interviews",
    "interviewing": "interviews",
    "offer": "offer",
}
PIPELINE_ROWS: tuple[tuple[str, str], ...] = (
    ("leads", "Open leads (estimates)"),
    ("released", "Opportunity released (Open / Sourcing)"),
    ("interviews", "Client interviews (Submitted / Interviewing)"),
    ("offer", "Offer / start pending (Offer)"),
)


@dataclass(frozen=True)
class AeMetrics:

    tenure: int | None
    net_new_last_7: int
    interviews_last_30: int
    deals_last_30: int
    days_since_net_new: int | None
    days_since_interview: int | None
    days_since_deal: int | None


def _range_txt(r: list[int | None]) -> str:
    lo, hi = r
    if hi is None:
        return f"{lo}+"
    return str(lo) if lo == hi else f"{lo}–{hi}"


def verdict(metrics: AeMetrics, cfg: dict[str, Any]) -> dict[str, Any]:
    ck = cohort_for(metrics.tenure)
    if ck is None:
        return {"status": "not_set", "cohort": None, "misses": [], "flags": []}
    b = cfg["cohorts"][ck]
    t = metrics.tenure or 0
    misses: list[dict[str, str]] = []
    flags: list[str] = []

    nn = b["net_new_meetings_per_week"]
    if metrics.net_new_last_7 < nn[0]:
        misses.append({
            "code": "net_new_meetings",
            "text": f"Net-new meetings in the last 7 days: {metrics.net_new_last_7} (target {_range_txt(nn)} a week).",
        })
    iv = b["interviews_per_month"]
    from_day = b.get("interviews_from_day")
    if (from_day is None or t >= from_day) and metrics.interviews_last_30 < iv[0]:
        misses.append({
            "code": "interviews",
            "text": f"Client interviews in the last 30 days: {metrics.interviews_last_30} (target {_range_txt(iv)} a month).",
        })
    dl = b["deals_per_month"]
    if dl[0] and metrics.deals_last_30 < dl[0]:
        misses.append({
            "code": "deals",
            "text": f"Deals won in the last 30 days: {metrics.deals_last_30} (target {_range_txt(dl)} a month).",
        })

    lim = b.get("flag_days_no_net_new")
    since_nn = metrics.days_since_net_new if metrics.days_since_net_new is not None else t
    if lim is not None and since_nn > lim:
        flags.append("net_new")
        misses.append({
            "code": "flag_net_new",
            "text": f"No net-new meeting for {since_nn} days (red flag after {lim}).",
        })
    lim = b.get("flag_days_no_interview")
    after = b.get("flag_interview_after_day")
    since_iv = metrics.days_since_interview if metrics.days_since_interview is not None else t
    if lim is not None and (after is None or t >= after) and since_iv > lim:
        flags.append("interview")
        misses.append({
            "code": "flag_interview",
            "text": f"{since_iv} days since the last client interview (red flag after {lim}).",
        })
    lim = b.get("flag_days_no_deal")
    since_dl = metrics.days_since_deal if metrics.days_since_deal is not None else t
    if lim is not None and since_dl > lim:
        flags.append("deal")
        misses.append({
            "code": "flag_deal",
            "text": f"{since_dl} days since the last deal (red flag after {lim}).",
        })
    return {
        "status": "behind" if misses else "on_track",
        "cohort": ck,
        "misses": misses,
        "flags": flags,
    }


def role_aging_days(released_on: date, submittals: int, today: date, limit: int) -> int | None:
    if submittals > 0:
        return None
    days = (today - released_on).days
    return days if days > limit else None


def feedback_stall_days(
    last_interview_completed: date | None,
    last_decision: date | None,
    open_seats: int,
    today: date,
    limit: int,
) -> int | None:
    if last_interview_completed is None or open_seats <= 0:
        return None
    if last_decision is not None and last_decision >= last_interview_completed:
        return None
    days = (today - last_interview_completed).days
    return days if days > limit else None


def rolloff_days(end_date: date | None, today: date, limit: int) -> int | None:
    if end_date is None:
        return None
    days = (end_date - today).days
    return days if 0 <= days <= limit else None


def has_msa(agreement_state: str | None) -> bool:
    return agreement_state in ("active", "expiring")


def lead_market(agreement_state: str | None, prior_requirements: int) -> str:
    if has_msa(agreement_state):
        return "existing_msa"
    return "existing_no_msa" if prior_requirements > 0 else "net_new"


def suggest_meeting_source(market: str, first_meeting_with_contact: bool) -> str:
    if market != "existing_msa":
        return "net_new_lead_list"
    return "msa_new_manager" if first_meeting_with_contact else "msa_check_in"


PERIODS = ("week", "mtd", "qtd")


def fiscal_quarter_start(today: date, start_month: int = 1) -> date:
    sm = int(start_month or 1)
    offset = (today.month - sm) % 12
    q_month = (sm - 1 + (offset // 3) * 3) % 12 + 1
    year = today.year if q_month <= today.month else today.year - 1
    return date(year, q_month, 1)


def fiscal_quarter_label(today: date, start_month: int = 1) -> str:
    sm = int(start_month or 1)
    q = ((today.month - sm) % 12) // 3 + 1
    fy = today.year if sm == 1 or today.month < sm else today.year + 1
    return f"Q{q} FY{fy}"


def period_start(today: date, period: str, start_month: int = 1) -> date:
    if period == "week":
        return today - timedelta(days=today.weekday())
    if period == "mtd":
        return today.replace(day=1)
    if period == "qtd":
        return fiscal_quarter_start(today, start_month)
    raise ValueError(period)


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, min(d.day, day))
        except ValueError:
            continue
    raise ValueError(d)  # pragma: no cover
