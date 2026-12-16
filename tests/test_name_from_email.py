"""A contact's name derived from its email local-part.

Org instruction 2026-08-20: "mark.solterbeck@tcatelizabethton.edu → use
mark.solterbeck as contact name". The importer used to store "Unknown Contact"
for a nameless row, which is worse than useless: forty identical entries that
nobody can search, call, or tell apart.

These tests pin the judgement calls, not just the happy path — each case below
is a decision someone could reasonably reverse, so it is written down.
"""

from __future__ import annotations

import pytest

from src.services.dynamics_migration import name_from_email


def test_the_case_the_org_asked_for():
    assert name_from_email("mark.solterbeck@tcatelizabethton.edu") == ("Mark", "Solterbeck")


@pytest.mark.parametrize("email,expected", [
    ("jane_doe@x.com", ("Jane", "Doe")),          # underscore separator
    ("jane-doe@x.com", ("Jane", "Doe")),          # hyphen
    ("jane.doe+staffmind@x.com", ("Jane", "Doe")),      # +tag is not part of a name
    ("MARK.SOLTERBECK@X.COM", ("Mark", "Solterbeck")),  # shouting is not a name
])
def test_separators_and_case(email, expected):
    assert name_from_email(email) == expected


def test_one_token_leaves_the_surname_empty_rather_than_inventing_one():
    """`msoliman` is a name we can show; splitting it into "M Soliman" would be
    a guess, and "Msoliman Contact" a fabrication."""
    assert name_from_email("msoliman@central.uh.edu") == ("Msoliman", "")


def test_three_tokens_keep_the_family_name_together():
    assert name_from_email("mary.jane.watson@x.com") == ("Mary", "Jane Watson")


def test_trailing_digits_are_dropped_as_collision_noise():
    """`chethanp.2015@gmail.com` — the 2015 is address-collision noise, not a
    surname. A contact called "Chethanp 2015" is worse than one with no
    surname."""
    assert name_from_email("chethanp.2015@gmail.com") == ("Chethanp", "")


@pytest.mark.parametrize("email", [
    "info@botsin.com", "postmaster@brinksinc.com", "no-reply@x.com",
    "sales@x.com", "hr@x.com", "support@x.com",
])
def test_role_addresses_are_not_people(email):
    """A mailbox is not a human. Naming a contact "Postmaster" pollutes the book
    with entries nobody can ring, so the caller keeps its own fallback."""
    assert name_from_email(email) is None


@pytest.mark.parametrize("email", ["", "@nope.com", "   ", "123@x.com", "..@x.com"])
def test_nothing_usable_returns_none(email):
    assert name_from_email(email) is None


def test_it_never_returns_a_blank_first_name():
    """The contract the importer relies on: if a tuple comes back, the first
    element is usable as a first name. Otherwise it would store an empty name
    and the row would render as a blank line."""
    for email in [
        "a@b.com", "x.y@b.com", "_leading@b.com", "-dash@b.com",
        "mark..solterbeck@b.com", "9lives.cat@b.com",
    ]:
        out = name_from_email(email)
        if out is not None:
            assert out[0], f"{email!r} produced a blank first name"
