
from __future__ import annotations

from datetime import date

import pytest

from src.core.exceptions import Validation
from src.services.bulk_import_service import _AGREEMENT_ALIASES, _agreement


def test_blank_cells_mean_no_agreement_information() -> None:
    assert _agreement("", "", "", division="staffing") == (None, None, None)
    assert _agreement(None, None, None, division="staffing") == (None, None, None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("MSA in place", "msa_active"),
        ("Previously pursued", "previously_pursued"),
        ("Personal connect", "personal_connect"),
        ("No agreement yet", "none"),
        ("MSA · active", "msa_active"),
        ("msa_active", "msa_active"),
        ("previously_pursued", "previously_pursued"),
        ("personal_connect", "personal_connect"),
        ("none", "none"),
        ("  MSA IN PLACE ", "msa_active"),
    ],
)
def test_the_screens_labels_and_the_stored_codes_both_read(raw, expected) -> None:
    assert _agreement(raw, "", "", division="staffing")[0] == expected


def test_an_unknown_relationship_is_refused_naming_what_is_accepted() -> None:
    with pytest.raises(Validation) as err:
        _agreement("handshake deal", "", "", division="staffing")
    assert "handshake deal" in str(err.value)
    assert "msa_active" in str(err.value)


def test_msa_dates_are_read_as_iso_dates() -> None:
    assert _agreement("MSA in place", "2025-01-15", "2027-01-14", division="staffing") == (
        "msa_active", date(2025, 1, 15), date(2027, 1, 14),
    )


def test_an_excel_date_cell_reads_like_its_iso_text() -> None:
    assert _agreement(
        "MSA in place", "2025-01-15 00:00:00", "", division="staffing",
    )[1] == date(2025, 1, 15)


def test_an_ambiguous_date_is_refused_not_guessed() -> None:
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "03/04/2026", "", division="staffing")
    assert "YYYY-MM-DD" in str(err.value)


@pytest.mark.parametrize("status", ["Personal connect", "Previously pursued", "none", ""])
def test_msa_dates_without_an_msa_are_refused(status) -> None:
    with pytest.raises(Validation) as err:
        _agreement(status, "2025-01-15", "", division="staffing")
    assert "MSA in place" in str(err.value)


def test_an_msa_that_ends_before_it_was_signed_is_refused() -> None:
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "2025-06-01", "2025-01-01", division="staffing")
    assert "before" in str(err.value)


def test_an_msa_may_be_imported_without_its_dates() -> None:
    assert _agreement("MSA in place", "", "", division="staffing") == ("msa_active", None, None)


def test_a_services_import_refuses_agreement_values() -> None:
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "", "", division="services")
    assert "Staffing" in str(err.value)


def test_a_services_import_with_the_columns_left_blank_is_fine() -> None:
    assert _agreement("", "", "", division="services") == (None, None, None)


def test_a_session_with_no_division_is_the_system_view_and_is_not_refused() -> None:
    assert _agreement("MSA in place", "", "", division=None)[0] == "msa_active"


def test_every_agreement_alias_names_a_value_the_schema_accepts() -> None:
    from typing import get_args

    from src.schemas.account import AccountCreate

    annotation = AccountCreate.model_fields["agreement_status"].annotation
    literal = next(a for a in get_args(annotation) if a is not type(None))
    assert set(_AGREEMENT_ALIASES.values()) <= set(get_args(literal))
