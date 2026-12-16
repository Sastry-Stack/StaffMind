"""FxRateService — per-org currency conversion cache.

Spec: FR-R-10 multi-currency roll-up.

Caches the daily FX snapshot in the per-org `organizations.settings`
JSONB under key `fx_rates_snapshot`. Stale-tolerant: returns cached
even if today's refresh failed, with a `is_stale` marker on the
response. Phase 4 keeps the schema simple — a dedicated `fx_rates`
table can come in Phase 5 if we need historical lookups.

# SCOPE-EXEMPT: FX rates are org-wide, not region/RP-scoped. Reads are
# open to any actor; writes go through the daily Celery job under the
# delivery_pmo_system actor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from src.core.exceptions import DegradedMode, NotFound, PermissionDenied
from src.core.logging import get_logger
from src.integrations import fx_rates as fx_integ
from src.models.organization import Organization
from src.services.base import TenantScopedService

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CachedFxSnapshot:
    base: str
    on: date
    rates: dict[str, Decimal]
    is_stale: bool
    is_mock: bool


class FxRateService(TenantScopedService):
    SETTINGS_KEY = "fx_rates_snapshot"

    async def _load_org(self) -> Organization:
        org = (await self.session.execute(
            select(Organization).where(Organization.id == self.org_id)
        )).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        return org

    async def current(self) -> CachedFxSnapshot:
        # Per-instance memo: the cockpit's axis conversions call convert()
        # per (amount, currency) pair — each re-SELECTed the organizations
        # row and re-parsed the rates dict. One load per service instance
        # (instances are per-request; a refresh mid-request is not a case).
        cached = getattr(self, "_snapshot_cache", None)
        if cached is not None:
            return cached
        org = await self._load_org()
        raw = (org.settings or {}).get(self.SETTINGS_KEY)
        if not raw:
            raise DegradedMode(
                "No FX snapshot cached yet for this org. "
                "Run the daily refresh."
            )
        snap_date = date.fromisoformat(raw["on"])
        is_stale = (date.today() - snap_date).days > 1
        self._snapshot_cache = CachedFxSnapshot(
            base=raw["base"],
            on=snap_date,
            rates={k: Decimal(v) for k, v in raw["rates"].items()},
            is_stale=is_stale,
            is_mock=bool(raw.get("is_mock", False)),
        )
        return self._snapshot_cache

    async def refresh(self) -> CachedFxSnapshot:
        """Pull fresh rates and cache. Writer-only path."""
        if self.actor.role not in (
            "delivery_pmo_system", "delivery_pmo_user", "exec", "org_admin", "super_admin",
        ):
            raise PermissionDenied("FX refresh requires admin or system actor.")
        snapshot = await fx_integ.fetch_rates()
        org = await self._load_org()
        new_settings = dict(org.settings or {})
        new_settings[self.SETTINGS_KEY] = {
            "base": snapshot.base,
            "on": snapshot.on.isoformat(),
            "rates": {k: str(v) for k, v in snapshot.rates.items()},
            "is_mock": snapshot.is_mock,
        }
        org.settings = new_settings
        flag_modified(org, "settings")
        await self.session.flush()
        await self.write_audit(
            action="fx.snapshot_refreshed",
            entity_type="organizations",
            entity_id=org.id,
            context={"base": snapshot.base, "rate_count": len(snapshot.rates),
                     "is_mock": snapshot.is_mock},
        )
        self._snapshot_cache = CachedFxSnapshot(
            base=snapshot.base, on=snapshot.on,
            rates=snapshot.rates, is_stale=False, is_mock=snapshot.is_mock,
        )
        return self._snapshot_cache

    async def convert(
        self, *, amount: Decimal, from_currency: str, to_currency: str,
    ) -> tuple[Decimal, bool]:
        """Return (converted_amount, is_stale_or_mock_flag)."""
        fc = from_currency.upper()
        tc = to_currency.upper()
        if fc == tc:
            return amount, False
        snap = await self.current()
        if fc not in snap.rates or tc not in snap.rates:
            raise DegradedMode(
                f"FX rate missing for {fc}→{tc} in snapshot {snap.on.isoformat()}.",
            )
        # snap.rates are "1 base = X foreign" in some providers; for
        # OpenExchangeRates with `base=USD`, rates[X] = USD→X. We treat
        # the snapshot as `1 unit of base = rates[X] of X`. Convert via
        # base: amount in fc → in base → in tc.
        amount_in_base = amount / snap.rates[fc]
        amount_in_tc = amount_in_base * snap.rates[tc]
        # Round to 2 dp for currency amounts.
        amount_in_tc = amount_in_tc.quantize(Decimal("0.01"))
        return amount_in_tc, (snap.is_stale or snap.is_mock)
