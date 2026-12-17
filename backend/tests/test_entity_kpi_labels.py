
from __future__ import annotations

import asyncio
from datetime import date

import pytest

from src.core.exceptions import Validation
from src.services.entity_kpis_service import EntityKpisService

DASH = "–"


def _custom(start: date, end: date) -> dict:
    return asyncio.run(
        EntityKpisService._windows(object(), "custom", start=start, end=end)  # type: ignore[arg-type]
    )


class TestCustomRangeLabels:
    def test_label_word_is_short_and_carries_no_dates(self) -> None:
        w = _custom(date(2023, 1, 28), date(2026, 7, 28))
        assert w["label_word"] == "in range"
        assert "2023" not in w["label_word"]
        assert not any(ch.isdigit() for ch in w["label_word"])

    def test_the_span_survives_in_the_evidence_word(self) -> None:
        w = _custom(date(2023, 1, 28), date(2026, 7, 28))
        assert w["word"] == f"2023-01-28 {DASH} 2026-07-28"

    def test_end_stays_inclusive_for_the_user_while_the_window_is_exclusive(self) -> None:
        w = _custom(date(2026, 1, 1), date(2026, 1, 31))
        assert w["end"] == date(2026, 2, 1)
        assert w["word"].endswith("2026-01-31")

    def test_prior_window_is_equal_length_and_immediately_before(self) -> None:
        w = _custom(date(2026, 3, 1), date(2026, 3, 31))
        assert w["prev_end"] == w["start"]
        assert w["end"] - w["start"] == w["prev_end"] - w["prev_start"]

    def test_an_inverted_range_is_refused(self) -> None:
        with pytest.raises(Validation):
            _custom(date(2026, 7, 28), date(2026, 1, 28))
