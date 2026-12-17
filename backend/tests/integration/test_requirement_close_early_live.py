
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
    req = await _req(api, world, positions=3, title="Functional Analyst", bill_rate=95, pay_rate=70)
    req = await _decide(api, world, req, 1, "won")
    won_money_before = req["monthly_profit_won"]
    assert won_money_before, "fixture must have priced won money, or this is vacuous"

    closed = (await _close(api, world, req["id"])).json()

    assert closed["monthly_profit_won"] == won_money_before
    assert sum(1 for p in closed["positions"] if p["outcome"] == "won") == 1
    assert not closed["monthly_profit_open"]


@pytest.mark.asyncio
async def test_closing_an_already_closed_requirement_is_refused(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="QA Lead")
    assert (await _close(api, world, req["id"])).status_code == 200
    again = await _close(api, world, req["id"], reason="again")
    assert again.status_code == 409, again.text


@pytest.mark.asyncio
async def test_a_reason_is_required(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="Program Manager")
    r = await api.post(f"{REQS}/{req['id']}/close", headers=_h(world.am), json={"reason": "   "})
    assert r.status_code in (400, 422), r.text
    still = await api.get(f"{REQS}/{req['id']}", headers=_h(world.am))
    assert still.json()["status"] == "open", "a refused close must not decide anything"
