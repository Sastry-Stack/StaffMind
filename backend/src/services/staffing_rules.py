
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any
from datetime import date, datetime, timedelta
from dataclasses import dataclass, field


STAFFING_TYPES: dict[str, str] = {
    "tm_consulting": "T&M / Consulting",
    "full_time": "Full-Time",
    "sow_package": "SOW / Package",
    "enterprise_account": "Enterprise Account",
}

LEAD_ORIGINS: dict[str, str] = {
    "sales_outreach": "Sales outreach",
    "hiring_manager": "Hiring manager",
}

LEAD_STARTS: dict[str, str] = {
    "account": "Account",
    "contact": "Contact",
    "account_hm": "Account + hiring manager",
    "new_company": "Something new",
}

WORK_MODES: dict[str, str] = {"onsite": "Onsite", "hybrid": "Hybrid", "remote": "Remote"}

STAFFING_TYPE_SHORT: dict[str, str] = {
    "tm_consulting": "T&M",
    "full_time": "Full-Time",
    "sow_package": "SOW",
    "enterprise_account": "Enterprise",
}

AGREEMENT_STATUSES: dict[str, str] = {
    "msa_active": "MSA",
    "previously_pursued": "Previously pursued",
    "personal_connect": "Personal connect",
    "none": "No agreement",
}

AGREEMENT_WARN_DAYS = 90


def agreement_state(status: str | None, end: date | None, today: date) -> str:
    if status != "msa_active":
        return status or "none"
    if end is None:
        return "active"
    if end < today:
        return "expired"
    if (end - today).days <= AGREEMENT_WARN_DAYS:
        return "expiring"
    return "active"


LEAD_STATUS_TO_DB: dict[str, str] = {
    "new": "new",
    "working": "engaged",
    "closed_won": "converted",
    "closed_lost": "disqualified",
    "converted": "converted",
    "disqualified": "disqualified",
}
LEAD_STATUS_FROM_DB: dict[str, str] = {
    "new": "new",
    "attempting_contact": "working",
    "engaged": "working",
    "qualified": "working",
    "converted": "closed_won",
    "disqualified": "closed_lost",
}
LEAD_STATUS_LABELS: dict[str, str] = {
    "new": "New",
    "working": "First meeting / Discovery",
    "closed_won": "Closed Won",
    "closed_lost": "Closed Lost",
}

LEAD_TRANSITIONS: dict[str, frozenset[str]] = {
    "new": frozenset({"working", "closed_lost"}),
    "working": frozenset({"new", "closed_lost"}),
    "closed_lost": frozenset({"working"}),
    "closed_won": frozenset(),
}

POSITION_OUTCOMES: frozenset[str] = frozenset({"open", "won", "lost"})

MIN_POSITIONS = 1
MAX_POSITIONS = 100

DORMANT_AFTER_DAYS = 30


LEAD_STATUS_ALIASES: dict[str, str] = {
    "converted": "closed_won",
    "disqualified": "closed_lost",
}


def canonical_lead_status(word: str | None) -> str:
    w = (word or "").strip().lower()
    return LEAD_STATUS_ALIASES.get(w, w)


def staffing_status(db_status: str | None) -> str:
    return LEAD_STATUS_FROM_DB.get((db_status or "new").lower(), "new")


def can_transition(current: str, target: str) -> bool:
    return target in LEAD_TRANSITIONS.get(current, frozenset())


def period_window(now: datetime, period: str) -> tuple[datetime | None, datetime | None]:
    if period == "week":
        start = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return start, start - timedelta(days=7)
    if period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        prior = (start - timedelta(days=1)).replace(day=1)
        return start, prior
    if period == "quarter":
        q_month = ((now.month - 1) // 3) * 3 + 1
        start = now.replace(month=q_month, day=1, hour=0, minute=0, second=0, microsecond=0)
        prior = (start - timedelta(days=1)).replace(day=1)
        prior = prior.replace(month=((prior.month - 1) // 3) * 3 + 1)
        return start, prior
    if period == "year":
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        return start, start.replace(year=start.year - 1)
    if period == "all":
        return None, None
    raise ValueError(period)


def role_status(outcomes: Iterable[str]) -> str:
    outs = list(outcomes)
    if not outs:
        return "open"
    return "open" if any(o == "open" for o in outs) else "closed"


def rollup_status(statuses: Iterable[str]) -> str:
    sts = list(statuses)
    if not sts:
        return "open"
    return "open" if any(s == "open" for s in sts) else "closed"


@dataclass(frozen=True)
class SeatCounts:
    total: int = 0
    open: int = 0
    won: int = 0
    lost: int = 0

    @property
    def fill_rate(self) -> float | None:
        decided = self.won + self.lost
        return round(self.won / decided, 4) if decided else None


def position_numbers(seats: Iterable[tuple[Any, Any, int]]) -> dict[Any, int]:
    by_role: dict[Any, list[tuple[int, Any]]] = {}
    for pid, rid, seq in seats:
        by_role.setdefault(rid, []).append((int(seq), pid))
    out: dict[Any, int] = {}
    for rows in by_role.values():
        for n, (_seq, pid) in enumerate(sorted(rows, key=lambda r: r[0]), start=1):
            out[pid] = n
    return out


def position_label(number: int | None, role_title: str | None) -> str:
    head = f"Position {number}" if number is not None else "A position"
    return f"{head} of {role_title}" if role_title else head


def count_seats(outcomes: Iterable[str]) -> SeatCounts:
    outs = list(outcomes)
    return SeatCounts(
        total=len(outs),
        open=sum(1 for o in outs if o == "open"),
        won=sum(1 for o in outs if o == "won"),
        lost=sum(1 for o in outs if o == "lost"),
    )


@dataclass
class LeaderRow:
    user_id: str
    name: str
    role: str
    positions_won: int = 0
    positions_lost: int = 0
    open_positions: int = 0
    open_requirements: int = 0
    leads_created: int = 0
    leads_converted: int = 0
    rank: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    positions_won_prior: int = 0

    @property
    def fill_rate(self) -> float | None:
        decided = self.positions_won + self.positions_lost
        return round(self.positions_won / decided, 4) if decided else None

    @property
    def won_delta(self) -> int:
        return self.positions_won - self.positions_won_prior


def rank_leaderboard(rows: list[LeaderRow]) -> list[LeaderRow]:

    def key(r: LeaderRow):
        return (-r.positions_won, -(r.fill_rate or 0.0), r.positions_lost, r.name.lower())

    ordered = sorted(rows, key=key)
    prev: tuple | None = None
    rank = 0
    for i, r in enumerate(ordered, start=1):
        sig = (r.positions_won, r.fill_rate or 0.0, r.positions_lost)
        if sig != prev:
            rank = i
            prev = sig
        r.rank = rank
    return ordered


def validate_requirement_input(
    *, title: str | None, staffing_type: str | None, positions: int | None
) -> list[tuple[str, str]]:
    problems: list[tuple[str, str]] = []
    if not (title or "").strip():
        problems.append(("title", "Name the requirement, e.g. “Mainframe Developer”."))
    if staffing_type not in STAFFING_TYPES:
        problems.append(("staffing_type", "Pick the opportunity type."))
    if positions is None or not (MIN_POSITIONS <= positions <= MAX_POSITIONS):
        problems.append(
            (
                "positions",
                f"Number of positions must be between {MIN_POSITIONS} and {MAX_POSITIONS}.",
            )
        )
    return problems


MONEY_FIELDS: tuple[str, ...] = (
    "bill_rate", "pay_rate", "vms_fee_pct", "salary", "fee_pct", "project_value", "project_cost",
)

TYPE_MONEY_FIELDS: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("bill_rate", "pay_rate"),
    "enterprise_account": ("bill_rate", "pay_rate", "vms_fee_pct"),
    "full_time": ("salary", "fee_pct"),
    "sow_package": ("project_value", "project_cost"),
}
TYPE_REQUIRED_MONEY: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("bill_rate", "pay_rate"),
    "enterprise_account": ("bill_rate", "pay_rate"),
    "full_time": ("salary", "fee_pct"),
    "sow_package": ("project_value", "project_cost"),
}
TYPE_MONEY_SUMS: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "enterprise_account": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "sow_package": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "full_time": ("hiring_fees_won", "hiring_fees_open"),
}


def money_sum_applicable(staffing_type: str | None, key: str) -> bool:
    return key in TYPE_MONEY_SUMS.get(staffing_type or "", ())


def rolled_value(total: Any, known: int, unknown: int) -> Any:
    if known == 0 and unknown > 0:
        return None
    return total


LEAD_MONEY_FIELDS: tuple[str, ...] = (
    "bill_rate", "pay_rate", "salary", "fee_pct", "project_value", "project_cost",
)

LEAD_TYPE_SUMS: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("est_monthly_profit",),
    "enterprise_account": ("est_monthly_profit",),
    "sow_package": ("est_project_profit",),
    "full_time": ("est_hiring_fees",),
}


def lead_sum_applicable(staffing_type: str | None, key: str) -> bool:
    return key in LEAD_TYPE_SUMS.get(staffing_type or "", ())


MONEY_LABELS: dict[str, str] = {
    "bill_rate": "Bill rate",
    "pay_rate": "Pay rate",
    "vms_fee_pct": "VMS fee %",
    "salary": "Salary",
    "fee_pct": "Fee %",
    "project_value": "Project value",
    "project_cost": "Estimated cost",
}
_PCT_FIELDS = frozenset({"vms_fee_pct", "fee_pct"})
MONEY_MAX: dict[str, float] = {
    "bill_rate": 5_000, "pay_rate": 5_000, "vms_fee_pct": 50, "salary": 10_000_000,
    "fee_pct": 100, "project_value": 1_000_000_000, "project_cost": 1_000_000_000,
}


def validate_money(values: Mapping[str, object]) -> list[tuple[str, str]]:
    problems: list[tuple[str, str]] = []
    for f, v in values.items():
        if f not in MONEY_MAX or v is None or v == "":
            continue
        try:
            x = float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            problems.append((f, f"{MONEY_LABELS[f]} must be a number."))
            continue
        if x < 0:
            problems.append((f, f"{MONEY_LABELS[f]} can't be negative."))
        elif x > MONEY_MAX[f]:
            unit = "%" if f in _PCT_FIELDS else ""
            problems.append((f, f"{MONEY_LABELS[f]} can't be more than {MONEY_MAX[f]:,.0f}{unit}."))
    return problems


def money_fields_for(staffing_type: str | None) -> tuple[str, ...]:
    return TYPE_MONEY_FIELDS.get(staffing_type or "", ())


def missing_money(staffing_type: str | None, values: Mapping[str, object]) -> list[str]:
    return [
        f for f in TYPE_REQUIRED_MONEY.get(staffing_type or "", ()) if values.get(f) in (None, "")
    ]


REQUIREMENT_STAGES: dict[str, str] = {
    "open": "Open",
    "sourcing": "Sourcing",
    "submitted": "Submitted",
    "interviewing": "Interviewing",
    "offer": "Offer",
}
STAGE_FLOW: tuple[str, ...] = (*REQUIREMENT_STAGES.keys(), "closed")
STAGE_LABELS: dict[str, str] = {**REQUIREMENT_STAGES, "closed": "Closed"}


def effective_stage(stage: str | None, status: str | None) -> str:
    if status == "closed":
        return "closed"
    return stage if stage in REQUIREMENT_STAGES else "open"


WON_STAGE = "offer"


def stage_after_won(stage: str | None) -> str:
    order = list(REQUIREMENT_STAGES)
    current = stage if stage in REQUIREMENT_STAGES else "open"
    return WON_STAGE if order.index(current) < order.index(WON_STAGE) else current


HIRING_MANAGER_OPTIONAL_TYPES: frozenset[str] = frozenset({"enterprise_account"})


def needs_hiring_manager(types: Iterable[str | None]) -> bool:
    return any(t not in HIRING_MANAGER_OPTIONAL_TYPES for t in types)


HIRING_MANAGER_REQUIRED_MSG = (
    "Add the hiring manager who confirmed this need before creating the opportunity "
    "(only Enterprise Account opportunities may go without one)."
)


REOPEN_STAGE = "sourcing"


def stage_after_reopen(stage: str | None) -> str:
    order = list(REQUIREMENT_STAGES)
    current = stage if stage in REQUIREMENT_STAGES else "open"
    return REOPEN_STAGE if order.index(current) > order.index(REOPEN_STAGE) else current


def next_stage(current: str) -> str | None:
    if current not in REQUIREMENT_STAGES:
        return None
    i = STAGE_FLOW.index(current)
    nxt = STAGE_FLOW[i + 1]
    return nxt if nxt in REQUIREMENT_STAGES else None


def label_of(vocab: Mapping[str, str], code: str | None) -> str | None:
    return vocab.get(code) if code else None


def rollup_stage(open_stages: Iterable[str], all_stages: Iterable[str]) -> str:
    order = {s: i for i, s in enumerate(REQUIREMENT_STAGES)}
    live = [s for s in open_stages if s in order]
    if live:
        return min(live, key=lambda s: order[s])
    done = [s for s in all_stages if s in order]
    return max(done, key=lambda s: order[s]) if done else "open"
