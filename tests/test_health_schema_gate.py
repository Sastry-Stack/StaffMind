"""Readiness must refuse traffic when the DB is behind this build's migrations.

The failure this guards against, observed on the ACA dev environment
(2026-07-27): an API image built from a branch carrying `0047_user_timezone`
was deployed without running the one-shot `migrate` job. `User.timezone` is a
mapped column, so EVERY `SELECT` on `users` emitted `users.timezone` and
`POST /api/v1/auth/local-login` answered 500 — while the container reported
itself perfectly healthy, because liveness never looks at the schema.

`classify_schema` is pure, so the four states are testable without a database.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from src.routers.health import classify_schema

# A miniature migration graph: base → mid → head.
KNOWN = {"0001_base", "0002_mid", "0003_head"}
HEADS = {"0003_head"}


def test_at_head_is_ok() -> None:
    assert classify_schema({"0003_head"}, HEADS, KNOWN) == "ok"


def test_behind_head_blocks() -> None:
    """The real incident: DB stopped at a revision this build knows, but the
    ORM already references columns added after it."""
    assert classify_schema({"0002_mid"}, HEADS, KNOWN) == "behind"
    assert classify_schema({"0001_base"}, HEADS, KNOWN) == "behind"


def test_never_migrated_is_behind_not_unknown() -> None:
    """An empty alembic_version against a schema-bearing build means no
    migration ever ran — that must block, not be waved through."""
    assert classify_schema(set(), HEADS, KNOWN) == "behind"


def test_ahead_does_not_block() -> None:
    """App rolled back, DB not. Refusing traffic here would turn a rollback
    into an outage, so this is reported but never fatal."""
    assert classify_schema({"0004_from_a_newer_build"}, HEADS, KNOWN) == "ahead"


def test_unreadable_graph_declines_to_judge() -> None:
    """If the migration scripts aren't in the image we cannot judge, and must
    not fail an otherwise-working API (Iron Rule 8)."""
    assert classify_schema({"0002_mid"}, set(), set()) == "unknown"
    assert classify_schema({"0002_mid"}, HEADS, set()) == "unknown"


@pytest.mark.asyncio
async def test_readiness_reports_schema_state(client: AsyncClient) -> None:
    """Readiness carries a `schema` service alongside postgres/redis, and its
    503 names the remedy rather than failing silently."""
    resp = await client.get("/api/v1/health/readiness")
    assert resp.status_code in (200, 503)
    body = resp.json()
    assert "schema" in body["services"]
    assert body["services"]["schema"] in {"ok", "behind", "ahead", "unknown"}
    if body["services"]["schema"] == "behind":
        assert resp.status_code == 503
        assert "alembic upgrade head" in body["detail"]
