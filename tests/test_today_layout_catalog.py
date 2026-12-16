"""The Today board catalogs, and the widths they offer.

These are pure statements about the two catalogs — no DB, no actor. They exist
because the catalog is the SERVER'S answer to three questions the client is not
allowed to answer for itself:

  * which blocks exist on this board,
  * which widths each one reads well at,
  * what width it starts at.

A client that decided any of those could store a width the page cannot render,
and the next person to open the board would meet it.
"""

from __future__ import annotations

import pytest

from src.services.today_layout_service import (
    SERVICES_CATALOG,
    SPANS,
    STAFFING_CATALOG,
    _default_span_of,
    _spans_of,
)

_CATALOGS = {"services": SERVICES_CATALOG, "staffing": STAFFING_CATALOG}


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_every_entry_is_complete_and_unique(name, catalog):
    keys = [w["key"] for w in catalog]
    assert len(keys) == len(set(keys)), f"{name}: duplicate widget key"
    for w in catalog:
        assert w["key"] and w["title"] and w["description"], f"{name}: {w} is missing a field"


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_every_width_offered_is_a_width_that_exists(name, catalog):
    """A typo in `spans` would silently narrow what the sheet offers rather
    than fail — `_spans_of` filters against SPANS — so it is checked here
    instead of being discovered as a missing button."""
    for w in catalog:
        for span in w.get("spans", ()):
            assert span in SPANS, f"{name}/{w['key']}: {span!r} is not a width"


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_a_blocks_default_width_is_one_it_offers(name, catalog):
    """Otherwise a board renders at a width its own Customize sheet refuses to
    show as selected — nothing looks pressed, and pressing anything is a
    change the user did not ask for."""
    for w in catalog:
        assert _default_span_of(w) in _spans_of(w), w["key"]


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_widths_are_ordered_narrow_to_wide(name, catalog):
    """The sheet renders `spans` in order and calls them Narrow/Wide/Full. A
    catalog that listed them out of order would print the buttons backwards."""
    for w in catalog:
        spans = list(_spans_of(w))
        assert spans == sorted(spans, key=SPANS.index), w["key"]


def test_the_services_rail_is_not_resizable():
    """A rail has one column. Every Services widget must therefore offer one
    width, so the sheet renders no width control for them at all — a chooser
    with a single choice is a control that cannot do anything."""
    for w in SERVICES_CATALOG:
        assert _spans_of(w) == ("full",), w["key"]


def test_the_staffing_tables_and_tile_rows_are_never_offered_a_third():
    """The honest half of "resizable".

    These blocks do not READ at a third of the width — a four-column table in
    a 300px column, six KPI tiles in one stack. Offering the width and letting
    the user discover that is a feature doing damage, so the catalog does not
    offer it. The bar lists and the donut are not in this list because they do
    work narrow.
    """
    by_key = {w["key"]: w for w in STAFFING_CATALOG}
    for key in ("my_work", "pipeline_counts", "money"):
        assert "third" not in _spans_of(by_key[key]), key


def test_a_block_that_declares_nothing_is_full_width_and_fixed():
    """The default has to be the SAFE one: a new block added without thinking
    about widths renders full-width and un-resizable, rather than being
    offered at a width nobody checked it at."""
    assert _spans_of({"key": "x"}) == ("full",)
    assert _default_span_of({"key": "x"}) == "full"


def test_an_unknown_declared_width_is_dropped_not_trusted():
    assert _spans_of({"spans": ["half", "third"]}) == ("third",)
    # ...and a block whose every declared width is junk falls back to the safe
    # default rather than ending up with no width at all.
    assert _spans_of({"spans": ["half"]}) == ("full",)


def test_the_staffing_page_fallback_agrees_with_the_catalog():
    """The board's built-in order lives in the page (it is what renders when
    the layout request fails) and the catalog lives here. Two lists, one set
    of keys — and the failure they can have is the quiet kind: a block renamed
    on one side still renders from the server's answer, and only goes missing
    on the day the layout endpoint is down, which is the worst possible day to
    discover it.
    """
    import pathlib
    import re

    page = pathlib.Path("frontend/src/pages/staffing/StaffingToday.tsx").read_text(
        encoding="utf-8"
    )
    block = re.search(r"const BLOCKS = \[(.*?)\] as const;", page, re.S)
    assert block, "BLOCKS literal not found — did the page stop declaring a fallback order?"
    page_keys = set(re.findall(r"key: '([a-z_]+)'", block.group(1)))
    assert page_keys == {w["key"] for w in STAFFING_CATALOG}


def test_a_recruiter_is_never_offered_a_block_their_routes_cannot_serve():
    """The news block reads `/api/v1/research`, which RECRUITER_ROUTE_PREFIXES
    does not open. Offering it would put a block on their board that can only
    say "permission denied" — so it is not offered, while every other Staffing
    role still gets it."""
    from src.core.division import RECRUITER_ROUTE_PREFIXES
    from src.services.today_layout_service import _STAFFING_ROLE_WIDGETS

    assert not any(p.startswith("/api/v1/research") for p in RECRUITER_ROUTE_PREFIXES)
    assert "research_news" not in _STAFFING_ROLE_WIDGETS["recruiter"]
    for role in ("staffing_head", "account_manager", "org_admin", "super_admin"):
        assert "research_news" in _STAFFING_ROLE_WIDGETS[role], role


def test_a_recruiters_board_is_their_work_and_the_leaderboard_only():
    """2026-12-10: "they will just see the positions assigned to them, and a
    leaderboard" - and the route list no longer opens all of /staffing."""
    from src.core.division import RECRUITER_ROUTE_PREFIXES, route_allowed
    from src.services.today_layout_service import _STAFFING_ROLE_WIDGETS

    assert _STAFFING_ROLE_WIDGETS["recruiter"] == ["my_work", "top_positions_won"]
    assert "/api/v1/staffing" not in RECRUITER_ROUTE_PREFIXES
    for path in ("/api/v1/staffing/leads", "/api/v1/staffing/leads/x/discovery",
                 "/api/v1/staffing/summary/leads", "/api/v1/staffing/summary/accounts",
                 "/api/v1/staffing/accounts/snapshot", "/api/v1/staffing/stats/accounts",
                 "/api/v1/staffing/leaderboard", "/api/v1/staffing/ramp/pipeline"):
        assert not route_allowed("staffing", "recruiter", path), path
    for path in ("/api/v1/staffing/requirements", "/api/v1/staffing/requirements/x",
                 "/api/v1/staffing/summary/requirements", "/api/v1/staffing/my-work",
                 "/api/v1/staffing/dashboard"):
        assert route_allowed("staffing", "recruiter", path), path


def test_a_renamed_block_points_at_a_block_that_exists():
    """2026-12-14: "Top by leads closed won" became "Starts leaders". A saved
    board maps the old key to the new one (keeping its slot), so the new key
    must be in the Staffing catalog and the old one must be gone."""
    from src.services.today_layout_service import RENAMED_KEYS

    keys = {w["key"] for w in STAFFING_CATALOG}
    for old, new in RENAMED_KEYS.items():
        assert old not in keys and new in keys
