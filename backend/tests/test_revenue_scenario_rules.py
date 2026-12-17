
from __future__ import annotations

from decimal import Decimal

import pytest

from src.services import revenue_scenario_rules as sc

BASE = {"target": Decimal("1000000"), "won_to_date": Decimal("400000"),
        "weighted_pipeline": Decimal("900000")}


def test_baseline_uses_formula_library():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_slips", "deal_weighted": "0"})
    assert r["baseline"]["gap"] == "600000"
    assert r["baseline"]["coverage"] == "1.50"
    assert r["baseline"]["attainment"] == "0.4000"


def test_deal_slips_drops_coverage_not_gap():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_slips", "deal_weighted": "300000"})
    assert r["projected"]["gap"] == "600000"
    assert r["projected"]["coverage"] == "1.00"
    assert r["delta"]["coverage"] == "-0.50"
    assert r["explanation"]


def test_deal_wins_shrinks_gap():
    r = sc.run_scenario(
        **BASE,
        scenario={"type": "deal_wins", "deal_tcv": "200000", "deal_weighted": "150000"},
    )
    assert r["projected"]["gap"] == "400000"
    assert r["projected"]["attainment"] == "0.6000"


def test_deal_lost_drops_pipeline_only():
    r = sc.run_scenario(**BASE, scenario={"type": "deal_lost", "deal_weighted": "400000"})
    assert r["projected"]["gap"] == "600000"
    assert r["projected"]["coverage"] == "0.83"


def test_conversion_delta_scales_pipeline():
    r = sc.run_scenario(**BASE, scenario={"type": "conversion_delta", "pct": "0.05"})
    assert r["projected"]["coverage"] == "1.58"


def test_unknown_scenario_is_honest_not_invented():
    from src.core.exceptions import Validation

    with pytest.raises(Validation):
        sc.run_scenario(**BASE, scenario={"type": "approval_speed", "days": 1})
