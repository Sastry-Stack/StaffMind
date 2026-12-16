"""What an imported Staffing AGREEMENT cell is allowed to become.

The Staffing account form carries Relationship (MSA in place / previously
pursued / personal connect / none) plus the MSA signed and end dates, and the
account importer used to offer none of the three — so every imported Staffing
account arrived as "No agreement yet" and had to be fixed by hand, one at a
time. `_agreement` is the ONE parser the preview and the commit both call, so
the preview cannot promise a row the commit then refuses.

The refusals mirror the form rather than inventing stricter ones: the form only
shows the dates under "MSA in place" and refuses an MSA that ends before it was
signed. A file that states dates under any other relationship is asserting
something the record cannot hold, so the row is refused and says why — never
silently stripped, which would discard a fact the file stated.

Every function under test is pure, so this file needs no database.
"""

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
        # The labels the Staffing screens show.
        ("MSA in place", "msa_active"),
        ("Previously pursued", "previously_pursued"),
        ("Personal connect", "personal_connect"),
        ("No agreement yet", "none"),
        # The pill on the accounts list.
        ("MSA · active", "msa_active"),
        # The stored codes — what the Staffing accounts EXPORT writes, so an
        # exported file imports back unchanged.
        ("msa_active", "msa_active"),
        ("previously_pursued", "previously_pursued"),
        ("personal_connect", "personal_connect"),
        ("none", "none"),
        # Case and padding never matter.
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
    # openpyxl hands a date cell over as a datetime; the reader stringifies it.
    assert _agreement(
        "MSA in place", "2025-01-15 00:00:00", "", division="staffing",
    )[1] == date(2025, 1, 15)


def test_an_ambiguous_date_is_refused_not_guessed() -> None:
    # 03/04/2026 is April 3rd to half the world and March 4th to the other.
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "03/04/2026", "", division="staffing")
    assert "YYYY-MM-DD" in str(err.value)


@pytest.mark.parametrize("status", ["Personal connect", "Previously pursued", "none", ""])
def test_msa_dates_without_an_msa_are_refused(status) -> None:
    # The form only shows the dates under "MSA in place". A file that states a
    # signing date for a personal connection is asserting something the record
    # cannot hold.
    with pytest.raises(Validation) as err:
        _agreement(status, "2025-01-15", "", division="staffing")
    assert "MSA in place" in str(err.value)


def test_an_msa_that_ends_before_it_was_signed_is_refused() -> None:
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "2025-06-01", "2025-01-01", division="staffing")
    assert "before" in str(err.value)


def test_an_msa_may_be_imported_without_its_dates() -> None:
    # The form allows it too: an MSA nobody has the paperwork for yet.
    assert _agreement("MSA in place", "", "", division="staffing") == ("msa_active", None, None)


def test_a_services_import_refuses_agreement_values() -> None:
    # Agreement is a Staffing field ("NULL on a Services account" — schemas/
    # account.py). A Services file that carries one is refused, saying so,
    # rather than quietly writing Staffing data onto a Services account.
    with pytest.raises(Validation) as err:
        _agreement("MSA in place", "", "", division="services")
    assert "Staffing" in str(err.value)


def test_a_services_import_with_the_columns_left_blank_is_fine() -> None:
    assert _agreement("", "", "", division="services") == (None, None, None)


def test_a_session_with_no_division_is_the_system_view_and_is_not_refused() -> None:
    # Celery, seeds and direct-service callers carry no division (core/
    # division.py): unfiltered, the system actor's view.
    assert _agreement("MSA in place", "", "", division=None)[0] == "msa_active"


def test_every_agreement_alias_names_a_value_the_schema_accepts() -> None:
    from typing import get_args

    from src.schemas.account import AccountCreate

    annotation = AccountCreate.model_fields["agreement_status"].annotation
    literal = next(a for a in get_args(annotation) if a is not type(None))
    assert set(_AGREEMENT_ALIASES.values()) <= set(get_args(literal))
