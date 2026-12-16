"""Mission Control — pure composition rules (MISSION-007).

Tests the REAL rules module (src/services/mission_control_rules). The law:
Mission Control composes existing outputs — these rules categorize and
assemble, they NEVER compute revenue, risk, or ranking. Every assembled
element keeps its source's evidence references.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.services.mission_control_rules import (
    build_forecast_brief,
    categorize_approvals,
)

NOW = datetime(2026, 7, 3, 9, 0, tzinfo=UTC)


def _approval(**over):
    base = {
        "id": "ap1",
        "request_type": "intent.send_follow_up_email",
        "sla_due_at": NOW + timedelta(days=2),
        "entity_type": "opportunities",
        "entity_id": "opp1",
        "rationale": "draft",
    }
    base.update(over)
    return base


class TestApprovalBottlenecks:
    def test_past_sla_is_flagged_blocking(self) -> None:
        rows = [_approval(sla_due_at=NOW - timedelta(hours=3))]
        out = categorize_approvals(rows, now=NOW)
        assert out[0]["past_sla"] is True
        assert "blocking" in out[0]["why_it_matters"].lower()

    def test_why_it_matters_names_the_action_class(self) -> None:
        rows = [
            _approval(id="a", request_type="intent.send_follow_up_email"),
            _approval(id="b", request_type="intent.create_task"),
            _approval(id="c", request_type="quota_reduction"),
        ]
        out = categorize_approvals(rows, now=NOW)
        by_id = {o["id"]: o for o in out}
        assert "customer" in by_id["a"]["why_it_matters"].lower()
        assert by_id["b"]["why_it_matters"]
        assert by_id["c"]["why_it_matters"]

    def test_past_sla_sorts_first(self) -> None:
        rows = [
            _approval(id="fresh", sla_due_at=NOW + timedelta(days=3)),
            _approval(id="late", sla_due_at=NOW - timedelta(days=1)),
        ]
        out = categorize_approvals(rows, now=NOW)
        assert out[0]["id"] == "late"

    def test_empty_is_empty(self) -> None:
        assert categorize_approvals([], now=NOW) == []


class TestForecastBrief:
    def _movement(self):
        return {
            "baseline": True,
            "won_delta": 100_000.0,
            "pipeline_delta": -150_000.0,
            "entered_pipeline": [{"id": "n", "name": "New", "weighted": 50_000.0}],
            "left_pipeline": [{"id": "g", "name": "Gone", "weighted": 200_000.0}],
            "resized": [{"id": "r", "name": "Resized", "delta": -80_000.0}],
            "evidence_refs": ["snapshot:s1", "snapshot:s2"],
        }

    def _insights(self):
        return [
            {
                "code": "close_date_hygiene",
                "severity": "medium",
                "evidence": ["30% of weighted pipeline carries a past close date"],
                "coaching": {
                    "impact": "i",
                    "action": "a",
                    "expected_outcome": "e",
                    "priority": 2,
                },
            }
        ]

    def _worries(self):
        return [
            {
                "opportunity_id": "w1",
                "opportunity_name": "Whale",
                "assessment_id": "as1",
                "risk_score": 7,
                "top_risks": ["gone_quiet"],
                # The wire shape since 2026-12-09: codes AND labels, same
                # slice, same order. This fixture exercises the NORMAL path;
                # `test_autonomous_ops_rules` deliberately omits the labels to
                # keep the fallback covered. Do not "tidy" them to match.
                "top_risk_labels": ["No contact in 14+ days"],
            }
        ]

    def test_brief_composes_all_sections_with_evidence(self) -> None:
        brief = build_forecast_brief(self._movement(), self._insights(), self._worries())
        assert brief["available"] is True
        # movement carried through verbatim references — never recomputed
        assert "snapshot:s1" in brief["evidence_refs"]
        assert any("Gone" in d["label"] for d in brief["discuss"])
        assert any("Whale" in d["label"] for d in brief["discuss"])
        assert any("close_date_hygiene" in w["code"] for w in brief["weak_assumptions"])
        assert brief["agenda"] and all(isinstance(a, str) for a in brief["agenda"])

    def test_brief_is_honest_without_movement_baseline(self) -> None:
        brief = build_forecast_brief(
            {"baseline": False, "note": "no history"}, self._insights(), self._worries()
        )
        assert brief["available"] is True
        assert brief["movement_note"] == "no history"
        assert all("snapshot" not in r for r in brief["evidence_refs"])

    def test_brief_with_nothing_is_honestly_empty(self) -> None:
        brief = build_forecast_brief({"baseline": False, "note": "n"}, [], [])
        assert brief["discuss"] == []
        assert brief["weak_assumptions"] == []
        assert any("nothing" in a.lower() or "no " in a.lower() for a in brief["agenda"])
