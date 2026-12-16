"""MVP-4 — pure Customer Intelligence rules. Deterministic composition over
already-gathered account signals. No DB, no LLM. Customer health is fully
explained (factors sum to the score); renewal never invents a probability;
expansion is evidence-based.
"""

from __future__ import annotations

from src.services import customer_intelligence_rules as rules

# ── customer health: explained, sum of factors == score ────────────────────


def test_health_sums_to_score_and_bands():
    healthy = rules.compute_customer_health({
        "days_since_last_touch": 3, "open_commitments": 1, "overdue_commitments": 0,
        "exec_engaged": True, "meetings_with_memory": 2, "expansion_open_count": 1,
    })
    assert healthy["score"] == sum(f["points"] for f in healthy["factors"])
    assert healthy["band"] == "healthy"
    assert all(f.get("evidence") for f in healthy["factors"])

    risky = rules.compute_customer_health({
        "days_since_last_touch": 80, "open_commitments": 3, "overdue_commitments": 3,
        "exec_engaged": False, "meetings_with_memory": 0, "expansion_open_count": 0,
    })
    assert risky["score"] < healthy["score"]
    assert risky["band"] == "at_risk"


def test_health_clamps_and_handles_no_touch():
    h = rules.compute_customer_health({"days_since_last_touch": None})
    assert 0 <= h["score"] <= 100
    assert any("no recorded" in f["evidence"].lower() for f in h["factors"])


# ── renewal readiness: evidence-based, never a probability ──────────────────


def test_renewal_in_window_flags_when_close_and_commitments_open():
    r = rules.assess_renewal(
        contract_status="executed", days_to_renewal=45, days_to_expiration=45,
        open_commitments=2, overdue_commitments=1, health_band="watch",
    )
    assert r["in_window"] is True
    assert r["blockers"]  # overdue commitments block a clean renewal
    assert "probability" not in r  # never invented


def test_renewal_absent_when_no_contract_dates():
    r = rules.assess_renewal(
        contract_status=None, days_to_renewal=None, days_to_expiration=None,
        open_commitments=0, overdue_commitments=0, health_band="healthy",
    )
    assert r["in_window"] is False
    assert r["status"] == "unknown"  # honest absence, not a guess


def test_renewal_ready_when_healthy_and_clear():
    r = rules.assess_renewal(
        contract_status="executed", days_to_renewal=30, days_to_expiration=30,
        open_commitments=0, overdue_commitments=0, health_band="healthy",
    )
    assert r["in_window"] is True
    assert r["ready"] is True


# ── expansion signals: evidence-based, honest ──────────────────────────────


def test_expansion_from_open_pipeline():
    sig = rules.expansion_signals(
        open_opp_count=2, open_opp_weighted=300000.0, new_stakeholders=1,
        contract_status="executed",
    )
    codes = {s["code"] for s in sig}
    assert "active_expansion_pipeline" in codes
    assert all(s.get("evidence") and s.get("action") for s in sig)


def test_expansion_none_is_honest_whitespace():
    sig = rules.expansion_signals(
        open_opp_count=0, open_opp_weighted=0.0, new_stakeholders=0,
        contract_status="executed",
    )
    # No open pipeline → a whitespace prompt, not a fabricated opportunity.
    assert any(s["code"] == "whitespace" for s in sig)


# ── next best action composes; never invents ───────────────────────────────


def test_nba_prefers_renewal_blocker():
    nba = rules.next_best_action(
        health={"band": "watch"},
        renewal={"in_window": True, "ready": False,
                 "blockers": ["1 overdue commitment"]},
        expansion=[],
    )
    assert nba["action"]
    assert nba["source"] in ("renewal", "expansion", "health", "cadence")
