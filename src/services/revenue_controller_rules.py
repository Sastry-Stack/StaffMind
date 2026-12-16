"""Revenue Controller — pure reasoning rules (MISSION-006).

No DB, no LLM, no service imports. Inputs are numbers the Revenue Domain
already computed (cumulative_forecast, run-rate, scoped pipeline rows) —
these rules CONSUME them and never re-derive a revenue formula. Every
insight carries evidence with the actual figures and the complete coaching
payload (impact, action, expected outcome, priority). Thresholds are v1
defaults in one place (future Policy Desk).
"""

from __future__ import annotations

from datetime import date
from typing import Any

# ── Thresholds (v1 defaults) ───────────────────────────────────────────────

PACE_TOLERANCE = 0.10  # behind plan when won-share < elapsed-share - 10pts
COVERAGE_MIN = 1.5  # weighted pipeline should cover remaining gap 1.5x
TOP_DEAL_SHARE_MAX = 0.40
LATE_PERIOD_SHARE_MAX = 0.50
STALE_CLOSE_SHARE_MAX = 0.25
MOMENTUM_DROP = 0.5


def fiscal_elapsed_fraction(
    today: date, *, fiscal_year: int, start_month: int = 1
) -> float:
    """Elapsed fraction of the fiscal year, clamped to [0, 1]."""
    start = date(fiscal_year, start_month, 1)
    end = date(fiscal_year + 1, start_month, 1)
    total = (end - start).days
    elapsed = (today - start).days
    return max(0.0, min(1.0, elapsed / total))


def _insight(
    code: str,
    severity: str,
    evidence: list[str],
    *,
    impact: str,
    action: str,
    expected_outcome: str,
    priority: int,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "evidence": evidence,
        "coaching": {
            "impact": impact,
            "action": action,
            "expected_outcome": expected_outcome,
            "priority": priority,
        },
    }


def derive_insights(m: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic portfolio insights over consumed revenue metrics."""
    out: list[dict[str, Any]] = []
    target = float(m.get("target") or 0)
    won = float(m.get("won_to_date") or 0)
    weighted = float(m.get("weighted_pipeline") or 0)
    elapsed = float(m.get("elapsed_fraction") or 0)
    deals: list[dict[str, Any]] = m.get("open_deals") or []
    # gap/coverage are the Formula Library's numbers carried in the consumed
    # metrics — never re-derived here (C-1). Metric dicts without them fall
    # back to the library-identical definition.
    gap = float(m["gap"]) if m.get("gap") is not None else max(target - won, 0.0)

    # Pace vs plan (pro-rata).
    if target > 0:
        won_share = won / target
        if won_share + PACE_TOLERANCE < elapsed:
            out.append(
                _insight(
                    "behind_plan_pace",
                    "high",
                    [
                        f"{won_share * 100:.0f}% of target booked with "
                        f"{elapsed * 100:.0f}% of the year elapsed"
                    ],
                    impact="The year is quietly slipping — recovering later "
                    "requires disproportionately more pipeline.",
                    action="Review the coverage plan now: which deals close the "
                    "gap, and what net-new creation is needed this month?",
                    expected_outcome="A named path to plan, or an honest re-plan "
                    "conversation with leadership.",
                    priority=1,
                )
            )

    # Coverage of the remaining gap (the domain's ratio when carried).
    if gap > 0 and weighted < COVERAGE_MIN * gap:
        ratio = (
            float(m["coverage"])
            if m.get("coverage") is not None
            else (weighted / gap if gap else 0)
        )
        out.append(
            _insight(
                "coverage_gap",
                "high" if ratio < 1.0 else "medium",
                [
                    f"weighted pipeline ${weighted:,.0f} covers the remaining "
                    f"${gap:,.0f} gap only {ratio:.1f}x (needs {COVERAGE_MIN}x)"
                ],
                impact="Even perfect execution on current pipeline cannot "
                "safely reach the target.",
                action="Prioritize pipeline creation over pipeline massage: "
                "source the shortfall explicitly.",
                expected_outcome=f"Coverage back above {COVERAGE_MIN}x within "
                "the quarter.",
                priority=1 if ratio < 1.0 else 2,
            )
        )

    # Concentration: one deal carrying too much of the open book. The
    # numerator and denominator MUST come from the same population — the
    # open-deals list itself. (The FY-filtered `weighted` metric excludes
    # deals without an expected close date; dividing the top open deal by
    # it mixed two populations and could exceed 100% or miss entirely.)
    # Prefer the FULL-population aggregate from the domain (C-4 — the
    # sample list is capped for evidence display; the denominator is not).
    open_book = float(m.get("open_book_weighted") or 0) or sum(
        float(d.get("weighted") or 0) for d in deals
    )
    if open_book > 0 and deals:
        top = max(deals, key=lambda d: float(d.get("weighted") or 0))
        share = float(top.get("weighted") or 0) / open_book
        if share > TOP_DEAL_SHARE_MAX:
            out.append(
                _insight(
                    "concentration_risk",
                    "high" if share > 0.6 else "medium",
                    [
                        f"'{top.get('name')}' is {share * 100:.0f}% of open "
                        f"weighted pipeline (max healthy {TOP_DEAL_SHARE_MAX:.0%})"
                    ],
                    impact="One slip or loss moves the whole quarter — the "
                    "plan is hostage to a single outcome.",
                    action="Build the contingency now: what replaces this deal "
                    "if it slips? Protect it with executive attention.",
                    expected_outcome="A de-risked book where no single deal "
                    "decides the period.",
                    priority=1 if share > 0.6 else 2,
                )
            )

    # Late-period dependency — share of the OPEN BOOK (same population as
    # the numerator; dividing by FY-weighted pipeline mixed populations).
    if open_book > 0 and deals:
        late = float(m.get("late_period_weighted") or 0) or sum(
            float(d.get("weighted") or 0) for d in deals if d.get("closes_late_period")
        )
        late_share = late / open_book
        if late_share > LATE_PERIOD_SHARE_MAX:
            out.append(
                _insight(
                    "late_period_dependency",
                    "medium",
                    [
                        f"{late_share * 100:.0f}% of weighted pipeline expects "
                        "to close in the final month of the period"
                    ],
                    impact="Back-loaded quarters magnify slip risk — one "
                    "holiday or one procurement delay cascades.",
                    action="Pull forward what can honestly move; pressure-test "
                    "the late dates against buyer-verified events.",
                    expected_outcome="A flatter closing profile.",
                    priority=2,
                )
            )

    # Close-date hygiene across the book (same-population share).
    if open_book > 0 and deals:
        stale = float(m.get("stale_close_weighted") or 0) or sum(
            float(d.get("weighted") or 0) for d in deals if d.get("close_past")
        )
        stale_share = stale / open_book
        if stale_share > STALE_CLOSE_SHARE_MAX:
            out.append(
                _insight(
                    "close_date_hygiene",
                    "medium",
                    [
                        f"{stale_share * 100:.0f}% of weighted pipeline carries "
                        "an expected close date already in the past"
                    ],
                    impact="The forecast is built on dates that already "
                    "failed — optimism unsupported by evidence.",
                    action="Run a date-hygiene sweep: re-date from evidence or "
                    "regress the stale deals.",
                    expected_outcome="Every open date defensible in the "
                    "forecast call.",
                    priority=2,
                )
            )

    # (commit_shortfall was removed: without forecast categories there ARE
    # no commits — the old metric was has_promise-weighted pipeline
    # mislabeled as "committed" (CTO-REVIEW-V1 M-12/C-3d). It returns with
    # the category schema, RD §G.1. Honest absence beats a fake number.)

    # Bookings momentum (recent vs prior TRUE rolling 30-day windows).
    recent = float(m.get("bookings_recent_30d") or 0)
    prior = float(m.get("bookings_prior_30d") or 0)
    if prior > 0 and recent < MOMENTUM_DROP * prior:
        out.append(
            _insight(
                "bookings_momentum_drop",
                "medium",
                [
                    f"bookings fell to ${recent:,.0f} in the last 30 days from "
                    f"${prior:,.0f} in the prior 30"
                ],
                impact="A booking slowdown today is a revenue gap next "
                "quarter.",
                action="Diagnose: stage conversion, coverage, or seasonality? "
                "Check the Deal Coach's worry list for the blockers.",
                expected_outcome="Momentum explained — or restored.",
                priority=2,
            )
        )

    return out


def explain_movement(prev: dict[str, Any], curr: dict[str, Any]) -> dict[str, Any]:
    """Deterministic movement attribution between two revenue snapshots:
    what was won, what entered/left the open book, what resized. Numbers
    only — the narrative layer cites these, never invents its own."""
    prev_deals = {d["id"]: d for d in (prev.get("open_deals") or [])}
    curr_deals = {d["id"]: d for d in (curr.get("open_deals") or [])}
    entered = [d for i, d in curr_deals.items() if i not in prev_deals]
    left = [d for i, d in prev_deals.items() if i not in curr_deals]
    resized = []
    for i in prev_deals.keys() & curr_deals.keys():
        delta = float(curr_deals[i].get("weighted") or 0) - float(
            prev_deals[i].get("weighted") or 0
        )
        if abs(delta) > 0.005:
            resized.append({"id": i, "name": curr_deals[i].get("name"), "delta": delta})
    return {
        "won_delta": float(curr.get("won_to_date") or 0) - float(prev.get("won_to_date") or 0),
        "pipeline_delta": float(curr.get("weighted_pipeline") or 0)
        - float(prev.get("weighted_pipeline") or 0),
        "entered_pipeline": entered,
        "left_pipeline": left,
        "resized": sorted(resized, key=lambda r: abs(r["delta"]), reverse=True),
    }
