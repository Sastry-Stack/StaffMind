"""What an imported CELL is allowed to become.

The mapping rules decide which column feeds which field; these decide what the
value in it means. They are separated because the failure modes differ: a wrong
mapping files data in the wrong place, while a wrong coercion files a WRONG FACT
in the right place - a revenue band nobody chose, a deal with no commercial
model, a headcount of zero.

Every function under test is pure, so this file needs no database.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.services.bulk_import_service import (
    _ENGAGEMENT_ALIASES,
    _REVENUE_BAND_ALIASES,
    _coerce_enum,
    _money,
    _opt,
    _revenue_band,
    _whole,
)


# -- blank vs absent vs junk ------------------------------------------------

@pytest.mark.parametrize("raw", ["", "   ", None, "\t\n"])
def test_a_blank_cell_is_no_value_not_an_empty_string(raw):
    # An empty string reaching a nullable column stores "" - which then reads
    # as "we know this account has no city" rather than "nobody told us".
    assert _opt(raw) is None


def test_a_value_keeps_its_insides_and_loses_its_edges():
    assert _opt("  Acme  Corp  ") == "Acme  Corp"


def test_an_over_long_value_is_not_silently_shortened():
    # `_opt` does not truncate: the length bound lives on the schema, so the
    # row FAILS naming the field. A quietly clipped street address is data
    # loss that nobody is told about.
    long = "x" * 5000
    assert _opt(long) == long


# -- money -----------------------------------------------------------------

@pytest.mark.parametrize(("raw", "expected"), [
    ("150000", Decimal("150000")),
    ("$150,000.00", Decimal("150000.00")),
    ("1,250,000", Decimal("1250000")),
    ("€2,000", Decimal("2000")),
    ("£1,500.50", Decimal("1500.50")),
    ("(2500)", Decimal("-2500")),          # accounting negative
    ("1.2b", Decimal("1200000000.0")),
    ("250M", Decimal("250000000")),
    ("50k", Decimal("50000")),
    ("1b+", Decimal("1000000000")),
])
def test_money_reads_the_shapes_real_exports_use(raw, expected):
    assert _money(raw) == expected


@pytest.mark.parametrize("raw", ["n/a", "TBD", "ask sales", "-", "??"])
def test_unparseable_money_is_no_amount_never_zero(raw):
    # Zero is a FALSE fact: it also trips the stage value-gate, so a deal
    # imported at 0 cannot advance and nobody knows why.
    assert _money(raw) is None


def test_headcount_reads_a_separated_number_and_refuses_a_negative():
    assert _whole("1,200") == 1200
    assert _whole("1200.0") == 1200
    assert _whole("-5") is None      # a negative headcount is not a number we keep
    assert _whole("") is None


# -- revenue band ----------------------------------------------------------

@pytest.mark.parametrize(("raw", "band"), [
    ("Under 50M", "under_50m"),
    ("<50M", "under_50m"),
    ("SMB", "under_50m"),
    ("50M-250M", "from_50m_to_250m"),
    ("Mid-Market", "from_50m_to_250m"),
    ("250M-1B", "from_250m_to_1b"),
    ("Over 1B", "over_1b"),
    ("Enterprise", "over_1b"),
    ("unknown", "unknown"),
])
def test_a_band_label_maps_to_the_enum_the_form_uses(raw, band):
    assert _revenue_band(raw) == band


@pytest.mark.parametrize(("raw", "band"), [
    ("12000000", "under_50m"),
    ("49999999", "under_50m"),
    ("50000000", "from_50m_to_250m"),      # a boundary belongs to the band above
    ("120,000,000", "from_50m_to_250m"),
    ("250000000", "from_250m_to_1b"),
    ("$999,999,999", "from_250m_to_1b"),
    ("1000000000", "over_1b"),
    ("4.2B", "over_1b"),
])
def test_a_plain_revenue_number_lands_in_the_band_it_falls_in(raw, band):
    # Real exports carry the figure, not our bucket names. Refusing them would
    # make the commonest revenue column unimportable.
    assert _revenue_band(raw) == band


def test_a_blank_band_is_no_band_not_unknown():
    # `unknown` is a STATED fact ("we looked, we do not know"). A column nobody
    # filled in has not made that statement.
    assert _revenue_band("") is None
    assert _revenue_band(None) is None


def test_an_unreadable_band_refuses_the_row_and_says_what_is_accepted():
    with pytest.raises(Validation) as err:
        _revenue_band("massive")
    assert "revenue band" in str(err.value)
    assert "over_1b" in str(err.value)


# -- engagement type -------------------------------------------------------

@pytest.mark.parametrize(("raw", "value"), [
    ("T&M", "t_and_m"),
    ("Time and Materials", "t_and_m"),
    ("staff augmentation", "t_and_m"),
    ("Fixed Price", "fixed_bid"),
    ("FFP", "fixed_bid"),
    ("Managed Services", "managed_services"),
    ("AMC", "managed_services"),
    ("retainer", "managed_services"),
    ("Hybrid", "mixed"),
])
def test_commercial_models_map_from_the_words_people_actually_export(raw, value):
    assert _coerce_enum(raw, _ENGAGEMENT_ALIASES, "engagement type") == value


def test_an_unrecognised_model_refuses_rather_than_importing_a_blank():
    # Silently importing no commercial model is the kind of gap someone finds a
    # quarter later, on the deal it mattered on.
    with pytest.raises(Validation) as err:
        _coerce_enum("cost plus", _ENGAGEMENT_ALIASES, "engagement type")
    assert "cost plus" in str(err.value)
    assert "engagement type" in str(err.value)


def test_a_blank_enum_cell_is_not_an_error():
    assert _coerce_enum("", _ENGAGEMENT_ALIASES, "engagement type") is None
    assert _coerce_enum(None, _REVENUE_BAND_ALIASES, "revenue band") is None


def test_enum_labels_are_read_case_and_space_insensitively():
    for raw in ("MANAGED SERVICES", "  managed services  ", "Managed Services"):
        assert _coerce_enum(raw, _ENGAGEMENT_ALIASES, "x") == "managed_services"


# -- every alias table points at a REAL enum member -------------------------

def test_every_band_alias_names_a_band_the_database_accepts():
    from src.models.account import RevenueBand

    members = {b.value for b in RevenueBand}
    assert set(_REVENUE_BAND_ALIASES.values()) <= members


def test_every_engagement_alias_names_a_type_the_database_accepts():
    from src.models.opportunity import EngagementType

    members = {e.value for e in EngagementType}
    assert set(_ENGAGEMENT_ALIASES.values()) <= members
