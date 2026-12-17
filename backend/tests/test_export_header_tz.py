
from __future__ import annotations

import uuid

from src.services.base import ActorContext
from src.services.export_service import ExportService


def _svc() -> ExportService:
    actor = ActorContext(
        org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="exec",
        region_id=uuid.uuid4(), is_restricted_partner=False,
    )
    return ExportService(session=None, actor=actor)


def test_header_line_shows_local_zone_and_utc() -> None:
    line = _svc()._header_line("usd", "America/New_York")
    assert "base_currency=USD" in line
    assert "generated=" in line
    assert "EST" in line or "EDT" in line
    assert "timestamp_utc=" in line
    assert "+00:00" in line or "Z" in line


def test_header_line_defaults_to_utc() -> None:
    line = _svc()._header_line("eur")
    assert "base_currency=EUR" in line
    assert "timestamp_utc=" in line
