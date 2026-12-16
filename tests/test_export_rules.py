"""Pure export rules — column selection, value coercion, attainment filtering.

Tombstone for the filtered-export capability (FR-R-11 / FR-B-04). These are the
rules that decide WHAT lands in a downloaded file; they run without a database,
so every branch is cheap to pin.

The regressions being locked:
  * enums exporting as 'OppStage.QUALIFYING' instead of 'qualifying' (caught
    live against the running stack, 2026-07-28);
  * a nested sync object exporting as 'nda_status=None; msa_status=None';
  * a stale saved column set 422-ing an export instead of falling back;
  * per-row attainment being re-derived here instead of coming from the
    Formula Library, and a no-target row being reported as 0% rather than
    honestly absent.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum

import pytest

from src.services.export_rules import (
    ENTITY_COLUMNS,
    MAX_EXPORT_ROWS,
    _scalar,
    filter_attainment_rows,
    row_attainment_pct,
    select_columns,
    shape_rows,
)


class _Stage(str, Enum):
    QUALIFYING = "qualifying"


# ---------------------------------------------------------------- coercion


def test_enum_exports_its_value_not_its_repr() -> None:
    """The live bug: domain enums subclass `str`, so a naive `str(value)`
    yields 'OppStage.QUALIFYING'. A spreadsheet must read the value."""
    assert _scalar(_Stage.QUALIFYING) == "qualifying"


def test_none_is_blank_never_the_word_none() -> None:
    assert _scalar(None) == ""


def test_bool_is_yes_no() -> None:
    assert _scalar(True) == "Yes"
    assert _scalar(False) == "No"


def test_decimal_becomes_a_number_so_excel_can_sum_it() -> None:
    v = _scalar(Decimal("1234.50"))
    assert isinstance(v, float) and v == 1234.50


def test_dates_are_iso() -> None:
    assert _scalar(date(2026, 7, 28)) == "2026-07-28"
    assert _scalar(datetime(2026, 7, 28, 9, 30, tzinfo=timezone.utc)).startswith(
        "2026-07-28T09:30"
    )


def test_nested_object_drops_unset_keys() -> None:
    """A mostly-empty sync object must not export as 'a=None; b=None'."""
    assert _scalar({"nda_status": None, "msa_status": "signed"}) == "msa_status=signed"
    assert _scalar({"nda_status": None}) == ""


def test_list_joins_and_coerces_members() -> None:
    assert _scalar([_Stage.QUALIFYING, "x", None]) == "qualifying; x"


# ---------------------------------------------------------------- columns


def test_requested_columns_win_and_keep_their_order() -> None:
    cols = select_columns("accounts", ["account_status", "name"])
    assert [c.field for c in cols] == ["account_status", "name"]


def test_unknown_columns_are_ignored_not_rejected() -> None:
    """A saved view naming a since-removed field must still export."""
    cols = select_columns("accounts", ["name", "field_that_no_longer_exists"])
    assert [c.field for c in cols] == ["name"]


def test_all_unknown_falls_back_to_the_full_catalogue() -> None:
    """Never emit a zero-column file."""
    cols = select_columns("accounts", ["nonsense"])
    assert cols == ENTITY_COLUMNS["accounts"]


def test_no_selection_exports_the_default_catalogue() -> None:
    assert select_columns("leads", None) == ENTITY_COLUMNS["leads"]


def test_every_dataset_has_columns() -> None:
    for dataset, cols in ENTITY_COLUMNS.items():
        assert cols, f"{dataset} has no export columns"
        assert len({c.field for c in cols}) == len(cols), f"{dataset} has dupes"


def test_shape_rows_keys_by_human_label_and_fills_gaps() -> None:
    cols = select_columns("accounts", ["name", "industry"])
    rows, headers = shape_rows([{"name": "Acme"}], cols)
    assert headers == ["Account", "Industry"]
    # `industry` absent from the row → blank cell, not a KeyError.
    assert rows == [{"Account": "Acme", "Industry": ""}]


def test_export_ceiling_is_a_real_number() -> None:
    """The router refuses above this rather than truncating silently."""
    assert MAX_EXPORT_ROWS >= 10_000


# ------------------------------------------------------------- attainment


def _row(name: str, won: str, target: str, **extra: object) -> dict:
    return {"name": name, "won": won, "target": target, **extra}


def test_attainment_is_a_percent_from_the_formula_library() -> None:
    # 250 / 1000 = 25%.
    assert row_attainment_pct(_row("A", "250", "1000")) == 25.0


def test_no_target_is_an_honest_absence_not_zero_percent() -> None:
    assert row_attainment_pct(_row("A", "250", "0")) is None


def test_provisional_wins_are_not_in_the_numerator() -> None:
    """H-8 — the verbal book never inflates attainment."""
    row = _row("A", "250", "1000", won_provisional="750")
    assert row_attainment_pct(row) == 25.0


def test_search_matches_name_substring_case_insensitively() -> None:
    rows = [_row("Hema Attibele", "1", "10"), _row("Kannan V", "1", "10")]
    out = filter_attainment_rows(rows, search="hema")
    assert [r["name"] for r in out] == ["Hema Attibele"]


@pytest.mark.parametrize(
    "band,expected",
    [
        ("all", {"under", "ontrack", "over", "notarget"}),
        ("under", {"under"}),
        ("ontrack", {"ontrack"}),
        ("over", {"over"}),
    ],
)
def test_coverage_bands(band: str, expected: set[str]) -> None:
    rows = [
        _row("under", "500", "1000"),      # 50%
        _row("ontrack", "800", "1000"),    # 80%
        _row("over", "1500", "1000"),      # 150%
        _row("notarget", "500", "0"),      # no target
    ]
    out = filter_attainment_rows(rows, coverage_band=band)
    assert {r["name"] for r in out} == expected


def test_a_row_with_no_target_is_in_no_band_but_all() -> None:
    """You cannot be under or over a target that does not exist."""
    rows = [_row("notarget", "500", "0")]
    assert filter_attainment_rows(rows, coverage_band="under") == []
    assert len(filter_attainment_rows(rows, coverage_band="all")) == 1


def test_top_n_applies_after_sorting_so_it_means_the_top_of_the_view() -> None:
    rows = [
        _row("small", "100", "1000"),   # 10%
        _row("big", "900", "1000"),     # 90%
        _row("mid", "500", "1000"),     # 50%
    ]
    out = filter_attainment_rows(rows, sort_key="coverage", order="desc", top_n=2)
    assert [r["name"] for r in out] == ["big", "mid"]


def test_money_sort_uses_numeric_order_not_string_order() -> None:
    """'9' > '10' as strings; the cockpit stringifies every Decimal."""
    rows = [_row("a", "0", "10"), _row("b", "0", "9")]
    out = filter_attainment_rows(rows, sort_key="target", order="desc")
    assert [r["name"] for r in out] == ["a", "b"]


def test_name_sort_is_alphabetical() -> None:
    rows = [_row("Zoe", "0", "1"), _row("adam", "0", "1")]
    out = filter_attainment_rows(rows, sort_key="name", order="asc")
    assert [r["name"] for r in out] == ["adam", "Zoe"]


def test_no_target_rows_sort_last_when_ranking_by_attainment() -> None:
    """A missing target must not masquerade as 0% and outrank a real 0%."""
    rows = [_row("notarget", "0", "0"), _row("realzero", "0", "1000")]
    out = filter_attainment_rows(rows, sort_key="coverage", order="desc")
    assert [r["name"] for r in out] == ["realzero", "notarget"]


def test_every_returned_row_carries_its_attainment() -> None:
    out = filter_attainment_rows([_row("A", "250", "1000"), _row("B", "1", "0")])
    assert out[0]["attainment_pct"] == 25.0 or out[1]["attainment_pct"] == 25.0
    assert any(r["attainment_pct"] is None for r in out)


def test_source_rows_are_not_mutated() -> None:
    """The composer hands us the cockpit's own payload; stamping
    attainment onto it in place would leak into whatever else reads it."""
    src = [_row("A", "250", "1000")]
    filter_attainment_rows(src)
    assert "attainment_pct" not in src[0]
