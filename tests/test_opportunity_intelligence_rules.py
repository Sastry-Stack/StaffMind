"""MVP-2 — pure Opportunity Intelligence rules. Deterministic composition
over already-computed Deal Coach signals + deal state. No DB, no LLM.
Every health score is fully explained by its factors (sum == score).
"""

from __future__ import annotations

from src.services import opportunity_intelligence_rules as rules

# ── health: fully explained, consumes coach signals + risk_score ───────────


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
    # Every factor carries evidence — never an unexplained number.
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


# ── readiness: rungs are explainable, deterministic ────────────────────────


def test_readiness_proposal_and_negotiation_rungs():
    # Single-threaded, no proposal yet → proposal blocked on threading;
    # negotiation blocked on no sent proposal.
    r = rules.assess_readiness(
        stage="developing", quote_status=None,
        signals={"distinct_contacts_30d": 1, "days_since_last_customer_touch": 3},
        risk_score=1, contract_status=None,
    )
    assert r["proposal"]["ready"] is False
    assert r["proposal"]["blockers"]
    assert r["negotiation"]["ready"] is False


def test_readiness_proposal_ready_when_a_quote_already_exists():
    # Same single-threaded signals as above would normally block "Ready to
    # propose" — but a draft quote already existing outranks the heuristic;
    # reality (a proposal is being drafted) beats the prediction of it.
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
    assert r["contract_request"]["ready"] is True  # proposal accepted
    assert r["closed_won"]["ready"] is False        # contract not executed yet
    r2 = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status="executed",
    )
    assert r2["closed_won"]["ready"] is True


def test_readiness_closed_won_manual_evidence_fallback():
    # No CLM sync at all, but a signed-contract document is on file —
    # advisory readiness accepts that as evidence too (the real close-won
    # gate is untouched; this is just the checklist card).
    r = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status=None, has_signed_contract_doc=True,
    )
    assert r["closed_won"]["ready"] is True
    assert "document on file" in r["closed_won"]["reasons"][0]
    # CLM executed still wins the reason text when both are true.
    r2 = rules.assess_readiness(
        stage="closing", quote_status="accepted",
        signals={"distinct_contacts_30d": 3, "days_since_last_customer_touch": 2},
        risk_score=0, contract_status="executed", has_signed_contract_doc=True,
    )
    assert r2["closed_won"]["ready"] is True
    assert "CLM" in r2["closed_won"]["reasons"][0]


# ── buying committee: honest about what isn't tracked ──────────────────────


def test_committee_flags_single_thread_and_missing_decision_maker():
    members = [
        {"contact_id": "c1", "name": "A", "is_primary": True,
         "is_decision_maker": False, "is_influencer": True, "last_touch_days": 3},
        {"contact_id": "c2", "name": "B", "is_primary": False,
         "is_decision_maker": False, "is_influencer": False, "last_touch_days": 60},
    ]
    a = rules.analyze_committee(members)
    assert a["single_threaded"] is False  # 2 members
    assert "decision_maker" in a["personas_missing"]
    # B hasn't been touched in 60 days → silent.
    assert any(m["contact_id"] == "c2" for m in a["silent_stakeholders"])
    # Champion/blocker are honestly not tracked.
    assert "champion" in a["not_tracked"]


def test_committee_empty_is_single_threaded_risk():
    a = rules.analyze_committee([])
    assert a["single_threaded"] is True
    assert a["risks"]


# ── relationship signals ───────────────────────────────────────────────────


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


# ── next best action: composes the coach's top risk, never invents ─────────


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
    """The committee's silence window must agree with the Deal Coach's.

    Both describe an ACTIVE pursuit, and deal-level touch is the MAX across
    contacts — so while this was 30 and coach_rules was 14, a deal the Coach
    flagged "gone quiet" at 20 days still showed every contact as engaged. Two
    panels on one screen contradicting each other.

    Post-won account health (customer_intelligence_rules) is deliberately NOT
    unified with these: a steady-state relationship is not a live deal.
    """

    def test_matches_the_deal_coach_window(self) -> None:
        from src.services import coach_rules
        from src.services import opportunity_intelligence_rules as oir

        assert oir.SILENCE_DAYS == coach_rules.SILENCE_DAYS

    def test_twenty_days_is_not_engaged(self) -> None:
        """The exact case that used to disagree with the Coach."""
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
        """None means never contacted on this deal — the UI renders that as its
        own state rather than as "cold", so the rules must keep it None."""
        from src.services.opportunity_intelligence_rules import analyze_committee

        out = analyze_committee([
            {"contact_id": "c1", "name": "Untouched", "last_touch_days": None},
        ])
        assert out["members"][0]["engagement"] == "cold"
        assert out["members"][0]["last_touch_days"] is None
