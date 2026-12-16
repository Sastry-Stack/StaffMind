"""Closing a requirement early decides the seats nobody judged.

Srikanth, 2026-11-30: "We may suddenly hear that, hey, this project is on
hold. There's no progress and that requirement gets closed, which means all
the positions automatically get closed. We may only close a few, we may not
close all, right? We still consider it as closed won because some requirements
may be closed won."

Before this there was NO way to express it. `status` is derived — open while
any seat is open — so a requirement whose project died sat open forever,
inflating every open-positions count and every "possible monthly profit" card
with seats nobody was working.

The fix closes it the only way a requirement closes: by leaving no open seat.
That keeps `_refresh_status` the single writer of `status`, so the stored
column and the seats can never disagree.

What this file pins:
  * the open seats become LOST, carrying the closure's reason;
  * the WON seats are untouched — the leaderboard does not move, and a
    requirement that filled 4 of 8 is still one that filled 4;
  * the requirement reads closed afterwards;
  * closing twice is refused rather than silently re-deciding seats;
  * a reason is required.
"""

from __future__ import annotations

import pytest

from tests.integration.test_staffing_money_live import (  # noqa: F401
    REQS,
    _decide,
    _h,
    _req,
    api,
    world,
)

pytestmark = pytest.mark.integration


async def _close(api, world, req_id: str, reason: str = "Client put the project on hold"):  # noqa: F811
    return await api.post(f"{REQS}/{req_id}/close", headers=_h(world.am), json={"reason": reason})


@pytest.mark.asyncio
async def test_closing_early_loses_the_open_seats_and_keeps_the_won_ones(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=4, title="Mainframe Developer")
    req = await _decide(api, world, req, 1, "won")

    # The control: still open, because seats 2-4 are.
    assert req["status"] == "open"

    r = await _close(api, world, req["id"])
    assert r.status_code == 200, r.text
    closed = r.json()

    assert closed["status"] == "closed"
    by_seq = {p["seq"]: p for p in closed["positions"]}
    assert by_seq[1]["outcome"] == "won", "a decided seat must survive the closure"
    for seq in (2, 3, 4):
        assert by_seq[seq]["outcome"] == "lost"
        assert by_seq[seq]["outcome_reason"] == "Client put the project on hold"


@pytest.mark.asyncio
async def test_the_win_still_counts_after_an_early_close(api, world) -> None:  # noqa: F811
    """The half Srikanth was explicit about: "we still consider it closed won".

    Won money and won counts are what the leaderboard and every revenue card
    read. If an early close touched them, closing a dead project would quietly
    delete somebody's placement.
    """
    # Priced, or the won-money assertion below has nothing to measure.
    req = await _req(api, world, positions=3, title="Functional Analyst", bill_rate=95, pay_rate=70)
    req = await _decide(api, world, req, 1, "won")
    won_money_before = req["monthly_profit_won"]
    assert won_money_before, "fixture must have priced won money, or this is vacuous"

    closed = (await _close(api, world, req["id"])).json()

    assert closed["monthly_profit_won"] == won_money_before
    assert sum(1 for p in closed["positions"] if p["outcome"] == "won") == 1
    # The seats that will now never be filled stop being counted as possible.
    assert not closed["monthly_profit_open"]


@pytest.mark.asyncio
async def test_closing_an_already_closed_requirement_is_refused(api, world) -> None:  # noqa: F811
    """Not a silent no-op: a second close would re-stamp the reason and the
    decider onto seats somebody had already judged individually."""
    req = await _req(api, world, positions=2, title="QA Lead")
    assert (await _close(api, world, req["id"])).status_code == 200
    again = await _close(api, world, req["id"], reason="again")
    assert again.status_code == 409, again.text


@pytest.mark.asyncio
async def test_a_reason_is_required(api, world) -> None:  # noqa: F811
    """Every seat this decides reads "lost" with no individual judgement
    behind it. The reason is the only record of why."""
    req = await _req(api, world, positions=2, title="Program Manager")
    r = await api.post(f"{REQS}/{req['id']}/close", headers=_h(world.am), json={"reason": "   "})
    assert r.status_code in (400, 422), r.text
    still = await api.get(f"{REQS}/{req['id']}", headers=_h(world.am))
    assert still.json()["status"] == "open", "a refused close must not decide anything"
