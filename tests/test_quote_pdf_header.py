"""The proposal's header line and date convention.

Asserted here rather than by parsing a PDF: the formatting IS the decision,
and a rendered PDF is compressed bytes that tell you nothing useful when the
assertion fails.
"""

from __future__ import annotations

from datetime import date, datetime

from src.services.quote_pdf import fmt_date, header_line


def test_dates_read_the_way_people_write_them():
    """ISO is unambiguous but signs nothing; dd/mm vs mm/dd is a coin flip."""
    assert fmt_date(date(2026, 8, 7)) == "August 7, 2026"
    assert fmt_date(date(2026, 12, 31)) == "December 31, 2026"
    # No zero padding, on any platform (%-d is glibc-only, %#d is Windows).
    assert "0" not in fmt_date(date(2026, 8, 7)).split()[1]


def test_a_proposal_is_dated_not_timestamped():
    """The generation minute is an internal detail; on a customer-facing
    document it reads as machine output."""
    line = header_line("OPP-1", 1, datetime(2026, 8, 7, 19, 19))
    assert "August 7, 2026" in line
    assert " at " not in line
    assert "PM" not in line and "AM" not in line


def test_an_evening_timestamp_keeps_its_own_day():
    """The caller converts to the preparer's zone first — 7:19 PM in IST is
    still the 7th, where UTC would say the 6th."""
    assert "August 7, 2026" in header_line("OPP-1", 1, datetime(2026, 8, 7, 19, 19))


def test_the_identifier_leads_and_is_coloured():
    """It is the one thing a reader hunts for weeks later; grey 9.5pt text in a
    row of three facts is not findable."""
    line = header_line("OPP-447907", 1, datetime(2026, 8, 7, 0, 38))

    assert line.startswith('<font color="#1F4E79"><b>OPP-447907</b></font>')
    assert "version 1" in line
    assert "August 7, 2026" in line


def test_a_plain_date_still_renders_without_a_time():
    line = header_line("OPP-1", 2, date(2026, 8, 7))
    assert "August 7, 2026" in line and " at " not in line


def test_the_identifier_is_escaped():
    assert "<b>" in header_line("A&B", 1, date(2026, 1, 1))
    assert "A&amp;B" in header_line("A&B", 1, date(2026, 1, 1))
