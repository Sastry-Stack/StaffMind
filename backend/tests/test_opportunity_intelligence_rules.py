
from __future__ import annotations

from src.services import opportunity_intelligence_rules as rules


def test_health_score_is_the_sum_of_its_factors():
    signals = {
        "distinct_contacts_30d": 3,
        "days_since_last_customer_touch": 2,
        "meetings_with_memory": 2,
        "momentum_ratio": 1.4,
    }
    h = rules.compute_health(signals, risk_score=0)
    assert h["score"] == sum(f["points"] for f in h["factors"])
    assert 0 <= h["score"] <= 100
    assert h["band"] in ("healthy", "watch", "at_risk")
    assert all(f.get("evidence") for f in h["factors"])


def test_health_penalizes_coach_risk_and_bands_at_risk():
    healthy = rules.compute_health(
        {"distinct_contacts_30d": 3, "days_since_last_customer_touch": 1,
         "meetings_with_memory": 2, "momentum_ratio": 1.3},
        risk_score=0,
    )
    risky = rules.compute_health(
        {"distinct_contacts_30d": 1, "days_since_last_customer_touch": 40,
         "meetings_with_memory": 0, "momentum_ratio": 0.2},
        risk_score=7,
    )
    assert risky["score"] < healthy["score"]
    assert risky["band"] == "at_risk"
    assert healthy["band"] == "healthy"


def test_health_clamps_0_100():
    h = rules.compute_health({}, risk_score=100)
    assert h["score"] == 0
    assert h["band"] == "at_risk"


def test_readiness_proposal_and_negotiation_rungs():
    r = rules.assess_readiness(
        stage="developing", quote_status=None,
        signals={"distinct_contacts_30d": 1, "days_since_last_customer_touch": 3},
        risk_score=1, contract_status=None,
    )
    assert r["proposal"]["ready"] is False
    assert r["proposal"]["blockers"]
    assert r["negotiation"]["ready"] is False


def test_readiness_proposal_ready_when_a_quote_already_exists():
    r = rules.assess_readiness(
        stage="developing", quote_status="draft",
        signals={"distinct_contacts_30d": 1, "days_since_last_customer_touch": 3},
        risk_score=1, contract_status=None,
    )
    assert r["proposal"]["ready"] is True
    assert not r["proposal"]["blockers"]
    assert "draft" in r["proposal"]["reasons"][0]


def test_readiness_contract_and_won_rungs():
    r = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status="requested",
    )
    assert r["contract_request"]["ready"] is True
    assert r["closed_won"]["ready"] is False
    r2 = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status="executed",
    )
    assert r2["closed_won"]["ready"] is True


def test_readiness_closed_won_manual_evidence_fallback():
    r = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status=None, has_signed_contract_doc=True,
    )
    assert r["closed_won"]["ready"] is True
    assert "document on file" in r["closed_won"]["reasons"][0]
    r2 = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status="executed", has_signed_contract_doc=True,
    )
    assert r2["closed_won"]["ready"] is True
    assert "CLM" in r2["closed_won"]["reasons"][0]


def test_committee_flags_single_thread_and_missing_decision_maker():
    members = [
        {"contact_id": "c1", "name": "A", "is_primary": True,
         "is_decision_maker": False, "is_influencer": True, "last_touch_days": 3},
        {"contact_id": "c2", "name": "B", "is_primary": False,
         "is_decision_maker": False, "is_influencer": False, "last_touch_days": 60},
    ]
    a = rules.analyze_committee(members)
    assert a["single_threaded"] is False
    assert "decision_maker" in a["personas_missing"]
    assert any(m["contact_id"] == "c2" for m in a["silent_stakeholders"])
    assert "champion" in a["not_tracked"]


def test_committee_empty_is_single_threaded_risk():
    a = rules.analyze_committee([])
    assert a["single_threaded"] is True
    assert a["risks"]


def test_relationship_signals_flag_exec_gap_and_silence():
    committee = rules.analyze_committee([
        {"contact_id": "c1", "name": "A", "is_primary": True,
         "is_decision_maker": False, "is_influencer": True, "last_touch_days": 40},
    ])
    sigs = rules.relationship_signals(committee, {"distinct_contacts_30d": 1})
    codes = {s["code"] for s in sigs}
    assert "single_threaded" in codes
    assert "executive_gap" in codes
    assert all(s.get("evidence") and s.get("action") for s in sigs)


def test_nba_uses_top_coach_risk():
    risks = [
        {"code": "gone_quiet", "severity": "high",
         "coaching": {"action": "Re-engage the champion", "priority": 1}},
        {"code": "stale_stage", "severity": "medium",
         "coaching": {"action": "Set a next step", "priority": 2}},
    ]
    readiness = {"proposal": {"ready": True, "blockers": []}}
    nba = rules.next_best_action(risks, readiness)
    assert nba["action"] == "Re-engage the champion"
    assert nba["source"] == "deal_coach"


def test_nba_falls_back_to_readiness_when_no_risks():
    readiness = {
        "proposal": {"ready": False, "blockers": ["Only one stakeholder engaged"]},
    }
    nba = rules.next_best_action([], readiness)
    assert nba["action"]
    assert nba["source"] in ("readiness", "cadence")


class TestCommitteeSilenceThreshold:

    def test_matches_the_deal_coach_window(self) -> None:
        from src.services import coach_rules
        from src.services import opportunity_intelligence_rules as oir

        assert oir.SILENCE_DAYS == coach_rules.SILENCE_DAYS

    def test_twenty_days_is_not_engaged(self) -> None:
        from src.services.opportunity_intelligence_rules import analyze_committee

        out = analyze_committee([
            {"contact_id": "c1", "name": "Quiet Stakeholder", "last_touch_days": 20},
        ])
        assert out["members"][0]["engagement"] == "cold"
        assert out["engaged_count"] == 0

    def test_recent_touch_is_still_engaged(self) -> None:
        from src.services.opportunity_intelligence_rules import analyze_committee

        out = analyze_committee([
            {"contact_id": "c1", "name": "Active Stakeholder", "last_touch_days": 5},
        ])
        assert out["members"][0]["engagement"] == "engaged"
        assert out["engaged_count"] == 1

    def test_never_touched_is_not_engaged_and_carries_no_day_count(self) -> None:
        from src.services.opportunity_intelligence_rules import analyze_committee

        out = analyze_committee([
            {"contact_id": "c1", "name": "Untouched", "last_touch_days": None},
        ])
        assert out["members"][0]["engagement"] == "cold"
        assert out["members"][0]["last_touch_days"] is None
