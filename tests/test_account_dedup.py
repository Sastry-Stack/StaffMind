"""Account dedup normalization — exercises the Pinacca name variants.

Spec: §05.02 (FR-AC-02 dedup), workshop reference Shishir Round 1.
This test uses pure normalization (no DB) so it runs without a Postgres connection.
"""

from __future__ import annotations

import pytest

from src.services.account_service import normalize_name


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Pinacca", "pinacca"),
        ("Pinacca Inc", "pinacca"),
        ("Pinacca Inc.", "pinacca"),
        ("Pinacca Incorporated", "pinacca"),
        ("PINACCA INC", "pinacca"),
        ("Pinacca  Inc.", "pinacca"),
        ("Pinacca Space IT", "pinacca space it"),
        ("Acme Pvt Ltd", "acme"),
        ("Acme Pvt. Ltd.", "acme"),
        ("Acme LLC", "acme"),
        ("Cognitive GmbH", "cognitive"),
    ],
)
def test_normalize_name_strips_suffix_and_lowercases(raw: str, expected: str) -> None:
    assert normalize_name(raw) == expected
