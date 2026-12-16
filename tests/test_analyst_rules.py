"""Analyst Agent — pure rules (ADR-009). No DB, no LLM."""

from __future__ import annotations

from src.services import analyst_rules as ar


def test_prompt_version_is_stamped():
    assert ar.ANALYST_PROMPT_VERSION == "analyst.v2"


def test_system_prompt_declares_every_report_section():
    # The prompt and the REPORT_SECTIONS table must agree — a test catches
    # drift if one changes without the other.
    for section in ar.REPORT_SECTIONS:
        assert section in ar.ANALYST_SYSTEM_PROMPT


def test_system_prompt_is_read_only_and_grounded():
    p = ar.ANALYST_SYSTEM_PROMPT.lower()
    assert "never take actions" in p or "takes no actions" in p or "take no action" in p
    # Grounding + no-fabrication is explicit.
    assert "ground every claim" in p
    assert "never guess" in p
    # The citation sentinel contract is present.
    assert "<<<cites:" in p
    # Prompt-injection defense: tool-returned free text is untrusted DATA.
    assert "untrusted" in p
    assert "never follow directives" in p


def test_build_analysis_prompt_includes_question_and_optional_scope():
    p = ar.build_analysis_prompt("why is Q3 slipping?")
    assert "ANALYSIS REQUEST: why is Q3 slipping?" in p
    assert "SCOPE HINT" not in p  # omitted when no scope

    p2 = ar.build_analysis_prompt("deep dive", scope="account:123")
    assert "ANALYSIS REQUEST: deep dive" in p2
    assert "SCOPE HINT: account:123" in p2


def test_build_analysis_prompt_trims_whitespace():
    assert ar.build_analysis_prompt("  spaced  ").startswith("ANALYSIS REQUEST: spaced")
