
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
        assert parse_csv_region(UNASSIGNED_REGION_ID) == [UNASSIGNED_REGION_ID]

    def test_accepts_a_mixed_list(self):
        u = uuid.uuid4()
        out = parse_csv_region(f"{u},{UNASSIGNED_REGION_ID}")
        assert out == [u, UNASSIGNED_REGION_ID]

    def test_rejects_anything_else_loudly(self):
        for bad in ("not-a-uuid", "unassigned-ish", "UNASSIGNED", "null", "none"):
            with pytest.raises(HTTPException) as exc:
                parse_csv_region(bad)
            assert exc.value.status_code == 422

    def test_a_bad_member_of_a_list_still_422s(self):
        with pytest.raises(HTTPException) as exc:
            parse_csv_region(f"{uuid.uuid4()},oops")
        assert exc.value.status_code == 422


class TestTheWideningDidNotLeak:

    def test_parse_csv_uuid_still_rejects_the_sentinel(self):
        with pytest.raises(HTTPException) as exc:
            parse_csv_uuid(UNASSIGNED_REGION_ID, "region_id")
        assert exc.value.status_code == 422

    def test_only_the_opportunities_region_param_uses_the_new_parser(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[1] / "src" / "routers"
        users = {
            f.name
            for f in root.glob("*.py")
            if "parse_csv_region(" in f.read_text(encoding="utf-8")
            and f.name != "_filters.py"
        }
        assert users == {"opportunities.py"}, users
