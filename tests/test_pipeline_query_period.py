"""D18 — an undated period question must not be answered about a fixed quarter.

`forecast.quarterly_report` and `targets.attainment` defaulted to
`fiscal_year or 2026` / `quarter or 1`. Two things were wrong with that, and the
second is the worse one:

  * "how are we tracking against plan?" — a question with no period in it —
    was answered for Q1, silently, whatever the date;
  * the literal `2026` made it a wrong-YEAR answer from FY2027 onward,
    permanently, with a confident number and citations attached.

The period now comes from the ORG's fiscal calendar, and an answer that filled
the period in from today SAYS so. These are pure: the resolver is exercised
against a stubbed settings service, so no DB is needed to pin the arithmetic.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.services import pipeline_query as pq


class _Settings:
    def __init__(self, start_month: int) -> None:
        self.fiscal_year_start_month = start_month


def _stub_settings(monkeypatch, start_month: int) -> None:
    """Stand in for OrgSettingsService — the resolver only reads one field."""

    class _Svc:
        def __init__(self, session, actor):
            pass

        async def get_settings(self):
            return _Settings(start_month)

    import src.services.org_settings_service as oss

    monkeypatch.setattr(oss, "OrgSettingsService", _Svc)


class TestAStatedPeriodIsHonoured:
    @pytest.mark.asyncio
    async def test_both_given_needs_no_settings_lookup(self):
        # Nothing is stubbed: if this touched the settings service it would
        # blow up, which is the point — a fully stated period is answered as
        # asked, with no assumption to disclose.
        fy, q, assumed = await pq.resolve_fiscal_period(
            None, None, {"fiscal_year": 2025, "quarter": 3}
        )
        assert (fy, q, assumed) == (2025, 3, False)

    @pytest.mark.asyncio
    async def test_strings_from_the_planner_are_accepted(self):
        fy, q, assumed = await pq.resolve_fiscal_period(
            None, None, {"fiscal_year": "2024", "quarter": "2"}
        )
        assert (fy, q) == (2024, 2)


class TestAnUndatedQuestionUsesTodayAndSaysSo:
    @pytest.mark.asyncio
    async def test_a_calendar_year_org_gets_the_quarter_in_progress(
        self, monkeypatch
    ):
        _stub_settings(monkeypatch, 1)
        monkeypatch.setattr(
            pq, "UTC", UTC
        )  # the resolver reads datetime.now(UTC) — real clock, real answer
        fy, q, assumed = await pq.resolve_fiscal_period(None, None, {})
        now = datetime.now(UTC)
        assert fy == now.year
        assert q == (now.month - 1) // 3 + 1
        assert assumed is True

    @pytest.mark.asyncio
    async def test_a_partial_period_still_counts_as_assumed(self, monkeypatch):
        # A year with no quarter is still a question that did not name a
        # period; filling the quarter in silently is the same defect.
        _stub_settings(monkeypatch, 1)
        fy, q, assumed = await pq.resolve_fiscal_period(
            None, None, {"fiscal_year": 2030}
        )
        assert fy == 2030
        assert assumed is True

    @pytest.mark.asyncio
    async def test_a_non_calendar_fiscal_year_is_respected(self, monkeypatch):
        # An org whose year starts in April has April-June as Q1. This is why
        # a calendar default was wrong even in 2026, not only afterwards.
        from src.services.revenue_guards import fiscal_year_and_period

        _stub_settings(monkeypatch, 4)
        fy, q, _ = await pq.resolve_fiscal_period(None, None, {})
        expect_fy, period = fiscal_year_and_period(datetime.now(UTC), 4)
        assert fy == expect_fy
        assert q == (period - 1) // 3 + 1


class TestTheAssumptionIsDisclosed:
    def test_the_note_names_the_period_and_invites_a_correction(self):
        note = pq.period_assumption_note(2026, 3)
        assert "FY2026 Q3" in note
        # An assumption the reader cannot see is indistinguishable from a fact.
        assert "No period was named" in note
        assert "Name a period" in note


def test_no_hardcoded_year_or_quarter_survives_in_the_executor():
    """The literal defaults are gone — not moved, not re-spelled.

    A year written into a query executor ages into a wrong answer rather than
    an error, which is why this is pinned structurally rather than by behaviour.
    """
    import inspect
    import re

    src = inspect.getsource(pq.execute_query_plan)
    assert not re.search(r'plan\.get\("fiscal_year"\)\s*or\s*\d', src)
    assert not re.search(r'plan\.get\("quarter"\)\s*or\s*\d', src)


def test_the_planner_is_told_not_to_guess_a_year():
    """The other half: the executor can only fill in a period the planner left
    out. If the prompt invites a guessed year, the guess is honoured."""
    prompt = pq.PIPELINE_QUERY_SYSTEM_PROMPT
    assert "never guess a year" in prompt
    assert "ONLY if the question " in prompt
