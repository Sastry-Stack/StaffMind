
from __future__ import annotations

import pytest

from tests.integration.test_staffing_division_live import _h, api, world  # noqa: F401

pytestmark = pytest.mark.integration

LAYOUT = "/api/v1/today/layout"

_STAFFING_KEYS = {
    "my_work",
    "pipeline_counts",
    "money",
    "requirements_by_type",
    "leads_by_status",
    "positions_donut",
    "top_positions_won",
    "top_starts",
    "top_accounts_open",
    "research_news",
    "ae_scorecard",
    "ramp_pipeline",
    "ramp_attention",
}
_SERVICES_KEYS = {"revenue_kpis", "my_tasks", "opportunity_funnel", "lead_funnel"}
_SERVICES_ADMIN_KEYS = _SERVICES_KEYS | {"day0_setup"}


async def _get(api, user, division=None):  # noqa: F811
    r = await api.get(LAYOUT, headers=_h(user, division))
    assert r.status_code == 200, r.text
    return r.json()


async def _put(api, user, widgets, division=None):  # noqa: F811
    r = await api.put(LAYOUT, headers=_h(user, division), json={"widgets": widgets})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_staffing_user_gets_the_staffing_board(api, world) -> None:  # noqa: F811
    out = await _get(api, world.am)
    assert {w["key"] for w in out["widgets"]} == _STAFFING_KEYS
    assert not ({w["key"] for w in out["widgets"]} & _SERVICES_KEYS)
    assert all(w["visible"] for w in out["widgets"])


@pytest.mark.asyncio
async def test_a_services_user_still_gets_the_rail(api, world) -> None:  # noqa: F811
    out = await _get(api, world.user_rep_a1)
    assert {w["key"] for w in out["widgets"]} == _SERVICES_KEYS


@pytest.mark.asyncio
async def test_a_recruiter_may_arrange_their_own_board(api, world) -> None:  # noqa: F811
    out = await _get(api, world.recruiter)
    assert {w["key"] for w in out["widgets"]} == {"my_work", "top_positions_won"}


@pytest.mark.asyncio
async def test_the_queue_beside_it_stays_closed_to_staffing(api, world) -> None:  # noqa: F811
    r = await api.get("/api/v1/today", headers=_h(world.am))
    assert r.status_code == 403, r.text
    r = await api.get("/api/v1/today/kpis?period=quarter", headers=_h(world.am))
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_an_admins_two_boards_do_not_overwrite_each_other(api, world) -> None:  # noqa: F811
    await _put(
        api,
        world.admin,
        [{"key": "my_tasks", "visible": True}, {"key": "lead_funnel", "visible": False}],
        division="services",
    )
    await _put(
        api,
        world.admin,
        [{"key": "positions_donut", "visible": True}, {"key": "money", "visible": False}],
        division="staffing",
    )

    services = await _get(api, world.admin, division="services")
    svc_keys = [w["key"] for w in services["widgets"]]
    assert set(svc_keys) == _SERVICES_ADMIN_KEYS, "the Staffing save must not reach this board"
    assert svc_keys[0] == "my_tasks", "the Services order survived"
    assert {w["key"]: w["visible"] for w in services["widgets"]}["lead_funnel"] is False

    staffing = await _get(api, world.admin, division="staffing")
    st_keys = [w["key"] for w in staffing["widgets"]]
    assert set(st_keys) == _STAFFING_KEYS
    assert st_keys[0] == "positions_donut"
    assert {w["key"]: w["visible"] for w in staffing["widgets"]}["money"] is False


@pytest.mark.asyncio
async def test_a_width_is_saved_and_an_impossible_one_is_corrected(api, world) -> None:  # noqa: F811
    out = await _put(
        api,
        world.am,
        [
            {"key": "positions_donut", "visible": True, "span": "two_thirds"},
            {"key": "my_work", "visible": True, "span": "third"},
            {"key": "money", "visible": True, "span": "nonsense"},
        ],
    )
    by = {w["key"]: w for w in out["widgets"]}
    assert by["positions_donut"]["span"] == "two_thirds"
    assert by["my_work"]["span"] == "full"
    assert by["money"]["span"] == "full"

    again = {w["key"]: w for w in (await _get(api, world.am))["widgets"]}
    assert again["positions_donut"]["span"] == "two_thirds"
    assert again["my_work"]["span"] == "full"


@pytest.mark.asyncio
async def test_each_block_says_which_widths_it_offers(api, world) -> None:  # noqa: F811
    by = {w["key"]: w for w in (await _get(api, world.am))["widgets"]}
    assert by["my_work"]["spans"] == ["two_thirds", "full"]
    assert by["requirements_by_type"]["spans"] == ["third", "two_thirds", "full"]
    assert by["positions_donut"]["spans"] == ["third", "two_thirds"]
    rail = {w["key"]: w for w in (await _get(api, world.user_rep_a1))["widgets"]}
    assert rail["my_tasks"]["spans"] == ["full"]


@pytest.mark.asyncio
async def test_hiding_every_block_is_allowed_and_kept(api, world) -> None:  # noqa: F811
    out = await _put(api, world.am, [{"key": k, "visible": False} for k in sorted(_STAFFING_KEYS)])
    assert all(w["visible"] is False for w in out["widgets"])
    again = await _get(api, world.am)
    assert all(w["visible"] is False for w in again["widgets"])


@pytest.mark.asyncio
async def test_a_key_from_the_other_board_is_dropped(api, world) -> None:  # noqa: F811
    out = await _put(
        api,
        world.am,
        [{"key": "revenue_kpis", "visible": True}, {"key": "my_work", "visible": True}],
    )
    keys = {w["key"] for w in out["widgets"]}
    assert "revenue_kpis" not in keys
    assert keys == _STAFFING_KEYS
