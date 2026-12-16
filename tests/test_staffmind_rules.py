"""Ask StaffMind — pure conversation rules (MISSION-003).

Tests the REAL rules module (src/services/staffmind_rules) that the
conversation service uses every turn. The permanent guarantees:

  * Citations are validated against retrieved evidence — a claim can only
    cite rows the tools actually returned (never-fabricate, 004 §10).
  * Empty evidence forces the honest-empty answer (no data → say so).
  * Turn context is budgeted deterministically (newest-first, whole
    messages only, anchors always present).
  * Only registered tools resolve; only registered actions map to engine
    intents; everything else fails closed.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Validation
from src.services.staffmind_rules import (
    assemble_turn_context,
    build_intent_submission,
    honest_empty_required,
    parse_composed_answer,
    render_evidence_fallback,
    resolve_tool,
    validate_citations,
)

OPP = uuid.uuid4()
CONTACT = uuid.uuid4()


class TestCitations:
    def test_keeps_only_cited_ids_that_exist_in_evidence(self) -> None:
        allowed = {"opportunity:abc", "transcript:t1"}
        kept, stripped = validate_citations(
            ["opportunity:abc", "made-up:999", "transcript:t1"], allowed
        )
        assert kept == ["opportunity:abc", "transcript:t1"]
        assert stripped == ["made-up:999"]

    def test_empty_claims_are_fine(self) -> None:
        kept, stripped = validate_citations([], {"a:1"})
        assert kept == [] and stripped == []

    def test_duplicates_collapse(self) -> None:
        kept, _ = validate_citations(["a:1", "a:1"], {"a:1"})
        assert kept == ["a:1"]


class TestHonestEmpty:
    def test_all_tools_empty_forces_honest_answer(self) -> None:
        assert honest_empty_required({"what_changed": [], "my_focus": []}) is True

    def test_any_rows_means_normal_answer(self) -> None:
        assert honest_empty_required({"what_changed": [{"id": 1}], "my_focus": []}) is False

    def test_no_tools_ran_is_not_empty_evidence(self) -> None:
        """A pure-conversational turn (no tools) is not the same as
        evidence-came-back-empty."""
        assert honest_empty_required({}) is False


class TestTurnContext:
    def _msg(self, role: str, content: str) -> dict:
        return {"role": role, "content": content}

    def test_newest_messages_win_the_budget(self) -> None:
        msgs = [self._msg("user", f"m{i} " + "x" * 50) for i in range(20)]
        ctx = assemble_turn_context(msgs, anchors={"opportunity": str(OPP)}, max_chars=400)
        assert "m19" in ctx
        assert "m0" not in ctx  # oldest dropped, newest kept

    def test_messages_never_split(self) -> None:
        msgs = [self._msg("user", "AAAA" * 30), self._msg("assistant", "BBBB" * 30)]
        ctx = assemble_turn_context(msgs, anchors={}, max_chars=150)
        # whichever survives must be whole
        assert ("AAAA" * 30 in ctx) or ("BBBB" * 30 in ctx)
        assert "AAAB" not in ctx

    def test_anchors_always_present(self) -> None:
        ctx = assemble_turn_context([], anchors={"opportunity": str(OPP)}, max_chars=100)
        assert str(OPP) in ctx


class TestToolRegistry:
    @pytest.mark.parametrize(
        "name",
        ["find_records", "summarize_records", "meeting_recap", "what_changed",
         "my_focus", "opportunity_lookup"],
    )
    def test_known_tools_resolve(self, name: str) -> None:
        assert resolve_tool(name).name == name

    def test_unknown_tool_fails_closed(self) -> None:
        with pytest.raises(Validation, match="Unknown tool"):
            resolve_tool("run_sql")


class TestActionMapping:
    def test_create_task_maps_to_engine_intent(self) -> None:
        sub = build_intent_submission(
            "create_task",
            {"title": "Send pricing", "opportunity_id": str(OPP)},
            on_behalf_of=str(OPP),
        )
        assert sub["intent_type"] == "create_task"
        assert sub["payload"]["entity_type"] == "opportunities"
        assert sub["payload"]["title"] == "Send pricing"

    def test_draft_follow_up_maps_to_send_intent(self) -> None:
        sub = build_intent_submission(
            "send_follow_up",
            {
                "opportunity_id": str(OPP),
                "to_contact_id": str(CONTACT),
                "subject": "Re: yesterday",
                "body_markdown": "Thanks…",
                "citations": ["transcript:t1"],
            },
            on_behalf_of=str(OPP),
        )
        assert sub["intent_type"] == "send_follow_up_email"
        assert sub["payload"]["to_contact_id"] == str(CONTACT)

    def test_unknown_action_fails_closed(self) -> None:
        with pytest.raises(Validation, match="Unknown action"):
            build_intent_submission("delete_everything", {}, on_behalf_of=str(OPP))

    def test_missing_required_arg_fails_closed(self) -> None:
        with pytest.raises(Validation):
            build_intent_submission("create_task", {"title": ""}, on_behalf_of=str(OPP))


# ── parse_composed_answer (shared by pipeline compose + agent-runtime turn) ──


def test_parse_composed_answer_extracts_cites_and_next():
    raw = (
        "## Pipeline\nAcme is at **$200k**.\n"
        "<<<CITES: opp:1, task:2 >>>\n"
        "<<<NEXT: send the recap>>>"
    )
    answer, cites, nxt = parse_composed_answer(raw)
    assert "Acme is at **$200k**" in answer
    assert "<<<" not in answer  # sentinels stripped
    assert cites == ["opp:1", "task:2"]
    assert nxt == "send the recap"


def test_parse_composed_answer_preserves_markdown_table():
    raw = (
        "| Stage | Count |\n|---|---|\n| Won | 3 |\n"
        "<<<CITES: opp:1>>>"
    )
    answer, cites, nxt = parse_composed_answer(raw)
    assert "| Stage | Count |" in answer and "| Won | 3 |" in answer
    assert cites == ["opp:1"]
    assert nxt is None


def test_parse_composed_answer_no_sentinels():
    answer, cites, nxt = parse_composed_answer("Just a plain answer.")
    assert answer == "Just a plain answer."
    assert cites == [] and nxt is None


def test_parse_composed_answer_empty_raises():
    import pytest as _pytest

    with _pytest.raises(ValueError):
        parse_composed_answer("<<<CITES: opp:1>>>")  # nothing but sentinels
    with _pytest.raises(ValueError):
        parse_composed_answer("")


def test_parse_composed_answer_strips_unclosed_trailing_sentinel():
    # A turn truncated mid-marker must never leak the raw control token into
    # the visible answer.
    answer, cites, nxt = parse_composed_answer(
        "Acme is at $200k.\n<<<CITES: opp:1"  # never closed with >>>
    )
    assert answer == "Acme is at $200k."
    assert "<<<" not in answer
    answer2, _, nxt2 = parse_composed_answer("Focus on Acme today.\n<<<NEXT: draft the")
    assert answer2 == "Focus on Acme today."
    assert "<<<" not in answer2


# ── render_evidence_fallback (ONE shared fallback — StaffMind + Analyst, rule 12) ─


def test_render_evidence_fallback_groups_by_tool_and_shows_rows():
    out = render_evidence_fallback(
        {
            "my_focus": [
                {"cite": "opp:1", "label": "Acme", "detail": "stale 21 days"},
            ],
            "summarize_records": [
                {"cite": "group:opportunities.stage.__total__", "label": "Total",
                 "detail": "$1.2M"}
            ],
        }
    )
    assert "my focus" in out and "summarize records" in out
    assert "Acme" in out and "$1.2M" in out


def test_render_evidence_fallback_tone_knob_and_empty_tools_skipped():
    out = render_evidence_fallback(
        {"empty_tool": [], "deal_assessment": [{"cite": "assessment:1", "label": "Risk"}]},
        lead="## Findings",
        max_rows=5,
    )
    assert out.startswith("## Findings")
    assert "empty tool" not in out  # a tool that returned nothing is skipped
    assert "Risk" in out
