
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.services import pipeline_query as pq


class _Settings:
    def __init__(self, start_month: int) -> None:
        self.fiscal_year_start_month = start_month


def _stub_settings(monkeypatch, start_month: int) -> None:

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
        )
        fy, q, assumed = await pq.resolve_fiscal_period(None, None, {})
        now = datetime.now(UTC)
        assert fy == now.year
        assert q == (now.month - 1) // 3 + 1
        assert assumed is True

    @pytest.mark.asyncio
    async def test_a_partial_period_still_counts_as_assumed(self, monkeypatch):
        _stub_settings(monkeypatch, 1)
        fy, q, assumed = await pq.resolve_fiscal_period(
            None, None, {"fiscal_year": 2030}
        )
        assert fy == 2030
        assert assumed is True

    @pytest.mark.asyncio
    async def test_a_non_calendar_fiscal_year_is_respected(self, monkeypatch):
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
        assert "No period was named" in note
        assert "Name a period" in note


def test_no_hardcoded_year_or_quarter_survives_in_the_executor():
    import inspect
    import re

    src = inspect.getsource(pq.execute_query_plan)
    assert not re.search(r'plan\.get\("fiscal_year"\)\s*or\s*\d', src)
    assert not re.search(r'plan\.get\("quarter"\)\s*or\s*\d', src)


def test_the_planner_is_told_not_to_guess_a_year():
    prompt = pq.PIPELINE_QUERY_SYSTEM_PROMPT
    assert "never guess a year" in prompt
    assert "ONLY if the question " in prompt
