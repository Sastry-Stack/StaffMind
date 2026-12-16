"""MVP-3 — pure Revenue Scenario rules. What-if analysis that recomputes
gap / coverage / attainment through the Formula Library — never invents a
calculation. No DB, no LLM.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.services import revenue_scenario_rules as sc

BASE = {"target": Decimal("1000000"), "won_to_date": Decimal("400000"),
        "weighted_pipeline": Decimal("900000")}


def test_baseline_uses_formula_library():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_slips", "deal_weighted": "0"})
    # gap = target - won = 600k; coverage = 900k / 600k = 1.5
    assert r["baseline"]["gap"] == "600000"
    assert r["baseline"]["coverage"] == "1.50"
    assert r["baseline"]["attainment"] == "0.4000"


def test_deal_slips_drops_coverage_not_gap():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_slips", "deal_weighted": "300000"})
    # pipeline 900k → 600k; gap unchanged 600k; coverage 600k/600k = 1.0
    assert r["projected"]["gap"] == "600000"
    assert r["projected"]["coverage"] == "1.00"
    assert r["delta"]["coverage"] == "-0.50"
    assert r["explanation"]


def test_deal_wins_shrinks_gap():
    r = sc.run_scenario(
        **BASE,
        scenario={"type": "deal_wins", "deal_tcv": "200000", "deal_weighted": "150000"},
    )
    # won 400k→600k, gap 600k→400k; pipeline 900k→750k; coverage 750k/400k=1.88
    assert r["projected"]["gap"] == "400000"
    assert r["projected"]["attainment"] == "0.6000"


def test_deal_lost_drops_pipeline_only():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_lost", "deal_weighted": "400000"})
    assert r["projected"]["gap"] == "600000"          # bookings unchanged
    assert r["projected"]["coverage"] == "0.83"        # 500k / 600k


def test_conversion_delta_scales_pipeline():
    r = sc.run_scenario(**BASE, scenario={"type": "conversion_delta", "pct": "0.05"})
    # pipeline 900k * 1.05 = 945k; coverage 945k/600k = 1.58 (rounded)
    assert r["projected"]["coverage"] == "1.58"


def test_unknown_scenario_is_honest_not_invented():
    from src.core.exceptions import Validation

    with pytest.raises(Validation):
        sc.run_scenario(**BASE, scenario={"type": "approval_speed", "days": 1})
