"""A Today layout belongs to a user AND a division (0106).

THE DEFECT THIS PINS
--------------------
`today_layouts` held one row per (org, user), which was right while there was
one Today. There are now two boards with DISJOINT widget keys — the Services
cockpit rail (`revenue_kpis`, `lead_funnel`, …) and the Talent Solutions
dashboard (`pipeline_counts`, `top_accounts_open`, …).

An `org_admin` uses both; they switch divisions from the account menu. With one
row per user, both boards read and wrote it, and `_reconcile` drops every key
the current catalog does not offer — so arranging the Staffing board erased the
Services one, and switching back silently rebuilt it from defaults. Not a
crash: a setting that refuses to stay put, which is worse to find.

Also pinned here, because each is a way the feature could ship broken:

  * a Staffing user can REACH the layout route at all (it is deny-by-default),
    but still cannot reach the Services queue beside it;
  * the width a block is saved at survives, and a width the block does not
    offer is corrected rather than stored;
  * hiding every block is allowed — the page says so rather than looking empty.
"""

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
    # Company research (2026-12-02); offered to every Staffing role but a
    # recruiter, whose routes cannot serve it (today_layout_service).
    "research_news",
    # AE ramp & recency (0113) — same rule: not offered to a recruiter.
    "ae_scorecard",
    "ramp_pipeline",
    "ramp_attention",
}
_SERVICES_KEYS = {"revenue_kpis", "my_tasks", "opportunity_funnel", "lead_funnel"}
#: An org_admin is offered one section a rep is not — the day-0 setup card.
#: Spelled out rather than reused, because "the Services board" is not one set:
#: the catalog is role-aware, and a test that blurred the two would pass on a
#: service that ignored the role.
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
    # Not one key from the other board. The two catalogs are disjoint, and a
    # leaked key would render as nothing at all on this page.
    assert not ({w["key"] for w in out["widgets"]} & _SERVICES_KEYS)
    assert all(w["visible"] for w in out["widgets"])


@pytest.mark.asyncio
async def test_a_services_user_still_gets_the_rail(api, world) -> None:  # noqa: F811
    """The control for the test above: the same route, the same code, a
    different answer. Without this, a Staffing-only bug in the catalog switch
    would pass the first test by serving everyone the Staffing board."""
    out = await _get(api, world.user_rep_a1)
    assert {w["key"] for w in out["widgets"]} == _SERVICES_KEYS


@pytest.mark.asyncio
async def test_a_recruiter_may_arrange_their_own_board(api, world) -> None:  # noqa: F811
    """The person this feature is most for. A recruiter lives on this page —
    being unable to move "Your work" would leave them out of it."""
    out = await _get(api, world.recruiter)
    # 2026-12-10: exactly "Your work" and the leaderboard
    # (today_layout_service._RECRUITER_BLOCKS) - the rest is the company's.
    assert {w["key"] for w in out["widgets"]} == {"my_work", "top_positions_won"}


@pytest.mark.asyncio
async def test_the_queue_beside_it_stays_closed_to_staffing(api, world) -> None:  # noqa: F811
    """`/api/v1/today/layout` was opened; `/api/v1/today` was not.

    The route gate is prefix-based, so opening a child could have opened the
    parent — and the parent is the Services queue, which has no Staffing
    meaning. This is the assertion that the opening was as narrow as intended.
    """
    r = await api.get("/api/v1/today", headers=_h(world.am))
    assert r.status_code == 403, r.text
    r = await api.get("/api/v1/today/kpis?period=quarter", headers=_h(world.am))
    assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_an_admins_two_boards_do_not_overwrite_each_other(api, world) -> None:  # noqa: F811
    """THE DEFECT, stated as the thing it broke.

    One admin, both divisions, two arrangements. Before 0106 the second save
    reconciled the first away, because every key of the other board is a key
    this catalog does not offer.
    """
    # Services view: hide the lead funnel, put my_tasks first.
    await _put(
        api,
        world.admin,
        [{"key": "my_tasks", "visible": True}, {"key": "lead_funnel", "visible": False}],
        division="services",
    )
    # Staffing view: hide the money row, put the donut first.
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
    """Width is the server's to decide, not the client's.

    `two_thirds` on the donut is offered, so it persists. `third` on "Your
    work" is NOT — a four-column table in a 300px column — so it comes back as
    that block's own default rather than being stored and rendered later.
    Corrected, not refused: the person whose layout it is did nothing wrong,
    and the same path normalises whatever a hostile client sends.
    """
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

    # And it survives the round trip, which is the whole point of storing it.
    again = {w["key"]: w for w in (await _get(api, world.am))["widgets"]}
    assert again["positions_donut"]["span"] == "two_thirds"
    assert again["my_work"]["span"] == "full"


@pytest.mark.asyncio
async def test_each_block_says_which_widths_it_offers(api, world) -> None:  # noqa: F811
    """The sheet renders a width control only when there is a choice, and it
    renders the choices the SERVER names. A board that sent no `spans` would
    show no control anywhere; one that sent all three everywhere would offer
    widths the blocks do not read at."""
    by = {w["key"]: w for w in (await _get(api, world.am))["widgets"]}
    assert by["my_work"]["spans"] == ["two_thirds", "full"]
    assert by["requirements_by_type"]["spans"] == ["third", "two_thirds", "full"]
    assert by["positions_donut"]["spans"] == ["third", "two_thirds"]
    # A Services rail widget has one column, so it offers one width and the
    # control does not render at all.
    rail = {w["key"]: w for w in (await _get(api, world.user_rep_a1))["widgets"]}
    assert rail["my_tasks"]["spans"] == ["full"]


@pytest.mark.asyncio
async def test_hiding_every_block_is_allowed_and_kept(api, world) -> None:  # noqa: F811
    """A person may empty their own board. The server must not quietly
    re-show a block to save them from it — the page says what happened and
    offers the way back, which is a thing the UI can do and a reconciler
    cannot."""
    out = await _put(api, world.am, [{"key": k, "visible": False} for k in sorted(_STAFFING_KEYS)])
    assert all(w["visible"] is False for w in out["widgets"])
    again = await _get(api, world.am)
    assert all(w["visible"] is False for w in again["widgets"])


@pytest.mark.asyncio
async def test_a_key_from_the_other_board_is_dropped(api, world) -> None:  # noqa: F811
    """The reconciler is what keeps the two catalogs apart, and it is the same
    code that drops a retired widget. A Staffing user posting a Services key
    gets it dropped, not stored to confuse their next read."""
    out = await _put(
        api,
        world.am,
        [{"key": "revenue_kpis", "visible": True}, {"key": "my_work", "visible": True}],
    )
    keys = {w["key"] for w in out["widgets"]}
    assert "revenue_kpis" not in keys
    assert keys == _STAFFING_KEYS
