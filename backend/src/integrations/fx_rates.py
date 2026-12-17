
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class FxRateSnapshot:
    base: str
    on: date
    rates: dict[str, Decimal]
    is_mock: bool


_MOCK_RATES_USD = {
    "USD": Decimal("1.0000"),
    "EUR": Decimal("0.9259"),
    "AUD": Decimal("1.5385"),
    "INR": Decimal("83.3333"),
    "AED": Decimal("3.6725"),
    "GBP": Decimal("0.7937"),
}


async def fetch_rates(*, base: str | None = None) -> FxRateSnapshot:
    cfg = get_settings()
    base_ccy = (base or cfg.FX_BASE_CURRENCY).upper()
    today = date.today()

    if cfg.FX_DEV_MOCK or cfg.FX_PROVIDER == "mock":
        log.info("fx.fetch.mock", base=base_ccy)
        return FxRateSnapshot(
            base=base_ccy, on=today,
            rates=dict(_MOCK_RATES_USD),
            is_mock=True,
        )
    if not cfg.FX_API_KEY:
        raise DegradedMode("FX provider not configured.")
    if cfg.FX_PROVIDER == "openexchangerates":
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    "https://openexchangerates.org/api/latest.json",
                    params={"app_id": cfg.FX_API_KEY, "base": base_ccy},
                )
        except httpx.HTTPError as exc:
            raise DegradedMode(f"FX fetch failed: {exc}") from exc
        if resp.status_code != 200:
            raise DegradedMode(
                f"FX returned {resp.status_code}",
                details={"body": resp.text[:300]},
            )
        data = resp.json()
        return FxRateSnapshot(
            base=base_ccy, on=today,
            rates={k: Decimal(str(v)) for k, v in data.get("rates", {}).items()},
            is_mock=False,
        )
    raise DegradedMode(f"Unknown FX_PROVIDER: {cfg.FX_PROVIDER!r}")
