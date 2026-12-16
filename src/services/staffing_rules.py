"""Staffing — the pure half. Vocabularies, lifecycles and the leaderboard.

No database, no ORM, no actor: every decision about what a Staffing value MEANS
lives here and is unit-testable on its own (same split as `coach_rules` /
`DealCoachService`). `staffing_service.py` loads rows and applies these.

THE STAFFING MODEL IN ONE PARAGRAPH (Srikanth, 2026-11)
------------------------------------------------------
Accounts are a SHARED list of client companies. At a client, a HIRING MANAGER
owns open roles. A LEAD is a possible need raised against an account (usually
via its hiring manager) and assigned to one person. Once the need is confirmed
the lead CONVERTS into one or more REQUIREMENTS — one per role, each with its
own type and number of POSITIONS. Each position is WON (we filled it) or LOST.
Candidates and submissions are out of scope; they live in the recruiting system.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any
from datetime import date, datetime, timedelta
from dataclasses import dataclass, field

# ── Vocabularies ─────────────────────────────────────────────────────────────

#: The four Staffing engagement types, on leads AND requirements.
STAFFING_TYPES: dict[str, str] = {
    "tm_consulting": "T&M / Consulting",
    "full_time": "Full-Time",
    "sow_package": "SOW / Package",
    "enterprise_account": "Enterprise Account",
}

#: Where a Staffing lead came from.
LEAD_ORIGINS: dict[str, str] = {
    "sales_outreach": "Sales outreach",
    "hiring_manager": "Hiring manager",
}

#: Where a lead STARTED (0115) — an exclusive choice on the lead form, each
#: branch requiring its own inputs (CLAUDE.md rule 11):
#:   account     — an account we know; the hiring manager may come later
#:   contact     — a person at an account (any contact, not only a hiring manager)
#:   account_hm  — an account AND its hiring manager, both known
#:   new_company — a company we had never dealt with, created for this lead
#: Not the same as LEAD_ORIGINS, which says how we HEARD of the need.
LEAD_STARTS: dict[str, str] = {
    "account": "Account",
    "contact": "Contact",
    "account_hm": "Account + hiring manager",
    "new_company": "Something new",
}

WORK_MODES: dict[str, str] = {"onsite": "Onsite", "hybrid": "Hybrid", "remote": "Remote"}

#: Short type names for dense tables ("T&M", "SOW") — the screens use them.
STAFFING_TYPE_SHORT: dict[str, str] = {
    "tm_consulting": "T&M",
    "full_time": "Full-Time",
    "sow_package": "SOW",
    "enterprise_account": "Enterprise",
}

#: The relationship Pinacca has with a client company (0099). Only an ACTIVE
#: MSA counts as "with agreement"; the others say how we know them.
AGREEMENT_STATUSES: dict[str, str] = {
    "msa_active": "MSA",
    "previously_pursued": "Previously pursued",
    "personal_connect": "Personal connect",
    "none": "No agreement",
}

#: An MSA inside this many days of its end date shows "expires <date>".
AGREEMENT_WARN_DAYS = 90


def agreement_state(status: str | None, end: date | None, today: date) -> str:
    """`active` | `expiring` | `expired` | the non-MSA status itself."""
    if status != "msa_active":
        return status or "none"
    if end is None:
        return "active"
    if end < today:
        return "expired"
    if (end - today).days <= AGREEMENT_WARN_DAYS:
        return "expiring"
    return "active"


#: Staffing lead lifecycle, mapped onto the existing `lead_status_enum` so no
#: type migration is needed: Staffing's "Working" IS the platform's `engaged`.
#: Services labels and gates are untouched — Staffing leads are only ever read
#: and written through the Staffing API.
#: Srikanth, 2026-11-30: "convert to requirements is not the right one...
#: the lead will be closed as won. Let's call it closed won, closed lost."
#:
#: A lead ends the way an opportunity ends, because that is what it is: a
#: pursuit that either produced work or did not. "Converted" described the
#: mechanism (requirements were created); "Closed Won" describes the OUTCOME,
#: which is the thing a salesperson is measured on and the thing the word has
#: to carry on a card.
#:
#: Only the vocabulary moves. The stored enum stays `converted` /
#: `disqualified` — this mapping layer exists precisely so a Staffing word can
#: change without a type migration and without touching Services, where
#: "converted" still means a lead that became an opportunity.
LEAD_STATUS_TO_DB: dict[str, str] = {
    "new": "new",
    "working": "engaged",
    "closed_won": "converted",
    "closed_lost": "disqualified",
    # Accepted on INPUT so a saved view, a bookmarked filter URL or an
    # in-flight client keeps working. Never emitted — see LEAD_STATUS_FROM_DB.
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
#: 2026-12-10 (Srikanth & Narahari): the middle stage is the FIRST MEETING —
#: discovery happens there, so that is what the stage is called. Only the
#: word changed ("Working" before); the key and the stored enum did not.
#: Closed Won / Closed Lost stay as chosen on 2026-11-30.
LEAD_STATUS_LABELS: dict[str, str] = {
    "new": "New",
    "working": "First meeting / Discovery",
    "closed_won": "Closed Won",
    "closed_lost": "Closed Lost",
}

#: Moves a person may make by hand. Closing WON has its own endpoint (it
#: creates the requirements the win consists of); it is never a status change,
#: because a win with no requirements behind it is a claim rather than an
#: outcome.
LEAD_TRANSITIONS: dict[str, frozenset[str]] = {
    "new": frozenset({"working", "closed_lost"}),
    "working": frozenset({"new", "closed_lost"}),
    "closed_lost": frozenset({"working"}),  # reopen — a reason is required
    "closed_won": frozenset(),
}

POSITION_OUTCOMES: frozenset[str] = frozenset({"open", "won", "lost"})

#: Bounds on a requirement's seats. A requirement for 0 people is not a need,
#: and a three-digit request is a typo far more often than a real order.
MIN_POSITIONS = 1
MAX_POSITIONS = 100

#: An account with no activity for this many days is DORMANT (Srikanth's
#: "no contact in 30 days"). Derived at read time, never stored.
DORMANT_AFTER_DAYS = 30


#: Words a caller may still send for the two renamed outcomes. Input only —
#: nothing emits these, so the UI converges on one spelling while a saved view
#: or a bookmarked filter URL written before the rename keeps working.
LEAD_STATUS_ALIASES: dict[str, str] = {
    "converted": "closed_won",
    "disqualified": "closed_lost",
}


def canonical_lead_status(word: str | None) -> str:
    """The one spelling of a Staffing lead status, from any accepted one.

    Called at the edge, so every comparison inside the service is against a
    single vocabulary. Without it the aliases would reach `can_transition`,
    which knows only the canonical words, and a legacy client's perfectly
    valid request would be refused as an illegal move.
    """
    w = (word or "").strip().lower()
    return LEAD_STATUS_ALIASES.get(w, w)


def staffing_status(db_status: str | None) -> str:
    """The Staffing word for a stored lead status."""
    return LEAD_STATUS_FROM_DB.get((db_status or "new").lower(), "new")


def can_transition(current: str, target: str) -> bool:
    return target in LEAD_TRANSITIONS.get(current, frozenset())


def period_window(now: datetime, period: str) -> tuple[datetime | None, datetime | None]:
    """(start of this period, start of the one before it).

    `None, None` for "all": there is no period before everything, and
    inventing one would put a zero in a comparison that has no meaning.

    The prior window is the same CALENDAR period, not "the same number of days
    ago" — a month is what people compare months to, and a 30-day lookback
    would silently shift every boundary.
    """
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
    """A ROLE is OPEN while any of its seats is open, CLOSED once every seat
    has an outcome.

    Renamed from `requirement_status` in 0104, when roles arrived between the
    requirement and its seats. The logic is unchanged — it was always "roll up
    the seats" — but it now describes the level it actually operates on, and
    the requirement's own status is a roll-up of THESE (`rollup_status`).

    A role with no seats at all cannot exist (MIN_POSITIONS), but if one is
    ever read it is reported open — "nothing decided" is the honest reading,
    and closed would hide it from every open-work list.
    """
    outs = list(outcomes)
    if not outs:
        return "open"
    return "open" if any(o == "open" for o in outs) else "closed"


def rollup_status(statuses: Iterable[str]) -> str:
    """A REQUIREMENT is open while any of its roles is open.

    The same shape as `role_status` one level up, and deliberately a separate
    function rather than the same one called twice: the two take different
    vocabularies. A role rolls up seat OUTCOMES (open / won / lost); a
    requirement rolls up role STATUSES (open / closed). Passing one to the
    other would quietly treat "won" as "not open" and happen to be right,
    which is the kind of coincidence that stops being true the moment a third
    outcome is added.

    No roles ⇒ open, for the same reason a role with no seats is open: the
    engagement exists and nothing about it has been settled.
    """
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
        """Won / decided. None until something is decided — a rate over zero
        decisions is not 0%, it is unknown."""
        decided = self.won + self.lost
        return round(self.won / decided, 4) if decided else None


def position_numbers(seats: Iterable[tuple[Any, Any, int]]) -> dict[Any, int]:
    """Each position's number WITHIN ITS ROLE - 1, 2, 3 in the order the
    seats were made - from (position_id, role_id, seq) rows (2026-12-09).

    The stored `seq` stays unique across the whole opportunity (the database
    keys it that way, and history refers to it); this is the number every
    screen and message SHOWS, because a role's list read "5, 6, 7, 8" after
    the first role's four seats. Seats are never deleted one by one, so a
    position keeps its number."""
    by_role: dict[Any, list[tuple[int, Any]]] = {}
    for pid, rid, seq in seats:
        by_role.setdefault(rid, []).append((int(seq), pid))
    out: dict[Any, int] = {}
    for rows in by_role.values():
        for n, (_seq, pid) in enumerate(sorted(rows, key=lambda r: r[0]), start=1):
            out[pid] = n
    return out


def position_label(number: int | None, role_title: str | None) -> str:
    """How a message names a position ("Position 2 of .NET Developer"), so
    the per-role number is never read without its role."""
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


# ── Leaderboard ──────────────────────────────────────────────────────────────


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
    #: Seats won in the PREVIOUS period of the same length. Srikanth,
    #: 2026-11-30: "the others closed 5, you only closed zero... last week.
    #: That type of comparison."
    positions_won_prior: int = 0

    @property
    def fill_rate(self) -> float | None:
        decided = self.positions_won + self.positions_lost
        return round(self.positions_won / decided, 4) if decided else None

    @property
    def won_delta(self) -> int:
        """This period minus the one before it. A plain count difference.

        Deliberately NOT a percentage: going from 0 to 1 is not an infinite
        improvement, and a percentage over a single-digit base is noise
        dressed as a measurement.
        """
        return self.positions_won - self.positions_won_prior


def rank_leaderboard(rows: list[LeaderRow]) -> list[LeaderRow]:
    """Order by positions WON (the number the team is measured on), then fill
    rate, then fewer losses, then name — fully deterministic, so two people
    with identical numbers never swap places between page loads. Equal
    (won, fill-rate, lost) share a rank, the way a sports table does."""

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
    """Field-level problems with a requirement, as (field, sentence) pairs —
    empty when it is valid. The service raises the first; the UI's guard
    already blocks each one on the field it belongs to."""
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


# ── Money fields per type (2026-11-27) ───────────────────────────────────────
# WHICH rates a requirement (or lead) of each type carries. The arithmetic on
# them lives in revenue_formulas (the Formula Library); this is only the
# vocabulary and its validation.

#: Every money column a requirement can hold.
MONEY_FIELDS: tuple[str, ...] = (
    "bill_rate", "pay_rate", "vms_fee_pct", "salary", "fee_pct", "project_value", "project_cost",
)

#: The fields each type uses, and which of them must be filled for the type's
#: money to be known. Enterprise's VMS fee is optional (no VMS ⇒ blank).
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
#: Which roll-up figures each requirement TYPE can produce at all.
#:
#: This is what tells "we don't know yet" apart from "not applicable". A
#: Full-Time requirement has no monthly billing — that is not a gap, it is the
#: shape of the product — while a T&M requirement with no rates entered has a
#: monthly billing that nobody has supplied. Summing both as 0 makes them the
#: same pixel on a card, and the error only ever runs one way: understatement.
#:
#: `sow_package` IS listed against the monthly figures, deliberately. An SOW
#: priced but with no duration produces `has_rates=True` and monthly figures of
#: None (see `revenue_formulas.staffing_requirement_money`), so it used to be
#: counted as neither priced nor unpriced and simply vanished from the roll-up
#: while the card still claimed every requirement was accounted for.
TYPE_MONEY_SUMS: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "enterprise_account": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "sow_package": ("monthly_billing_won", "monthly_profit_won", "monthly_profit_open"),
    "full_time": ("hiring_fees_won", "hiring_fees_open"),
}


def money_sum_applicable(staffing_type: str | None, key: str) -> bool:
    """Could a requirement of this type ever contribute to `key`?"""
    return key in TYPE_MONEY_SUMS.get(staffing_type or "", ())


def rolled_value(total: Any, known: int, unknown: int) -> Any:
    """The figure a card should show for one roll-up key.

    `None` when NOTHING in scope could be priced — the honest "no rates yet",
    which the UI renders as a dash rather than as $0.

    A partial roll-up still shows its total: hiding a real $40,000 because one
    of five requirements is unpriced would be its own lie. The count of what is
    missing travels beside it (`*_unknown`) so the card can say so.

    Zero is a real answer and survives: a fully priced requirement with no won
    seats bills nothing this month, and that is a fact, not an absence.
    """
    if known == 0 and unknown > 0:
        return None
    return total


#: A lead's estimates are the same fields, minus the VMS fee.
LEAD_MONEY_FIELDS: tuple[str, ...] = (
    "bill_rate", "pay_rate", "salary", "fee_pct", "project_value", "project_cost",
)

#: The lead-estimate twin of TYPE_MONEY_SUMS. A lead has no duration, so an
#: SOW lead offers a project profit and never a monthly one.
LEAD_TYPE_SUMS: dict[str, tuple[str, ...]] = {
    "tm_consulting": ("est_monthly_profit",),
    "enterprise_account": ("est_monthly_profit",),
    "sow_package": ("est_project_profit",),
    "full_time": ("est_hiring_fees",),
}


def lead_sum_applicable(staffing_type: str | None, key: str) -> bool:
    """Could a lead of this type ever carry an estimate for `key`?"""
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
#: Upper bounds that catch typos ($9,500/hr) without second-guessing a deal.
MONEY_MAX: dict[str, float] = {
    "bill_rate": 5_000, "pay_rate": 5_000, "vms_fee_pct": 50, "salary": 10_000_000,
    "fee_pct": 100, "project_value": 1_000_000_000, "project_cost": 1_000_000_000,
}


def validate_money(values: Mapping[str, object]) -> list[tuple[str, str]]:
    """(field, sentence) for every money value that is out of range. Blank is
    allowed (rates may be entered later); a value must be ≥ 0 and under the
    field's ceiling."""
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
    """The required money fields of this type that are still blank."""
    return [
        f for f in TYPE_REQUIRED_MONEY.get(staffing_type or "", ()) if values.get(f) in (None, "")
    ]


# ── Requirement stage (set by the owner) ─────────────────────────────────────
# Without submissions the StaffMind cannot SEE whether candidates were sent or
# interviewed, so the in-between stages are moved by the requirement's owner.
# The last step is never typed: a requirement is Closed when every position is
# Won or Lost (role_status), exactly as before.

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
    """What the requirement shows: Closed whenever its seats are all decided,
    otherwise the stage the owner set (Open if never set)."""
    if status == "closed":
        return "closed"
    return stage if stage in REQUIREMENT_STAGES else "open"


#: A WON position means an offer was made and accepted, so the requirement is
#: at least at Offer. Marking one Won moves an earlier stage up to Offer (the
#: stage is the owner's manual update and may have lagged behind the fact).
WON_STAGE = "offer"


def stage_after_won(stage: str | None) -> str:
    """The stage a requirement shows once a position is marked Won: Offer, or
    the current stage if it is already there."""
    order = list(REQUIREMENT_STAGES)
    current = stage if stage in REQUIREMENT_STAGES else "open"
    return WON_STAGE if order.index(current) < order.index(WON_STAGE) else current


#: A requirement is a CONFIRMED need, and somebody confirmed it: the hiring
#: manager. Converting a lead or creating a requirement therefore needs one —
#: except an Enterprise Account need, which often arrives through the client's
#: VMS / procurement before a named hiring manager is known.
HIRING_MANAGER_OPTIONAL_TYPES: frozenset[str] = frozenset({"enterprise_account"})


def needs_hiring_manager(types: Iterable[str | None]) -> bool:
    """True when any of these requirement types needs a hiring manager."""
    return any(t not in HIRING_MANAGER_OPTIONAL_TYPES for t in types)


HIRING_MANAGER_REQUIRED_MSG = (
    "Add the hiring manager who confirmed this need before creating the opportunity "
    "(only Enterprise Account opportunities may go without one)."
)


#: Where a CLOSED requirement restarts when it is reopened (a placed candidate
#: dropped out, or the client asked for more people): the open seat needs a
#: new candidate, so the work is back at Sourcing — not still at "Offer".
REOPEN_STAGE = "sourcing"


def stage_after_reopen(stage: str | None) -> str:
    """The stage a requirement shows once it is reopened. A stage already at
    or before Sourcing is kept (nothing was further along to undo)."""
    order = list(REQUIREMENT_STAGES)
    current = stage if stage in REQUIREMENT_STAGES else "open"
    return REOPEN_STAGE if order.index(current) > order.index(REOPEN_STAGE) else current


def next_stage(current: str) -> str | None:
    """The step after `current` that a person can set — None at Offer (only
    deciding the positions closes a requirement) and once Closed."""
    if current not in REQUIREMENT_STAGES:
        return None
    i = STAGE_FLOW.index(current)
    nxt = STAGE_FLOW[i + 1]
    return nxt if nxt in REQUIREMENT_STAGES else None


def label_of(vocab: Mapping[str, str], code: str | None) -> str | None:
    return vocab.get(code) if code else None


def rollup_stage(open_stages: Iterable[str], all_stages: Iterable[str]) -> str:
    """One stage for a requirement whose ROLES each have their own (0104).

    A requirement with four roles has no single stage — that is precisely why
    the stage moved down. But the list still shows one chip per requirement,
    and the useful answer there is the LEAST advanced role still being worked:
    if QA is at Offer and the Program Manager is still at Sourcing, the
    engagement has early-stage work left, and "Offer" would say the opposite.

    Only OPEN roles count. A role that is closed has nothing left to progress,
    and letting it hold the requirement at the stage it finished in would peg
    a live engagement to finished work. When every role is closed there is
    nothing open to describe, so the furthest point reached is reported — the
    caller turns that into "Closed" via `effective_stage` anyway.
    """
    order = {s: i for i, s in enumerate(REQUIREMENT_STAGES)}
    live = [s for s in open_stages if s in order]
    if live:
        return min(live, key=lambda s: order[s])
    done = [s for s in all_stages if s in order]
    return max(done, key=lambda s: order[s]) if done else "open"
