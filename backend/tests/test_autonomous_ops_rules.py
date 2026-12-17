
from __future__ import annotations

from src.services import autonomous_ops_rules as rules


def _healthy_metrics():
    return {"fiscal_year": 2026, "target": 1_000_000.0, "won_to_date": 700_000.0,
            "gap": 300_000.0, "coverage": 4.0, "weighted_pipeline": 1_200_000.0,
            "elapsed_fraction": 0.6, "reporting_currency": "USD"}


def _weak_metrics():
    return {"fiscal_year": 2026, "target": 1_000_000.0, "won_to_date": 200_000.0,
            "gap": 800_000.0, "coverage": 1.2, "weighted_pipeline": 960_000.0,
            "elapsed_fraction": 0.8, "reporting_currency": "USD"}


def test_no_escalations_when_everything_healthy():
    esc = rules.derive_escalations(
        revenue_metrics=_healthy_metrics(),
        revenue_movement={"baseline": False},
        customer_attention=[], renewals=[], worries=[], approvals=[],
    )
    assert esc == []


def test_coverage_and_pace_escalate_when_weak():
    esc = rules.derive_escalations(
        revenue_metrics=_weak_metrics(),
        revenue_movement={"baseline": False},
        customer_attention=[], renewals=[], worries=[], approvals=[],
    )
    codes = {e["code"] for e in esc}
    assert "coverage_risk" in codes
    assert "behind_pace" in codes
    for e in esc:
        assert e["severity"] in ("high", "medium", "low")
        assert e["audience"] and e["why"] and e["evidence"]
        assert e["expected_outcome"] and e["suggested_action"]


def test_large_deal_risk_escalates_and_is_capped():
    worries = [
        {"opportunity_id": f"opp{i}", "opportunity_name": f"Deal {i}",
         "assessment_id": f"a{i}", "risk_score": 40, "tcv_amount": 500000,
         "top_risks": ["single_threaded", "stalled"]}
        for i in range(6)
    ]
    esc = rules.derive_escalations(
        revenue_metrics=_healthy_metrics(), revenue_movement={"baseline": False},
        customer_attention=[], renewals=[], worries=worries, approvals=[],
    )
    deal_esc = [e for e in esc if e["code"] == "large_deal_at_risk"]
    assert deal_esc
    assert len(deal_esc) <= rules.MAX_DEAL_ESCALATIONS
    assert any("assessment:a0" in e["evidence"] for e in deal_esc)


def test_low_risk_deals_do_not_escalate():
    worries = [{"opportunity_id": "o", "opportunity_name": "Small", "assessment_id": "a",
                "risk_score": 5, "tcv_amount": 1000, "top_risks": []}]
    esc = rules.derive_escalations(
        revenue_metrics=_healthy_metrics(), revenue_movement={"baseline": False},
        customer_attention=[], renewals=[], worries=worries, approvals=[],
    )
    assert not [e for e in esc if e["code"] == "large_deal_at_risk"]


def test_customer_and_renewal_and_approval_escalations():
    esc = rules.derive_escalations(
        revenue_metrics=_healthy_metrics(), revenue_movement={"baseline": False},
        customer_attention=[{"account_id": "acc1", "name": "Contoso",
                             "health_band": "at_risk", "health_score": 40,
                             "evidence_refs": ["account:acc1"]}],
        renewals=[{"account_id": "acc2", "name": "Initech", "days_to_renewal": 20,
                   "at_risk": True, "evidence_refs": ["account:acc2"]}],
        worries=[],
        approvals=[{"id": "ap1", "past_sla": True, "request_type": "intent.send_proposal",
                    "evidence_refs": ["approval:ap1"]}],
    )
    codes = {e["code"] for e in esc}
    assert {"customer_at_risk", "renewal_at_risk", "approvals_past_sla"} <= codes
    cust = next(e for e in esc if e["code"] == "customer_at_risk")
    assert "customer_success" in cust["audience"]


def test_summarize_operations_headline_numbers():
    s = rules.summarize_operations(
        revenue_metrics=_weak_metrics(),
        revenue_movement={"baseline": True, "won_delta": 50000.0,
                          "pipeline_delta": -20000.0},
        customer_portfolio={"customers_needing_attention": [{"name": "A"}],
                            "renewals_in_window": [{"at_risk": True}, {"at_risk": False}],
                            "expansion_opportunities": [{"name": "B"}], "scanned": 5},
        worries=[{"opportunity_name": "Big", "risk_score": 40}],
        approvals=[{"past_sla": True}, {"past_sla": False}],
        escalations=[{"code": "coverage_risk", "severity": "high"}],
    )
    assert s["target"] == 1_000_000.0
    assert s["won_to_date"] == 200_000.0
    assert 0.19 < s["attainment"] < 0.21
    assert s["customers_scanned"] == 5
    assert s["renewals_at_risk"] == 1
    assert s["past_sla_approvals"] == 1
    assert s["escalation_count"] == 1
    assert "coverage_risk" in s["escalation_codes"]


def test_diff_is_baseline_when_no_prior():
    d = rules.diff_operations(None, {"won_to_date": 100.0, "escalation_codes": []})
    assert d["baseline"] is False


def test_diff_reports_deltas_and_new_resolved_escalations():
    prev = {"won_to_date": 100_000.0, "gap": 900_000.0, "coverage": 1.0,
            "customers_needing_attention": 2, "escalation_codes": ["coverage_risk"]}
    curr = {"won_to_date": 250_000.0, "gap": 750_000.0, "coverage": 1.6,
            "customers_needing_attention": 1,
            "escalation_codes": ["behind_pace", "coverage_risk"]}
    d = rules.diff_operations(prev, curr)
    assert d["baseline"] is True
    assert d["won_delta"] == 150_000.0
    assert d["gap_delta"] == -150_000.0
    assert "behind_pace" in d["new_escalations"]
    assert d["resolved_escalations"] == []


def test_build_narrative_is_nonempty_and_grounded():
    s = rules.summarize_operations(
        revenue_metrics=_weak_metrics(), revenue_movement={"baseline": False},
        customer_portfolio={"customers_needing_attention": [], "renewals_in_window": [],
                            "expansion_opportunities": [], "scanned": 0},
        worries=[], approvals=[],
        escalations=[{"code": "coverage_risk", "severity": "high"}],
    )
    text = rules.build_narrative(s, [{"code": "coverage_risk", "severity": "high",
                                      "why": "coverage below floor"}],
                                {"baseline": False})
    assert isinstance(text, str) and len(text) > 20
    assert "coverage" in text.lower()


def test_persona_view_filters_escalations_by_audience():
    review = {
        "summary": {"target": 1_000_000.0, "won_to_date": 200_000.0},
        "escalations": [
            {"code": "coverage_risk", "severity": "high", "audience": ["cro", "revops"],
             "why": "w", "suggested_action": "a"},
            {"code": "customer_at_risk", "severity": "high",
             "audience": ["customer_success", "cro"], "why": "w", "suggested_action": "a"},
        ],
        "narrative": "n", "diff": {"baseline": False},
    }
    cs = rules.persona_view("customer_success", review)
    cs_codes = {e["code"] for e in cs["escalations"]}
    assert cs_codes == {"customer_at_risk"}

    cro = rules.persona_view("cro", review)
    assert len(cro["escalations"]) == 2
    assert cro["persona"] == "cro"
