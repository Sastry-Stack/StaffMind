"""The unassigned-region sentinel is legal on exactly ONE param of ONE route.

`region_id=unassigned` selects the deals that carry no region — the majority of
the production book. SQL `IN` can never express that, so it travels as a
sentinel string and becomes `IS NULL` once, in `region_filter_condition`.

The router previously parsed `region_id` with `parse_csv_uuid`, so the Revenue
Attainment breakdown could show a "Global (Unassigned)" row whose drill-through
answered **422**. These tests pin the widening AND its blast radius: every other
consumer of `parse_csv_uuid` must keep rejecting the sentinel.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from src.routers._filters import parse_csv_region, parse_csv_uuid
from src.services.opportunity_service import UNASSIGNED_REGION_ID


class TestParseCsvRegion:
    def test_absent_filter_is_none(self):
        assert parse_csv_region(None) is None
        assert parse_csv_region("") is None
        assert parse_csv_region("  ,  ") is None

    def test_accepts_a_uuid(self):
        u = uuid.uuid4()
        assert parse_csv_region(str(u)) == [u]

    def test_accepts_the_sentinel_verbatim(self):
        # Passed through as a STRING: the translation to IS NULL happens in
        # region_filter_condition, not here. Two places that both "know" what
        # unassigned means is how they drift apart.
        assert parse_csv_region(UNASSIGNED_REGION_ID) == [UNASSIGNED_REGION_ID]

    def test_accepts_a_mixed_list(self):
        # "EMEA or no region" has to be expressible in one filter.
        u = uuid.uuid4()
        out = parse_csv_region(f"{u},{UNASSIGNED_REGION_ID}")
        assert out == [u, UNASSIGNED_REGION_ID]

    def test_rejects_anything_else_loudly(self):
        # A silent empty result would look like "no data in that region".
        for bad in ("not-a-uuid", "unassigned-ish", "UNASSIGNED", "null", "none"):
            with pytest.raises(HTTPException) as exc:
                parse_csv_region(bad)
            assert exc.value.status_code == 422

    def test_a_bad_member_of_a_list_still_422s(self):
        with pytest.raises(HTTPException) as exc:
            parse_csv_region(f"{uuid.uuid4()},oops")
        assert exc.value.status_code == 422


class TestTheWideningDidNotLeak:
    """`parse_csv_uuid` guards region params on Accounts / Contacts / Leads /
    Audit and `account_id` / `owner_user_id` on this same route. None of those
    has an unassigned bucket, so the sentinel must still be a 422 there."""

    def test_parse_csv_uuid_still_rejects_the_sentinel(self):
        with pytest.raises(HTTPException) as exc:
            parse_csv_uuid(UNASSIGNED_REGION_ID, "region_id")
        assert exc.value.status_code == 422

    def test_only_the_opportunities_region_param_uses_the_new_parser(self):
        # A structural sweep: if a second route adopts parse_csv_region, that is
        # a deliberate decision that should update this list, not a silent one.
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[1] / "src" / "routers"
        users = {
            f.name
            for f in root.glob("*.py")
            if "parse_csv_region(" in f.read_text(encoding="utf-8")
            and f.name != "_filters.py"
        }
        assert users == {"opportunities.py"}, users
