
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
    for w in catalog:
        for span in w.get("spans", ()):
            assert span in SPANS, f"{name}/{w['key']}: {span!r} is not a width"


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_a_blocks_default_width_is_one_it_offers(name, catalog):
    for w in catalog:
        assert _default_span_of(w) in _spans_of(w), w["key"]


@pytest.mark.parametrize("name,catalog", _CATALOGS.items())
def test_widths_are_ordered_narrow_to_wide(name, catalog):
    for w in catalog:
        spans = list(_spans_of(w))
        assert spans == sorted(spans, key=SPANS.index), w["key"]


def test_the_services_rail_is_not_resizable():
    for w in SERVICES_CATALOG:
        assert _spans_of(w) == ("full",), w["key"]


def test_the_staffing_tables_and_tile_rows_are_never_offered_a_third():
    by_key = {w["key"]: w for w in STAFFING_CATALOG}
    for key in ("my_work", "pipeline_counts", "money"):
        assert "third" not in _spans_of(by_key[key]), key


def test_a_block_that_declares_nothing_is_full_width_and_fixed():
    assert _spans_of({"key": "x"}) == ("full",)
    assert _default_span_of({"key": "x"}) == "full"


def test_an_unknown_declared_width_is_dropped_not_trusted():
    assert _spans_of({"spans": ["half", "third"]}) == ("third",)
    assert _spans_of({"spans": ["half"]}) == ("full",)


def test_the_staffing_page_fallback_agrees_with_the_catalog():
    import pathlib
    import re

    page = pathlib.Path("../frontend/src/pages/staffing/StaffingToday.tsx").read_text(
        encoding="utf-8"
    )
    block = re.search(r"const BLOCKS = \[(.*?)\] as const;", page, re.S)
    assert block, "BLOCKS literal not found — did the page stop declaring a fallback order?"
    page_keys = set(re.findall(r"key: '([a-z_]+)'", block.group(1)))
    assert page_keys == {w["key"] for w in STAFFING_CATALOG}


def test_a_recruiter_is_never_offered_a_block_their_routes_cannot_serve():
    from src.core.division import RECRUITER_ROUTE_PREFIXES
    from src.services.today_layout_service import _STAFFING_ROLE_WIDGETS

    assert not any(p.startswith("/api/v1/research") for p in RECRUITER_ROUTE_PREFIXES)
    assert "research_news" not in _STAFFING_ROLE_WIDGETS["recruiter"]
    for role in ("staffing_head", "account_manager", "org_admin", "super_admin"):
        assert "research_news" in _STAFFING_ROLE_WIDGETS[role], role


def test_a_recruiters_board_is_their_work_and_the_leaderboard_only():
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
    from src.services.today_layout_service import RENAMED_KEYS

    keys = {w["key"] for w in STAFFING_CATALOG}
    for old, new in RENAMED_KEYS.items():
        assert old not in keys and new in keys
