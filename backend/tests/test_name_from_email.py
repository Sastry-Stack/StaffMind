
from __future__ import annotations

import pytest

from src.services.dynamics_migration import name_from_email


def test_the_case_the_org_asked_for():
    assert name_from_email("mark.solterbeck@tcatelizabethton.edu") == ("Mark", "Solterbeck")


@pytest.mark.parametrize("email,expected", [
    ("jane_doe@x.com", ("Jane", "Doe")),
    ("jane-doe@x.com", ("Jane", "Doe")),
    ("jane.doe+staffmind@x.com", ("Jane", "Doe")),
    ("MARK.SOLTERBECK@X.COM", ("Mark", "Solterbeck")),
])
def test_separators_and_case(email, expected):
    assert name_from_email(email) == expected


def test_one_token_leaves_the_surname_empty_rather_than_inventing_one():
    assert name_from_email("msoliman@central.uh.edu") == ("Msoliman", "")


def test_three_tokens_keep_the_family_name_together():
    assert name_from_email("mary.jane.watson@x.com") == ("Mary", "Jane Watson")


def test_trailing_digits_are_dropped_as_collision_noise():
    assert name_from_email("chethanp.2015@gmail.com") == ("Chethanp", "")


@pytest.mark.parametrize("email", [
    "info@botsin.com", "postmaster@brinksinc.com", "no-reply@x.com",
    "sales@x.com", "hr@x.com", "support@x.com",
])
def test_role_addresses_are_not_people(email):
    assert name_from_email(email) is None


@pytest.mark.parametrize("email", ["", "@nope.com", "   ", "123@x.com", "..@x.com"])
def test_nothing_usable_returns_none(email):
    assert name_from_email(email) is None


def test_it_never_returns_a_blank_first_name():
    for email in [
        "a@b.com", "x.y@b.com", "_leading@b.com", "-dash@b.com",
        "mark..solterbeck@b.com", "9lives.cat@b.com",
    ]:
        out = name_from_email(email)
        if out is not None:
            assert out[0], f"{email!r} produced a blank first name"
