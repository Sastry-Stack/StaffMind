
from __future__ import annotations

import pytest

from src.services import staffing_rules as r


def test_positions_are_numbered_within_their_role() -> None:
    seats = [("a1", "A", 1), ("a2", "A", 2), ("b1", "B", 4), ("a3", "A", 3), ("b2", "B", 5)]
    assert r.position_numbers(seats) == {"a1": 1, "a2": 2, "a3": 3, "b1": 1, "b2": 2}
    assert r.position_numbers([("x", "R", 9), ("y", "R", 7)]) == {"y": 1, "x": 2}
    assert r.position_numbers([]) == {}


def test_a_position_is_named_with_its_role() -> None:
    assert r.position_label(2, ".NET Developer") == "Position 2 of .NET Developer"
    assert r.position_label(2, None) == "Position 2"
    assert r.position_label(None, None) == "A position"


def test_a_role_is_open_while_any_seat_is_open() -> None:
    assert r.role_status(["open", "won"]) == "open"
    assert r.role_status(["won", "lost", "lost"]) == "closed"
    assert r.role_status(["won"]) == "closed"


def test_a_role_with_no_seats_reads_open_never_closed() -> None:
    assert r.role_status([]) == "open"


def test_seat_counts_and_fill_rate() -> None:
    c = r.count_seats(["won", "won", "lost", "lost", "open"])
    assert (c.total, c.won, c.lost, c.open) == (5, 2, 2, 1)
    assert c.fill_rate == 0.5


def test_fill_rate_is_unknown_until_something_is_decided() -> None:
    assert r.count_seats(["open", "open"]).fill_rate is None


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        ("new", "working", True),
        ("new", "closed_lost", True),
        ("working", "new", True),
        ("closed_lost", "working", True),
        ("closed_lost", "new", False),
        ("closed_won", "working", False),
        ("new", "closed_won", False),
    ],
)
def test_lead_transitions(current: str, target: str, ok: bool) -> None:
    assert r.can_transition(current, target) is ok


def test_can_transition_speaks_only_the_canonical_vocabulary() -> None:
    assert r.can_transition("disqualified", "working") is False
    assert r.can_transition(r.canonical_lead_status("disqualified"), "working") is True


def test_the_old_words_are_still_accepted_at_the_edge() -> None:
    assert r.canonical_lead_status("converted") == "closed_won"
    assert r.canonical_lead_status("disqualified") == "closed_lost"
    assert r.canonical_lead_status("CLOSED_WON") == "closed_won"
    assert r.canonical_lead_status("nonsense") == "nonsense"


def test_the_stored_enum_did_not_move() -> None:
    assert r.LEAD_STATUS_TO_DB["closed_won"] == "converted"
    assert r.LEAD_STATUS_TO_DB["closed_lost"] == "disqualified"
    assert r.staffing_status("converted") == "closed_won"
    assert r.staffing_status("disqualified") == "closed_lost"


def test_working_maps_onto_the_existing_lead_enum() -> None:
    assert r.LEAD_STATUS_TO_DB["working"] == "engaged"
    assert r.staffing_status("engaged") == "working"
    assert r.staffing_status("attempting_contact") == "working"
    assert r.staffing_status(None) == "new"


def test_leaderboard_ranks_by_won_then_fill_rate_and_shares_ties() -> None:
    rows = [
        r.LeaderRow(
            user_id="a", name="Arjun", role="account_manager", positions_won=1, positions_lost=0
        ),
        r.LeaderRow(user_id="p", name="Priya", role="recruiter", positions_won=3, positions_lost=2),
        r.LeaderRow(user_id="n", name="Neha", role="recruiter", positions_won=3, positions_lost=1),
        r.LeaderRow(user_id="k", name="Kavya", role="staffing_head"),
        r.LeaderRow(user_id="z", name="Zed", role="recruiter"),
    ]
    ranked = r.rank_leaderboard(rows)
    assert [x.name for x in ranked] == ["Neha", "Priya", "Arjun", "Kavya", "Zed"]
    assert [x.rank for x in ranked] == [1, 2, 3, 4, 4]


def test_requirement_input_validation() -> None:
    assert r.validate_requirement_input(title="Dev", staffing_type="full_time", positions=2) == []
    fields = {f for f, _ in r.validate_requirement_input(title=" ", staffing_type="x", positions=0)}
    assert fields == {"title", "staffing_type", "positions"}
    assert r.validate_requirement_input(title="Dev", staffing_type="tm_consulting", positions=101)


def test_agreement_state() -> None:
    from datetime import date

    today = date(2026, 11, 25)
    assert r.agreement_state("msa_active", date(2028, 3, 31), today) == "active"
    assert r.agreement_state("msa_active", date(2027, 1, 31), today) == "expiring"
    assert r.agreement_state("msa_active", date(2026, 11, 1), today) == "expired"
    assert r.agreement_state("msa_active", None, today) == "active"
    assert r.agreement_state("previously_pursued", None, today) == "previously_pursued"
    assert r.agreement_state(None, None, today) == "none"


def test_a_requirement_is_open_while_any_ROLE_is_open() -> None:
    assert r.rollup_status(["closed", "closed", "open"]) == "open"
    assert r.rollup_status(["closed", "closed"]) == "closed"
    assert r.rollup_status(["open"]) == "open"


def test_a_requirement_with_no_roles_reads_open() -> None:
    assert r.rollup_status([]) == "open"


def test_the_two_levels_compose() -> None:
    qa = r.role_status(["won", "won"])
    pm = r.role_status(["won", "open"])
    assert (qa, pm) == ("closed", "open")
    assert r.rollup_status([qa, pm]) == "open"

    pm_done = r.role_status(["won", "won"])
    assert r.rollup_status([qa, pm_done]) == "closed"


def test_closing_a_requirement_early_leaves_it_closed_by_derivation() -> None:
    before = ["won"] * 4 + ["open"] * 4
    assert r.role_status(before) == "open"

    after = ["won" if o == "won" else "lost" for o in before]
    assert r.role_status(after) == "closed"

    assert r.count_seats(after).won == r.count_seats(before).won == 4
    assert r.count_seats(after).open == 0
    assert r.count_seats(after).lost == 4


@pytest.mark.parametrize(
    ("now", "period", "start", "prior"),
    [
        ("2026-12-03T09:00", "week", "2026-11-30T00:00", "2026-11-23T00:00"),
        ("2026-11-30T00:30", "week", "2026-11-30T00:00", "2026-11-23T00:00"),
        ("2026-12-03T09:00", "month", "2026-12-01T00:00", "2026-11-01T00:00"),
        ("2027-01-15T09:00", "month", "2027-01-01T00:00", "2026-12-01T00:00"),
        ("2026-12-03T09:00", "quarter", "2026-10-01T00:00", "2026-07-01T00:00"),
        ("2027-02-10T09:00", "quarter", "2027-01-01T00:00", "2026-10-01T00:00"),
        ("2026-12-03T09:00", "year", "2026-01-01T00:00", "2025-01-01T00:00"),
    ],
)
def test_period_window(now: str, period: str, start: str, prior: str) -> None:
    from datetime import datetime

    got_start, got_prior = r.period_window(datetime.fromisoformat(now), period)
    assert got_start == datetime.fromisoformat(start)
    assert got_prior == datetime.fromisoformat(prior)


def test_all_time_has_nothing_before_it() -> None:
    from datetime import datetime

    assert r.period_window(datetime(2026, 12, 3), "all") == (None, None)


def test_an_unknown_period_is_refused() -> None:
    from datetime import datetime

    with pytest.raises(ValueError):
        r.period_window(datetime(2026, 12, 3), "fortnight")


def test_won_delta_is_a_count_not_a_percentage() -> None:
    row = r.LeaderRow(user_id="u", name="Kavya", role="recruiter")
    row.positions_won, row.positions_won_prior = 5, 0
    assert row.won_delta == 5
    row.positions_won, row.positions_won_prior = 0, 5
    assert row.won_delta == -5
    row.positions_won, row.positions_won_prior = 3, 3
    assert row.won_delta == 0
