"""Deal Coach — pure reasoning rules (MISSION-004).

Tests the REAL rules module (src/services/coach_rules). The law (004 §3):
signals and risks are DETERMINISTIC functions over evidence rows — the LLM
narrates them, never computes them. Every risk carries evidence strings with
the actual numbers and a complete coaching payload (impact, action,
expected outcome, priority).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.services.coach_rules import (
    RISK_LABELS,
    compute_signals,
    derive_risks,
    rank_worry,
    risk_label,
)

NOW = datetime(2026, 7, 3, 12, 0, tzinfo=UTC)


def _evidence(**over):
    base = {
        "now": NOW,
        "stage": "proposing",
        "stage_changed_at": NOW - timedelta(days=5),
        "expected_close_date": (NOW + timedelta(days=45)).date(),
        "tcv_amount": 100_000,
        "activities": [
            {"occurred_at": NOW - timedelta(days=2), "contact_id": "c1"},
            {"occurred_at": NOW - timedelta(days=9), "contact_id": "c2"},
        ],
        "meetings": [{"recorded_at": NOW - timedelta(days=2), "has_summary": True}],
        "commitments": [
            {"status": "open", "due_date": (NOW + timedelta(days=3)).date()},
        ],
    }
    base.update(over)
    return base


class TestSignals:
    def test_basic_signal_math(self) -> None:
        s = compute_signals(_evidence())
        assert s["days_in_stage"] == 5
        assert s["days_since_last_customer_touch"] == 2
        assert s["distinct_contacts_30d"] == 2
        assert s["overdue_commitments"] == 0
        assert s["open_commitments"] == 1
        assert s["days_to_close"] == 45

    def test_no_activity_means_infinite_silence(self) -> None:
        s = compute_signals(_evidence(activities=[], meetings=[]))
        assert s["days_since_last_customer_touch"] is None
        assert s["distinct_contacts_30d"] == 0

    def test_overdue_commitments_counted(self) -> None:
        s = compute_signals(
            _evidence(
                commitments=[
                    {"status": "open", "due_date": (NOW - timedelta(days=4)).date()},
                    {"status": "open", "due_date": (NOW - timedelta(days=1)).date()},
                    {"status": "done", "due_date": (NOW - timedelta(days=9)).date()},
                ]
            )
        )
        assert s["overdue_commitments"] == 2

    def test_momentum_ratio_compares_recent_fortnights(self) -> None:
        acts = [
            {"occurred_at": NOW - timedelta(days=d), "contact_id": "c"}
            for d in (1, 3, 20, 22, 25, 27)
        ]
        s = compute_signals(_evidence(activities=acts))
        # 2 touches in last 14d vs 4 in the prior 14d → 0.5
        assert s["momentum_ratio"] == 0.5

    def test_close_date_past_is_negative(self) -> None:
        s = compute_signals(
            _evidence(expected_close_date=(NOW - timedelta(days=10)).date())
        )
        assert s["days_to_close"] == -10


class TestRisks:
    def _codes(self, risks):
        return {r["code"] for r in risks}

    def test_healthy_deal_has_no_high_risks(self) -> None:
        risks = derive_risks(compute_signals(_evidence()), stage="proposing")
        assert not [r for r in risks if r["severity"] == "high"]

    def test_single_threaded_late_stage_is_high(self) -> None:
        ev = _evidence(
            activities=[{"occurred_at": NOW - timedelta(days=2), "contact_id": "c1"}]
        )
        risks = derive_risks(compute_signals(ev), stage="proposing")
        assert "single_threaded" in self._codes(risks)
        r = next(x for x in risks if x["code"] == "single_threaded")
        assert r["severity"] == "high"
        assert any("1" in e for e in r["evidence"])  # the actual count is cited

    def test_gone_quiet_severity_scales_with_stage(self) -> None:
        ev = _evidence(
            activities=[{"occurred_at": NOW - timedelta(days=20), "contact_id": "c1"}],
            meetings=[],
        )
        late = derive_risks(compute_signals(ev), stage="closing")
        early = derive_risks(compute_signals(ev), stage="qualifying")
        assert next(r for r in late if r["code"] == "gone_quiet")["severity"] == "high"
        assert next(r for r in early if r["code"] == "gone_quiet")["severity"] == "medium"

    def test_close_date_in_past_flags_forecast_realism(self) -> None:
        ev = _evidence(expected_close_date=(NOW - timedelta(days=3)).date())
        risks = derive_risks(compute_signals(ev), stage="proposing")
        assert "close_date_past" in self._codes(risks)

    def test_overdue_commitments_flagged(self) -> None:
        ev = _evidence(
            commitments=[
                {"status": "open", "due_date": (NOW - timedelta(days=2)).date()}
            ]
        )
        risks = derive_risks(compute_signals(ev), stage="proposing")
        assert "overdue_commitments" in self._codes(risks)

    def test_no_next_step_in_late_stage(self) -> None:
        ev = _evidence(commitments=[])
        risks = derive_risks(compute_signals(ev), stage="closing")
        assert "no_agreed_next_step" in self._codes(risks)

    def test_every_risk_carries_complete_coaching(self) -> None:
        ev = _evidence(
            activities=[],
            meetings=[],
            commitments=[],
            expected_close_date=(NOW - timedelta(days=1)).date(),
        )
        for r in derive_risks(compute_signals(ev), stage="closing"):
            assert r["evidence"], r["code"]
            for key in ("impact", "action", "expected_outcome", "priority"):
                assert r["coaching"].get(key), (r["code"], key)
            assert r["coaching"]["priority"] in (1, 2, 3)
            # Every risk carries its own words — no consumer humanizes a code.
            assert r.get("label"), r["code"]
            assert "_" not in r["label"], r["label"]

    def test_stale_stage_thresholds_differ_by_stage(self) -> None:
        ev = _evidence(stage_changed_at=NOW - timedelta(days=18))
        closing = derive_risks(compute_signals(ev), stage="closing")
        qualifying = derive_risks(compute_signals(ev), stage="qualifying")
        assert "stale_stage" in self._codes(closing)
        assert "stale_stage" not in self._codes(qualifying)


class TestWorryRanking:
    def test_ranked_by_risk_weight_then_value(self) -> None:
        a = {"opportunity_id": "a", "risk_score": 6, "tcv_amount": 50_000}
        b = {"opportunity_id": "b", "risk_score": 6, "tcv_amount": 500_000}
        c = {"opportunity_id": "c", "risk_score": 2, "tcv_amount": 900_000}
        ranked = rank_worry([a, b, c])
        assert [r["opportunity_id"] for r in ranked] == ["b", "a", "c"]

    def test_risk_score_is_severity_weighted(self) -> None:
        from src.services.coach_rules import risk_score

        assert risk_score(
            [{"severity": "high"}, {"severity": "medium"}, {"severity": "medium"}]
        ) == 3 + 1 + 1


class TestRiskLabels:
    """The ONE place a risk code becomes words (2026-12-09).

    Before this, Today read "top risks: single_threaded, gone_quiet,
    stale_stage" and eight backend sites joined bare codes into sentences.
    """

    def test_every_code_derive_risks_can_emit_has_a_label(self) -> None:
        """The tripwire: add a 9th risk without a label and this fails loudly.

        Scraped from the SOURCE rather than from a hand-kept list, because a
        hand-kept list is the thing that goes stale and lets a code through.
        """
        import re
        from pathlib import Path

        src = Path("src/services/coach_rules.py").read_text(encoding="utf-8")
        emitted = set(re.findall(r'_risk\(\s*"([a-z_]+)"', src, re.S))
        assert emitted, "the scrape found no codes — the pattern has drifted"
        missing = emitted - set(RISK_LABELS)
        assert not missing, f"risk codes with no label: {sorted(missing)}"

    def test_no_label_is_a_snake_case_code(self) -> None:
        for code, label in RISK_LABELS.items():
            assert "_" not in label, (code, label)
            assert label[0].isupper(), (code, label)

    def test_an_unknown_code_still_reads_as_english(self) -> None:
        """The fallback is NOT optional — `test_autonomous_ops_rules` already
        carries a fixture code ("stalled") that is not in the vocabulary, and
        persisted assessments can carry codes since renamed."""
        assert risk_label("stalled") == "Stalled"
        assert risk_label("some_new_risk") == "Some new risk"
        assert "_" not in risk_label("another_unmapped_code")

    def test_a_missing_code_never_returns_an_empty_label(self) -> None:
        """An empty label would render as a blank line where a risk should be."""
        assert risk_label("") == "Risk"
        assert risk_label("   ") == "Risk"

    def test_the_three_codes_from_the_report_read_as_english(self) -> None:
        assert risk_label("single_threaded") == "Only one contact engaged"
        assert risk_label("gone_quiet") == "No contact in 14+ days"
        assert risk_label("stale_stage") == "Stuck in this stage"
