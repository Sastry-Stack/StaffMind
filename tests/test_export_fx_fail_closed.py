"""Export multi-currency rollup — FX math fails CLOSED, never open-to-zero.

Leadership-math audit finding #1 (2026-07-21): `_gather_mc_rollup` swallowed
ANY per-deal conversion error with a bare `except Exception` and substituted
Decimal("0") — a leadership-facing CSV TOTAL silently understated reality.
That contradicts the F-05 fail-closed doctrine (revenue_guards.py) and the
already-fixed pattern in /reports/multi-currency-rollup, where a missing rate
propagates as DegradedMode and only a missing SNAPSHOT yields an honest
"fx-snapshot-unavailable" note payload.

These tests lock the corrected contract:
  1. a missing per-deal rate PROPAGATES (the export fails loudly),
  2. a missing snapshot returns the honest note payload (no fabricated total),
  3. unexpected programming errors are never swallowed.
"""

from __future__ import annotations

import asyncio
import uuid as _uuid
from datetime import date as _date
from decimal import Decimal as _D
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.exceptions import DegradedMode


def _mk_actor(role: str = "sales_manager"):
    from src.services.base import ActorContext

    return ActorContext(
        org_id=_uuid.uuid4(),
        user_id=_uuid.uuid4(),
        role=role,
        region_id=_uuid.uuid4(),
        is_restricted_partner=False,
    )


def _opp(amount: str | None, ccy: str) -> MagicMock:
    o = MagicMock()
    o.tcv_amount = _D(amount) if amount is not None else None
    o.tcv_currency = ccy
    return o


def _wire(monkeypatch, opps, fx):
    """Patch the two collaborators ExportService builds internally."""
    from src.services import export_service as mod

    opp_svc = MagicMock()
    opp_svc.list = AsyncMock(return_value=(opps, len(opps)))
    monkeypatch.setattr(mod, "OpportunityService", MagicMock(return_value=opp_svc))
    monkeypatch.setattr(mod, "FxRateService", MagicMock(return_value=fx))
    return mod.ExportService(MagicMock(), _mk_actor())


def test_missing_per_deal_rate_fails_closed(monkeypatch) -> None:
    """A deal whose currency has no rate must FAIL the export (DegradedMode
    propagates) — never contribute a silent zero to the TOTAL."""
    snap = MagicMock(on=_date(2026, 7, 21), is_stale=False, is_mock=False)
    fx = MagicMock()
    fx.current = AsyncMock(return_value=snap)

    async def _convert(*, amount, from_currency, to_currency):
        if from_currency == "EUR":
            raise DegradedMode("No FX rate for EUR in today's snapshot.")
        return amount, False

    fx.convert = AsyncMock(side_effect=_convert)
    svc = _wire(monkeypatch, [_opp("100", "USD"), _opp("50", "EUR")], fx)

    with pytest.raises(DegradedMode):
        asyncio.run(svc._gather_mc_rollup("USD"))


def test_missing_snapshot_returns_honest_note_payload(monkeypatch) -> None:
    """No snapshot at all → the honest degraded payload (note names the
    reason; no fabricated per-currency rows)."""
    fx = MagicMock()
    fx.current = AsyncMock(side_effect=DegradedMode("No FX snapshot cached."))
    svc = _wire(monkeypatch, [_opp("100", "USD")], fx)

    rows, headers = asyncio.run(svc._gather_mc_rollup("USD"))
    assert "note" in headers
    assert rows[0]["note"] == "fx-snapshot-unavailable"
    assert rows[0]["cumulative"] == "0"  # explicitly flagged, not a real sum


def test_unexpected_errors_are_never_swallowed(monkeypatch) -> None:
    """A programming error (not DegradedMode) must propagate — the old bare
    `except Exception` hid real bugs behind an empty payload."""
    fx = MagicMock()
    fx.current = AsyncMock(side_effect=TypeError("boom — a real bug"))
    svc = _wire(monkeypatch, [_opp("100", "USD")], fx)

    with pytest.raises(TypeError):
        asyncio.run(svc._gather_mc_rollup("USD"))


def test_source_has_no_bare_except_in_mc_rollup() -> None:
    """Tripwire: the fail-open pattern must not return to _gather_mc_rollup."""
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    src = (repo / "src" / "services" / "export_service.py").read_text(
        encoding="utf-8"
    )
    seg = src.split("async def _gather_mc_rollup", 1)[1].split("async def", 1)[0]
    assert "except Exception" not in seg, (
        "F-05: _gather_mc_rollup must catch DegradedMode only — a bare "
        "except zeroes real deals into a leadership-facing CSV total."
    )
    assert 'converted = Decimal("0")' not in seg, (
        "F-05: never substitute 0 for a failed conversion."
    )
