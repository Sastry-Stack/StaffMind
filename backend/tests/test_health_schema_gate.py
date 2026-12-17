
from __future__ import annotations

import pytest
from httpx import AsyncClient

from src.routers.health import classify_schema

KNOWN = {"0001_base", "0002_mid", "0003_head"}
HEADS = {"0003_head"}


def test_at_head_is_ok() -> None:
    assert classify_schema({"0003_head"}, HEADS, KNOWN) == "ok"


def test_behind_head_blocks() -> None:
    assert classify_schema({"0002_mid"}, HEADS, KNOWN) == "behind"
    assert classify_schema({"0001_base"}, HEADS, KNOWN) == "behind"


def test_never_migrated_is_behind_not_unknown() -> None:
    assert classify_schema(set(), HEADS, KNOWN) == "behind"


def test_ahead_does_not_block() -> None:
    assert classify_schema({"0004_from_a_newer_build"}, HEADS, KNOWN) == "ahead"


def test_unreadable_graph_declines_to_judge() -> None:
    assert classify_schema({"0002_mid"}, set(), set()) == "unknown"
    assert classify_schema({"0002_mid"}, HEADS, set()) == "unknown"


@pytest.mark.asyncio
async def test_readiness_reports_schema_state(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health/readiness")
    assert resp.status_code in (200, 503)
    body = resp.json()
    assert "schema" in body["services"]
    assert body["services"]["schema"] in {"ok", "behind", "ahead", "unknown"}
    if body["services"]["schema"] == "behind":
        assert resp.status_code == 503
        assert "alembic upgrade head" in body["detail"]
