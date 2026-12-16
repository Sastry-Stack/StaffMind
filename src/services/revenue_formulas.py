"""RD §I — the Formula Library. The ONLY home of revenue formulas.

Pure and deterministic: Decimal in, Decimal out; no DB, no LLM, no service
imports. Services fetch rows (Iron Rule 4 scoping) and convert currencies
(FxRateService) BEFORE calling in — every function here assumes amounts
are already in one reporting currency.

Consumers (the one-brain law, CTO-REVIEW-V1 C-1): ForecastService,
GoalService, reports, and the Revenue Controller consume these functions.
No other module may define weighted pipeline, gap, coverage, attainment,
or target level-selection. Grep tripwire: `probability_pct) / 100` outside
this file should only appear in calls INTO this module or SQL expressions
built by ForecastService.

Deliberately absent (deferred with the four-ledger rebuild, RD §F-H):
forecast-category math (#9/#10 need called_commit — no category schema
yet) and payment-schedule revenue recognition (#14 — needs Ledger 3
schedule lines from the CLM feed).
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")


def weighted_pipeline(items: Iterable[tuple[Decimal | None, int | None]]) -> Decimal:
    """§I #4 — Σ amount x probability/100 over OPEN, promised deals.

    Callers pass (amount, probability_pct) pairs already filtered to the
    population they mean (open + has_promise + in-FY) and already
    currency-converted.
    """
    total = Decimal("0")
    for amount, probability_pct in items:
        if amount is None:
            continue
        total += (amount * Decimal(int(probability_pct or 0))) / Decimal(100)
    return total.quantize(_CENT)


def gap(target: Decimal, bookings: Decimal) -> Decimal:
    """§I #9 (bookings basis) — how much target remains: max(target - firm
    bookings, 0). Never subtract pipeline, BoB, or provisional wins here —
    those variants were the five conflicting gap formulas this replaces."""
    remaining = target - bookings
    return remaining if remaining > 0 else Decimal("0")


def coverage(
    *, pipeline_weighted: Decimal, target: Decimal, bookings: Decimal
) -> Decimal | None:
    """§I #8 — weighted open pipeline / remaining gap.

    None means "not meaningful": no target set, or the target is already
    met (gap == 0). Callers render the absence honestly, never as 0 or ∞.
    """
    if target <= 0:
        return None
    g = gap(target, bookings)
    if g == 0:
        return None
    return (pipeline_weighted / g).quantize(Decimal("0.01"))


def attainment(bookings: Decimal, target: Decimal) -> Decimal | None:
    """§I #11 — firm bookings / target. None when no target is set."""
    if target <= 0:
        return None
    return (bookings / target).quantize(Decimal("0.0001"))


def attainment_actual(actual: Decimal, target: Decimal) -> Decimal | None:
    """§I — realized (Ledger 4) actuals / target. Distinct from `attainment`
    (firm bookings): this is delivered/recognized revenue against plan.
    None when no target is set — the absence is rendered honestly, never 0."""
    if target <= 0:
        return None
    return (actual / target).quantize(Decimal("0.0001"))


def actuals_vs_plan_variance(target: Decimal, actual: Decimal) -> Decimal:
    """§I — signed variance of realized actuals against plan: actual - target.
    Positive = ahead of plan, negative = behind. Amounts must already be in
    one reporting currency (Fx-converted by the caller)."""
    return (actual - target).quantize(_CENT)


#: ── Staffing money (2026-11-27) ───────────────────────────────────────────
#: The Staffing division earns money four ways, one per requirement TYPE, and
#: every Staffing screen (Today, Account, Contact, Leads, Requirements) reads
#: its figures from the functions below — never from its own arithmetic.
#:
#:   T&M / Consulting   bill rate - pay rate, per hour, for as long as placed
#:   Enterprise Account the same, minus the client's VMS/MSP fee on billing
#:   Full-Time          a ONE-TIME hiring fee: salary x fee %
#:   SOW / Package      fixed project value - estimated cost, spread over the
#:                      project's months
#:
#: "Per month" is per hour x STAFFING_HOURS_PER_MONTH (a full-time contractor
#: month). Amounts are in the org's one currency: Staffing records carry no
#: currency of their own, so nothing here converts.

STAFFING_HOURS_PER_MONTH = Decimal("160")
HOURLY_TYPES = frozenset({"tm_consulting", "enterprise_account"})
_RATIO = Decimal("0.0001")


def _d(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v))


def staffing_profit_per_hour(
    bill_rate: Any, pay_rate: Any, vms_fee_pct: Any = None
) -> Decimal | None:
    """What we keep per hour: the bill rate less the VMS fee, minus the pay
    rate. None until BOTH rates are known — a missing rate is not $0."""
    bill, pay = _d(bill_rate), _d(pay_rate)
    if bill is None or pay is None:
        return None
    vms = _d(vms_fee_pct) or Decimal("0")
    return (bill * (Decimal("1") - vms / Decimal("100")) - pay).quantize(_CENT)


#: A full-time contractor WEEK (0113, the client reports GP per week). The
#: same rule as the month: 40 h/week is 160 h/month over 4 weeks, so a weekly
#: and a monthly figure from the same rates can never disagree.
STAFFING_HOURS_PER_WEEK = Decimal("40")


def staffing_profit_per_week(
    staffing_type: str | None, bill_rate: Any, pay_rate: Any, vms_fee_pct: Any = None
) -> Decimal | None:
    """GP per week for ONE seat of an HOURLY type (T&M, Enterprise). None for
    Full-Time and SOW — they don't earn weekly — and None until both rates
    are known."""
    if staffing_type not in HOURLY_TYPES:
        return None
    p = staffing_profit_per_hour(
        bill_rate, pay_rate, vms_fee_pct if staffing_type == "enterprise_account" else None
    )
    return None if p is None else (p * STAFFING_HOURS_PER_WEEK).quantize(_CENT)


def staffing_project_profit(project_value: Any, project_cost: Any) -> Decimal | None:
    """SOW: the whole project's profit (value − estimated cost)."""
    v, c = _d(project_value), _d(project_cost)
    if v is None or c is None:
        return None
    return (v - c).quantize(_CENT)


def staffing_weighted(amount: Any, win_pct: Any) -> Decimal | None:
    """A pipeline amount × its stage's win % (org policy, 0–100). None stays
    None — an unknown amount weighted is still unknown."""
    a, p = _d(amount), _d(win_pct)
    if a is None or p is None:
        return None
    return (a * p / Decimal("100")).quantize(_CENT)


#: A quarter is 13 weeks (52 / 4). The ONE conversion between a weekly target
#: and a quarterly one, so the two views of a target can never disagree.
STAFFING_WEEKS_PER_QUARTER = Decimal("13")


#: How many of each period make a quarter: 13 weeks, 3 months.
_STAFFING_PER_QUARTER: dict[str, Decimal] = {
    "week": STAFFING_WEEKS_PER_QUARTER,
    "month": Decimal("3"),
    "quarter": Decimal("1"),
}


def staffing_target_for_period(target: Any, basis: str, period: str) -> Decimal | None:
    """An org target set per `basis` ("week" | "quarter"), restated for the
    period shown ("week" | "month" | "quarter") through the quarter: 13 weeks
    and 3 months make one (so a weekly target is ×13/3 a month). None stays
    None — no target is not $0."""
    t = _d(target)
    if t is None:
        return None
    if basis not in _STAFFING_PER_QUARTER or period not in _STAFFING_PER_QUARTER:
        raise ValueError(f"unknown target basis/period {basis}/{period}")
    if basis == period:
        return t.quantize(_CENT)
    return (t * _STAFFING_PER_QUARTER[basis] / _STAFFING_PER_QUARTER[period]).quantize(_CENT)


def staffing_target_progress(target: Any, won: Any, projected: Any) -> dict[str, Decimal | int | None]:
    """Won in the period + projected (open pipeline × stage win %) against a
    target. `gap` is what is still missing (0 once covered); `pct` is the
    covered share, whole percent. Without a target (None or 0) there is no
    gap and no percent — never a division by zero, never a fake 100%."""
    w = _d(won) or Decimal(0)
    p = _d(projected) or Decimal(0)
    covered = (w + p).quantize(_CENT)
    t = _d(target)
    if t is None or t <= 0:
        return {"covered": covered, "gap": None, "pct": None, "won_pct": None}
    return {
        "covered": covered,
        "gap": max(t - covered, Decimal(0)).quantize(_CENT),
        "pct": int((covered * 100 / t).to_integral_value(rounding="ROUND_HALF_UP")),
        "won_pct": int((w * 100 / t).to_integral_value(rounding="ROUND_HALF_UP")),
    }


def staffing_margin(profit: Decimal | None, billing: Decimal | None) -> Decimal | None:
    """Profit as a share of what the client pays (0.2632 = 26.32%). None when
    there is nothing billed to compare against."""
    if profit is None or billing is None or billing <= 0:
        return None
    return (profit / billing).quantize(_RATIO)


def staffing_hiring_fee(salary: Any, fee_pct: Any) -> Decimal | None:
    """Full-Time: the one-time fee for one hire."""
    s, f = _d(salary), _d(fee_pct)
    if s is None or f is None:
        return None
    return (s * f / Decimal("100")).quantize(_CENT)


def staffing_requirement_money(
    staffing_type: str | None,
    *,
    bill_rate: Any = None,
    pay_rate: Any = None,
    vms_fee_pct: Any = None,
    salary: Any = None,
    fee_pct: Any = None,
    project_value: Any = None,
    project_cost: Any = None,
    duration_months: int | None = None,
    won: int = 0,
    open_: int = 0,
    total: int = 0,
) -> dict[str, Decimal | bool | None]:
    """Every money figure for ONE requirement, from its rates and its seats.

    * monthly_billing_won / monthly_profit_won — the seats we filled, per month.
    * monthly_profit_open — what the still-open seats would add per month.
    * hiring_fees_won / hiring_fees_open — Full-Time only (one-time).
    * profit_per_hour, margin — the rate itself (hourly types; SOW margin).
    * project_profit — SOW only, for the whole project.
    * has_rates — False when the type's rates are not entered yet; every
      money figure is then None (unknown), never 0.

    An SOW is one price for the whole requirement, so its monthly figure is
    shared across the seats: the won share is won / total, the open share
    open / total. Without a duration an SOW has no monthly figure.
    """
    out: dict[str, Decimal | bool | None] = {
        "has_rates": False,
        "profit_per_hour": None,
        "margin": None,
        "monthly_billing_won": None,
        "monthly_profit_won": None,
        "monthly_profit_open": None,
        "hiring_fee": None,
        "hiring_fees_won": None,
        "hiring_fees_open": None,
        "project_profit": None,
    }
    hours = STAFFING_HOURS_PER_MONTH
    if staffing_type in HOURLY_TYPES:
        p = staffing_profit_per_hour(
            bill_rate, pay_rate, vms_fee_pct if staffing_type == "enterprise_account" else None
        )
        if p is None:
            return out
        bill = _d(bill_rate)
        out.update(
            has_rates=True,
            profit_per_hour=p,
            margin=staffing_margin(p, bill),
            monthly_billing_won=(bill * hours * won).quantize(_CENT),
            monthly_profit_won=(p * hours * won).quantize(_CENT),
            monthly_profit_open=(p * hours * open_).quantize(_CENT),
        )
    elif staffing_type == "full_time":
        fee = staffing_hiring_fee(salary, fee_pct)
        if fee is None:
            return out
        out.update(
            has_rates=True,
            hiring_fee=fee,
            hiring_fees_won=(fee * won).quantize(_CENT),
            hiring_fees_open=(fee * open_).quantize(_CENT),
        )
    elif staffing_type == "sow_package":
        value, cost = _d(project_value), _d(project_cost)
        if value is None or cost is None:
            return out
        profit = (value - cost).quantize(_CENT)
        out.update(has_rates=True, project_profit=profit, margin=staffing_margin(profit, value))
        if duration_months and total > 0:
            months = Decimal(int(duration_months))
            seats = Decimal(total)
            out.update(
                monthly_billing_won=(value / months * won / seats).quantize(_CENT),
                monthly_profit_won=(profit / months * won / seats).quantize(_CENT),
                monthly_profit_open=(profit / months * open_ / seats).quantize(_CENT),
            )
    return out


def _money_txt(v: Decimal) -> str:
    """$1,234 for whole amounts, $1,234.50 otherwise — for the working only."""
    v = v.quantize(_CENT)
    return f"${v:,.0f}" if v == v.to_integral_value() else f"${v:,.2f}"


def _pct_txt(v: Any) -> str:
    """15 → 15%, 12.5 → 12.5% (a percentage as typed, not a ratio)."""
    d = Decimal(str(v)).normalize()
    return f"{d:f}%"


def _ratio_txt(r: Decimal | None) -> str:
    return "—" if r is None else f"{(r * 100).quantize(Decimal('0.1'))}%"


def staffing_requirement_working(
    staffing_type: str | None,
    *,
    bill_rate: Any = None,
    pay_rate: Any = None,
    vms_fee_pct: Any = None,
    salary: Any = None,
    fee_pct: Any = None,
    project_value: Any = None,
    project_cost: Any = None,
    duration_months: int | None = None,
    won: int = 0,
    open_: int = 0,
    total: int = 0,
) -> dict[str, Any] | None:
    """The step-by-step working behind a requirement's profit / hiring-fee
    card, so a reader can check the number by hand.

    Every RESULT is taken from `staffing_requirement_money` — the same figures
    the card shows — so the working can never disagree with the card. The
    intermediate lines only restate the inputs in words. None when the type's
    rates are not entered (there is nothing to explain).

    Returns {"title", "steps": [{"label", "how", "result"}], "note"}.
    """
    m = staffing_requirement_money(
        staffing_type, bill_rate=bill_rate, pay_rate=pay_rate, vms_fee_pct=vms_fee_pct,
        salary=salary, fee_pct=fee_pct, project_value=project_value, project_cost=project_cost,
        duration_months=duration_months, won=won, open_=open_, total=total,
    )
    if not m["has_rates"]:
        return None
    steps: list[dict[str, str]] = []

    def step(label: str, how: str, result: str) -> None:
        steps.append({"label": label, "how": how, "result": result})

    if staffing_type in HOURLY_TYPES:
        bill, pay = _d(bill_rate), _d(pay_rate)
        assert bill is not None and pay is not None and m["profit_per_hour"] is not None
        p = m["profit_per_hour"]
        vms = _d(vms_fee_pct) if staffing_type == "enterprise_account" else None
        if vms:
            net = (bill * (Decimal("1") - vms / Decimal("100"))).quantize(_CENT)
            step("Bill rate after VMS fee",
                 f"{_money_txt(bill)} − {_pct_txt(vms)} VMS fee ({_money_txt(bill - net)})",
                 f"{_money_txt(net)} / hr")
            step("Profit per hour", f"{_money_txt(net)} − {_money_txt(pay)} pay rate", f"{_money_txt(p)} / hr")
        else:
            step("Profit per hour", f"{_money_txt(bill)} bill rate − {_money_txt(pay)} pay rate",
                 f"{_money_txt(p)} / hr")
        step("Margin", f"{_money_txt(p)} ÷ {_money_txt(bill)} bill rate", _ratio_txt(m["margin"]))
        hours = STAFFING_HOURS_PER_MONTH
        one = (p * hours).quantize(_CENT)
        step("One position, per month", f"{_money_txt(p)} × {hours:f} hours", _money_txt(one))
        step("Won, per month", f"{_money_txt(one)} × {won} won", f"{_money_txt(m['monthly_profit_won'])} / mo")  # type: ignore[arg-type]
        step("Open, per month", f"{_money_txt(one)} × {open_} open", f"{_money_txt(m['monthly_profit_open'])} / mo")  # type: ignore[arg-type]
        return {"title": "How profit is calculated", "steps": steps,
                "note": f"A month is {hours:f} working hours (one full-time consultant). Lost positions are not counted."}

    if staffing_type == "full_time":
        s, f = _d(salary), _d(fee_pct)
        assert s is not None and f is not None and m["hiring_fee"] is not None
        fee = m["hiring_fee"]
        step("Hiring fee, one hire", f"{_money_txt(s)} salary × {_pct_txt(f)} fee", _money_txt(fee))
        step("Earned", f"{_money_txt(fee)} × {won} won", _money_txt(m["hiring_fees_won"]))  # type: ignore[arg-type]
        step("Still open", f"{_money_txt(fee)} × {open_} open", _money_txt(m["hiring_fees_open"]))  # type: ignore[arg-type]
        return {"title": "How the hiring fee is calculated", "steps": steps,
                "note": "Paid once per hire, not monthly. Lost positions are not counted."}

    # sow_package
    value, cost = _d(project_value), _d(project_cost)
    assert value is not None and cost is not None and m["project_profit"] is not None
    profit = m["project_profit"]
    step("Project profit", f"{_money_txt(value)} project value − {_money_txt(cost)} estimated cost",
         _money_txt(profit))
    step("Margin", f"{_money_txt(profit)} ÷ {_money_txt(value)} project value", _ratio_txt(m["margin"]))
    if m["monthly_profit_won"] is None:
        return {"title": "How profit is calculated", "steps": steps,
                "note": "Add a duration (months) to see the profit per month."}
    months = int(duration_months or 0)
    per_month = (profit / Decimal(months)).quantize(_CENT)
    step("Profit per month", f"{_money_txt(profit)} ÷ {months} months", _money_txt(per_month))
    seats = f"{total} position{'' if total == 1 else 's'}"
    step("Won, per month", f"{_money_txt(per_month)} × {won} won ÷ {seats}",
         f"{_money_txt(m['monthly_profit_won'])} / mo")  # type: ignore[arg-type]
    step("Open, per month", f"{_money_txt(per_month)} × {open_} open ÷ {seats}",
         f"{_money_txt(m['monthly_profit_open'])} / mo")  # type: ignore[arg-type]
    return {"title": "How profit is calculated", "steps": steps,
            "note": "One fixed price for the whole project, shared equally across its positions."}


def staffing_lead_estimate(
    staffing_type: str | None,
    *,
    est_positions: int | None,
    bill_rate: Any = None,
    pay_rate: Any = None,
    salary: Any = None,
    fee_pct: Any = None,
    project_value: Any = None,
    project_cost: Any = None,
) -> dict[str, Decimal | None]:
    """A lead's rough worth, from its optional estimates.

    * est_monthly_profit — hourly types: profit/hr x 160 h x est. positions.
    * est_hiring_fees — Full-Time: fee x est. positions (one-time).
    * est_project_profit — SOW: value - cost (a lead has no duration yet, so
      no monthly figure).
    Missing rates or positions ⇒ None: an estimate nobody made is not $0.
    """
    out: dict[str, Decimal | None] = {
        "est_profit_per_hour": None,
        "est_margin": None,
        "est_monthly_profit": None,
        "est_hiring_fee": None,
        "est_hiring_fees": None,
        "est_project_profit": None,
    }
    n = int(est_positions) if est_positions else None
    if staffing_type in HOURLY_TYPES:
        p = staffing_profit_per_hour(bill_rate, pay_rate)
        if p is None:
            return out
        out["est_profit_per_hour"] = p
        out["est_margin"] = staffing_margin(p, _d(bill_rate))
        if n:
            out["est_monthly_profit"] = (p * STAFFING_HOURS_PER_MONTH * n).quantize(_CENT)
    elif staffing_type == "full_time":
        fee = staffing_hiring_fee(salary, fee_pct)
        out["est_hiring_fee"] = fee
        if fee is not None and n:
            out["est_hiring_fees"] = (fee * n).quantize(_CENT)
    elif staffing_type == "sow_package":
        value, cost = _d(project_value), _d(project_cost)
        if value is not None and cost is not None:
            profit = (value - cost).quantize(_CENT)
            out["est_project_profit"] = profit
            out["est_margin"] = staffing_margin(profit, value)
    return out


def select_target_level(rows: list[Any]) -> tuple[list[Any], str]:
    """§F.2 — levels reconcile, NEVER sum across levels.

    Given deduplicated GtmTarget-shaped rows (attrs: target_amount,
    salesperson_user_id, region_id), return (rows_of_one_level, level):
    the most aggregate level present wins — company (both ids NULL), then
    region (region set, salesperson NULL), then salesperson. Rows WITHIN
    the chosen level add (different offerings/regions/reps at one level
    are siblings); rows across levels never do.
    """
    company = [
        r for r in rows if r.salesperson_user_id is None and r.region_id is None
    ]
    if company:
        return company, "company"
    region = [r for r in rows if r.salesperson_user_id is None and r.region_id is not None]
    if region:
        return region, "region"
    rep = [r for r in rows if r.salesperson_user_id is not None]
    if rep:
        return rep, "salesperson"
    return [], "none"
