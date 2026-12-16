"""Export provenance banner shows local + zone + UTC (Core commit 4).

A shared CSV is ambiguous without its zone. The banner renders the generated-at
in the REQUESTER's timezone with the zone label, and keeps the canonical UTC
alongside. Pure unit test — `_header_line` needs no DB/actor state.
"""

from __future__ import annotations

import uuid

from src.services.base import ActorContext
from src.services.export_service import ExportService


def _svc() -> ExportService:
    actor = ActorContext(
        org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="exec",
        region_id=uuid.uuid4(), is_restricted_partner=False,
    )
    return ExportService(session=None, actor=actor)  # _header_line uses neither


def test_header_line_shows_local_zone_and_utc() -> None:
    line = _svc()._header_line("usd", "America/New_York")
    assert "base_currency=USD" in line
    assert "generated=" in line          # localized, human
    assert "EST" in line or "EDT" in line  # the zone is labelled
    assert "timestamp_utc=" in line      # canonical UTC alongside
    assert "+00:00" in line or "Z" in line  # the UTC stamp is offset-explicit


def test_header_line_defaults_to_utc() -> None:
    line = _svc()._header_line("eur")
    assert "base_currency=EUR" in line
    assert "timestamp_utc=" in line
