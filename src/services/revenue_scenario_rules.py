"""Revenue Scenarios — pure what-if analysis (MVP-3).

No DB, no LLM, no service imports EXCEPT the Formula Library
(`revenue_formulas`) — which is the point: scenarios recompute gap /
coverage / attainment through the ONE place revenue formulas live, so a
"what if this deal slips?" answer is the same math the real numbers use,
never an invented calculation.

Supported deterministic scenarios (each maps cleanly onto the revenue
model): a deal slipping out of the period, a deal winning early, a deal
lost, and a conversion-rate change. Operational hypotheticals that don't
deterministically map to revenue (e.g. "approvals faster") are refused —
honesty over fabrication.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.core.exceptions import Validation
from src.services import revenue_formulas as rf

_SUPPORTED = ("deal_slips", "deal_wins", "deal_lost", "conversion_delta")


def _snapshot(target: Decimal, won: Decimal, pipeline: Decimal) -> dict[str, str]:
    cov = rf.coverage(pipeline_weighted=pipeline, target=target, bookings=won)
    att = rf.attainment(won, target)
    return {
        "gap": str(rf.gap(target, won)),
        "coverage": (str(cov) if cov is not None else None),
        "attainment": (str(att) if att is not None else None),
    }


def _delta(base: dict[str, str], proj: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k in ("gap", "coverage", "attainment"):
        b, p = base.get(k), proj.get(k)
        if b is None or p is None:
            out[k] = None
            continue
        d = Decimal(p) - Decimal(b)
        # Preserve the field's own precision.
        q = Decimal(b).as_tuple().exponent
        out[k] = str(d.quantize(Decimal(1).scaleb(q)))
    return out


def run_scenario(
    *,
    target: Decimal | str | float,
    won_to_date: Decimal | str | float,
    weighted_pipeline: Decimal | str | float,
    scenario: dict[str, Any],
) -> dict[str, Any]:
    """Recompute the revenue picture under a hypothetical. Returns baseline,
    projected, delta (all via the Formula Library) + a plain explanation."""
    target = Decimal(str(target))
    won = Decimal(str(won_to_date))
    pipeline = Decimal(str(weighted_pipeline))

    stype = scenario.get("type")
    if stype not in _SUPPORTED:
        raise Validation(
            f"Unsupported scenario {stype!r}. Supported: {', '.join(_SUPPORTED)}. "
            "Operational what-ifs (e.g. approval speed) do not deterministically "
            "map to revenue and are not fabricated.",
        )

    baseline = _snapshot(target, won, pipeline)
    p_won, p_pipe = won, pipeline

    if stype == "deal_slips":
        dw = Decimal(str(scenario.get("deal_weighted", "0")))
        p_pipe = pipeline - dw
        explanation = (
            f"If a deal worth {dw:,.0f} weighted slips out of the period, "
            "bookings are unchanged but coverage of the remaining gap falls."
        )
    elif stype == "deal_wins":
        tcv = Decimal(str(scenario.get("deal_tcv", "0")))
        dw = Decimal(str(scenario.get("deal_weighted", "0")))
        p_won = won + tcv
        p_pipe = pipeline - dw
        explanation = (
            f"If a {tcv:,.0f} deal wins now, bookings rise and the gap shrinks; "
            "its weighted value leaves open pipeline."
        )
    elif stype == "deal_lost":
        dw = Decimal(str(scenario.get("deal_weighted", "0")))
        p_pipe = pipeline - dw
        explanation = (
            f"If a deal worth {dw:,.0f} weighted is lost, the gap is unchanged "
            "but coverage drops as pipeline shrinks."
        )
    else:  # conversion_delta
        pct = Decimal(str(scenario.get("pct", "0")))
        p_pipe = (pipeline * (Decimal("1") + pct)).quantize(Decimal("0.01"))
        explanation = (
            f"A {pct * 100:.0f}% change in conversion scales weighted pipeline, "
            "moving coverage of the remaining gap."
        )

    if p_pipe < 0:
        p_pipe = Decimal("0")
    projected = _snapshot(target, p_won, p_pipe)
    return {
        "scenario": scenario,
        "baseline": baseline,
        "projected": projected,
        "delta": _delta(baseline, projected),
        "explanation": explanation,
        "basis": "Formula Library (gap/coverage/attainment) — no invented math.",
    }
