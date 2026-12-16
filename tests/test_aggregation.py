"""Pure contracts for the shared summary assembly (`services/aggregation.py`).

No DB. These pin the laws that make an aggregate trustworthy — currencies kept
apart, totals that span what the cap drops, a citation id that identifies the
record its route opens — because those are exactly the properties a reader
cannot check by looking at the answer.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.services.aggregation import (
    NO_VALUE,
    Bucket,
    SummaryDimension,
    assemble_summary,
    bucket_label,
)

_DIM = SummaryDimension(expr=lambda: None)


def _summary(buckets, **kw):
    kw.setdefault("group_by", "stage")
    kw.setdefault("dimension", _DIM)
    return assemble_summary(buckets, **kw)


class TestCurrencyIsNeverAdded:
    def test_two_currencies_stay_two_numbers(self):
        out = _summary(
            [
                Bucket(key="closing", currency="USD", count=2, value=Decimal("100")),
                Bucket(key="closing", currency="EUR", count=1, value=Decimal("50")),
            ]
        )
        row = out["rows"][0]
        assert row["value_by_currency"] == {"EUR": "50.00", "USD": "100.00"}
        assert row["count"] == 3
        # The reader is TOLD, not left to infer it from two keys.
        assert "fx_note" in out
        assert "NOT converted" in out["fx_note"]

    def test_one_currency_needs_no_warning(self):
        out = _summary(
            [Bucket(key="closing", currency="USD", count=1, value=Decimal("1"))]
        )
        assert "fx_note" not in out

    def test_a_missing_currency_does_not_count_as_a_second_one(self):
        # A lead with no currency inherits its region default at convert time.
        # It is an unset value, not a different currency, so it must not raise
        # an FX warning on a single-currency book.
        out = _summary(
            [
                Bucket(key="new", currency="USD", count=1, value=Decimal("10")),
                Bucket(key="new", currency=None, count=1, value=Decimal("5")),
            ]
        )
        assert set(out["rows"][0]["value_by_currency"]) == {"USD", NO_VALUE}
        assert "fx_note" not in out


class TestTheCapHidesRowsNeverMagnitude:
    """D26 was a cap that silently understated. This one may not."""

    def test_totals_span_the_buckets_the_cap_dropped(self):
        buckets = [
            Bucket(key=f"b{i}", currency="USD", count=10 - i, value=Decimal("100"))
            for i in range(10)
        ]
        out = _summary(buckets, max_buckets=3)
        assert len(out["rows"]) == 3
        assert out["bucket_count"] == 10
        assert out["totals"]["count"] == sum(range(1, 11))
        assert out["totals"]["value_by_currency"] == {"USD": "1000.00"}

    def test_truncation_is_declared_and_names_the_real_total(self):
        buckets = [
            Bucket(key=f"b{i}", currency="USD", count=1, value=Decimal("1"))
            for i in range(5)
        ]
        out = _summary(buckets, max_buckets=2, bucket_noun="accounts")
        assert out["truncated"] is True
        assert "5" in out["note"] and "accounts" in out["note"]

    def test_an_uncapped_summary_declares_nothing(self):
        out = _summary(
            [Bucket(key="a", currency="USD", count=1, value=Decimal("1"))]
        )
        assert "truncated" not in out and "note" not in out

    def test_the_cap_keeps_the_largest(self):
        buckets = [
            Bucket(key="small", currency="USD", count=1, value=Decimal("1")),
            Bucket(key="huge", currency="USD", count=99, value=Decimal("1")),
        ]
        out = _summary(buckets, max_buckets=1)
        assert out["rows"][0]["bucket"] == "huge"


class TestRowOrder:
    def test_a_natural_order_survives_the_size_sort(self):
        # A stage breakdown reads qualifying → closing. Size order decides what
        # survives the cap; it must not decide how the survivors are printed.
        dim = SummaryDimension(
            expr=lambda: None, order=("qualifying", "developing", "closing")
        )
        out = _summary(
            [
                Bucket(key="closing", currency="USD", count=9, value=Decimal("1")),
                Bucket(key="qualifying", currency="USD", count=1, value=Decimal("1")),
                Bucket(key="developing", currency="USD", count=5, value=Decimal("1")),
            ],
            dimension=dim,
        )
        assert [r["bucket"] for r in out["rows"]] == [
            "qualifying",
            "developing",
            "closing",
        ]

    def test_without_a_natural_order_the_biggest_leads(self):
        out = _summary(
            [
                Bucket(key="small", currency="USD", count=1, value=Decimal("1")),
                Bucket(key="big", currency="USD", count=7, value=Decimal("1")),
            ]
        )
        assert [r["bucket"] for r in out["rows"]] == ["big", "small"]


class TestNullBuckets:
    def test_a_null_key_is_a_bucket_not_a_deletion(self):
        out = _summary(
            [Bucket(key=None, currency="USD", count=4, value=Decimal("40"))]
        )
        assert out["rows"][0]["bucket"] == NO_VALUE
        assert out["totals"]["count"] == 4

    def test_a_dimension_names_its_own_absence(self):
        dim = SummaryDimension(expr=lambda: None, null_label="open")
        out = _summary(
            [Bucket(key=None, currency="USD", count=2, value=Decimal("1"))],
            dimension=dim,
        )
        assert out["rows"][0]["bucket"] == "open"


class TestCitations:
    """D28's rule, structurally: a citation's id identifies what it opens."""

    def test_a_record_bucket_cites_its_own_id(self):
        acct = uuid.uuid4()
        dim = SummaryDimension(expr=lambda: None, labels="account", cite_kind="account")
        out = _summary(
            [Bucket(key=acct, currency="USD", count=1, value=Decimal("1"))],
            dimension=dim,
            labels={acct: "Litware Logistics"},
        )
        row = out["rows"][0]
        assert row["bucket"] == "Litware Logistics"
        assert row["bucket_id"] == str(acct)
        assert row["cite"] == f"account:{acct}"

    def test_a_computed_bucket_gets_no_citation(self):
        # "closing" is a query result, not a record. A chip pointing at it
        # would fake a destination.
        out = _summary(
            [Bucket(key="closing", currency="USD", count=1, value=Decimal("1"))]
        )
        assert "cite" not in out["rows"][0]
        assert "bucket_id" not in out["rows"][0]

    def test_an_unnamed_record_falls_back_to_its_id_never_to_a_guess(self):
        acct = uuid.uuid4()
        dim = SummaryDimension(expr=lambda: None, labels="account", cite_kind="account")
        out = _summary(
            [Bucket(key=acct, currency="USD", count=1, value=Decimal("1"))],
            dimension=dim,
        )
        assert out["rows"][0]["bucket"] == str(acct)


class TestWeighted:
    def test_weighted_is_reported_per_currency_and_only_when_asked(self):
        buckets = [
            Bucket(
                key="closing", currency="USD", count=1,
                value=Decimal("100"), weighted=Decimal("50"),
            )
        ]
        out = _summary(buckets, weighted_measure="weighted")
        assert out["rows"][0]["weighted_by_currency"] == {"USD": "50.00"}
        assert out["totals"]["weighted_by_currency"] == {"USD": "50.00"}
        plain = _summary(buckets)
        assert "weighted_by_currency" not in plain["rows"][0]


class TestEmpty:
    def test_an_empty_population_is_an_answer_not_an_error(self):
        out = _summary([])
        assert out["rows"] == []
        assert out["bucket_count"] == 0
        assert out["totals"]["count"] == 0
        assert "truncated" not in out


@pytest.mark.parametrize(
    "key,expected",
    [(None, NO_VALUE), ("USD", "USD"), (7, "7")],
)
def test_bucket_label(key, expected):
    assert bucket_label(key) == expected


def test_a_month_bucket_reads_as_a_month():
    from datetime import datetime

    assert bucket_label(datetime(2026, 3, 1)) == "2026-03"


def test_the_basis_is_stated_on_every_summary():
    # The reader should never have to ask whether a breakdown was a sample.
    out = _summary([Bucket(key="a", currency="USD", count=1, value=Decimal("1"))])
    assert "full population" in out["basis"]
