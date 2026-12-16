"""Use this on a Talent Solutions account: only what its screens show.

2026-12-04, at the org's request: a Staffing account has no staff, revenue or
ownership field on any screen, so research may not copy those onto it. It may
copy Industry, Website, Headquarters as CITY + STATE (nothing else), and the
company's Phone — and never replaces a value the user typed without asking
(that half is pinned live in test_research_staffing_only_live.py).
Services is untouched: same six fields as before.
"""

from __future__ import annotations

import pytest

from src.services import research_rules as r


def test_staffing_accounts_offer_only_the_fields_their_screens_show() -> None:
    assert r.use_this_fields("accounts", "staffing") == {"industry", "headquarters", "website", "phone"}
    for hidden in ("staff", "revenue", "ownership"):
        assert hidden not in r.use_this_fields("accounts", "staffing")


def test_services_accounts_are_unchanged() -> None:
    assert r.use_this_fields("accounts", "services") == r.USE_THIS_FIELDS["accounts"] == {
        "industry", "staff", "revenue", "headquarters", "website", "ownership",
    }
    assert [f for f, _ in r.ABOUT_COMPANY_ROWS].count("phone") == 0


def test_the_staffing_brief_has_a_phone_row_after_headquarters() -> None:
    fields = [f for f, _ in r.STAFFING_ABOUT_COMPANY_ROWS]
    assert fields[fields.index("headquarters") + 1] == "phone"


@pytest.mark.parametrize(("text", "expected"), [
    ("Woodland Hills, CA", ("Woodland Hills", "CA")),
    ("Armonk, New York, USA", ("Armonk", "New York")),
    ("Dallas, TX 75201", ("Dallas", "TX")),
    ("Dallas, Texas, United States", ("Dallas", "Texas")),
    ("Hyderabad, Telangana", ("Hyderabad", "Telangana")),
    ("Bengaluru, Karnataka, India", ("Bengaluru", "Karnataka")),
    ("Bengaluru", ("Bengaluru", None)),
    ("100 Main Street, CA", (None, "CA")),
])
def test_headquarters_reads_as_city_and_state(text, expected) -> None:
    assert r.split_headquarters(text) == expected


@pytest.mark.parametrize("text", [
    "1 Grand Canal Square, Grand Canal Harbour, Dublin 2, Ireland",
    "Ireland",
    "",
    None,
])
def test_a_headquarters_that_is_not_a_city_and_state_is_not_guessed(text) -> None:
    assert r.split_headquarters(text) is None


def test_a_phone_is_kept_only_when_its_quote_prints_it() -> None:
    quote = "Call our main office at +1 (818) 555-0142, Monday to Friday."
    assert r.phone_in_quote("+1 818-555-0142", quote)
    assert not r.phone_in_quote("+1 818-555-9999", quote)  # not what the page says
    assert not r.phone_in_quote("555-01", "Call 555-01")  # too short to dial


def test_the_phone_fact_is_admitted_only_with_its_digits_in_the_quote() -> None:
    from datetime import UTC, datetime

    from src.integrations.research_sources import SourcePage

    page = SourcePage(
        url="https://medtekss.com/contact", domain="medtekss.com", title="Contact us",
        text="Call +1 (818) 555-0142.", published_at=None,
        retrieved_at=datetime.now(UTC), service="exa",
    )
    pages = {page.url: page}
    base = {"field": "phone", "source_url": page.url, "published_at": None}
    kept = r.admit_fact({**base, "value": "+1 818-555-0142", "quote": "Call +1 (818) 555-0142."},
                        pages, allowed_fields=r.COMPANY_FIELDS)
    assert kept is not None and kept.field == "phone"
    dropped = r.admit_fact({**base, "value": "+1 818-555-7777", "quote": "Call +1 (818) 555-0142."},
                           pages, allowed_fields=r.COMPANY_FIELDS)
    assert dropped is None


def test_a_staffing_hq_that_cannot_be_split_offers_no_use_this() -> None:
    from datetime import date

    fact = r.FactView(
        id=None, field="headquarters",
        value="1 Grand Canal Square, Grand Canal Harbour, Dublin 2, Ireland",
        value_number=None,
        source=r.SourceView(title="t", url="https://x", quote="q", published_at=date.today(),
                            service="exa", date_basis="published"),
        run_id=None,
    )
    rows = r.record_rows(
        "accounts", {"headquarters": None}, {}, {"headquarters": fact},
        writable=r.use_this_fields("accounts", "staffing"),
        rows_spec=r.STAFFING_ABOUT_COMPANY_ROWS, hq_as_city_state=True,
    )
    hq = next(x for x in rows if x.field == "headquarters")
    assert hq.use_this is False
