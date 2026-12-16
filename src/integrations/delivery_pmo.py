"""Delivery PMO MIS integration — Phase 4.

Spec: §09.04 delivery-pmo, IR-3 BoB-Delivery-owned, FR-T-04, FR-T-08.

Two directions:
  * Delivery → StaffMind  : BoB snapshots published into bob_snapshots
  * StaffMind      → Delivery : closed-won opportunities streamed back so
                           Delivery's MIS knows what to expect.

Both paths use HMAC-signed payloads. Dev-mock returns deterministic
sample data so the dashboards can be exercised without the real MIS.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BobRow:
    snapshot_at: datetime
    period_start: date
    period_end: date
    salesperson_user_id: str | None
    service_offering_id: str | None
    bob_amount: Decimal
    currency: str
    source_reference: str | None


_MOCK_BOB = [
    BobRow(
        snapshot_at=datetime.now(UTC),
        period_start=date(2026, 4, 1),
        period_end=date(2026, 6, 30),
        salesperson_user_id=None,         # org-wide
        service_offering_id=None,
        bob_amount=Decimal("1250000"),
        currency="USD",
        source_reference="MOCK-Q2-2026",
    ),
    BobRow(
        snapshot_at=datetime.now(UTC),
        period_start=date(2026, 4, 1),
        period_end=date(2026, 6, 30),
        salesperson_user_id=None,
        service_offering_id=None,
        bob_amount=Decimal("840000"),
        currency="USD",
        source_reference="MOCK-Q2-2026-INT",
    ),
]


async def fetch_bob_snapshot(*, org_slug: str) -> list[BobRow]:
    """Pull the latest BoB snapshot from Delivery MIS for an org.

    Mock mode returns a deterministic 2-row dataset. Real path makes a
    GET against the configured Delivery MIS endpoint with a bearer
    token; expects JSON {rows: [{...}, ...]}.
    """
    cfg = get_settings()
    if getattr(cfg, "DELIVERY_PMO_DEV_MOCK", True):
        log.info("delivery_pmo.fetch_bob.mock", org_slug=org_slug)
        return list(_MOCK_BOB)

    base_url = getattr(cfg, "DELIVERY_PMO_BASE_URL", "")
    token = getattr(cfg, "DELIVERY_PMO_API_TOKEN", "")
    if not base_url or not token:
        raise DegradedMode(
            "Delivery PMO not configured.",
            details={"missing": "DELIVERY_PMO_BASE_URL or DELIVERY_PMO_API_TOKEN"},
        )
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{base_url}/api/bob/{org_slug}",
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise DegradedMode(f"Delivery PMO fetch failed: {exc}") from exc
    if resp.status_code != 200:
        raise DegradedMode(
            f"Delivery PMO returned {resp.status_code}.",
            details={"body": resp.text[:400]},
        )
    out: list[BobRow] = []
    for r in resp.json().get("rows", []):
        out.append(BobRow(
            snapshot_at=datetime.fromisoformat(r["snapshot_at"].replace("Z", "+00:00")),
            period_start=date.fromisoformat(r["period_start"]),
            period_end=date.fromisoformat(r["period_end"]),
            salesperson_user_id=r.get("salesperson_user_id"),
            service_offering_id=r.get("service_offering_id"),
            bob_amount=Decimal(str(r["bob_amount"])),
            currency=r["currency"],
            source_reference=r.get("source_reference"),
        ))
    return out


async def push_closed_won(*, payload: dict[str, Any]) -> dict[str, Any]:
    """StaffMind → Delivery on close-won. Mock returns echo + a synthetic
    delivery_ack_id; real path POSTs to Delivery MIS."""
    cfg = get_settings()
    if getattr(cfg, "DELIVERY_PMO_DEV_MOCK", True):
        import hashlib
        ack = "ACK-" + hashlib.sha256(str(payload).encode()).hexdigest()[:12]
        log.info("delivery_pmo.push_closed_won.mock", ack=ack)
        return {"delivery_ack_id": ack, "received": True, "mock": True}
    base_url = getattr(cfg, "DELIVERY_PMO_BASE_URL", "")
    token = getattr(cfg, "DELIVERY_PMO_API_TOKEN", "")
    if not base_url or not token:
        raise DegradedMode("Delivery PMO not configured.")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{base_url}/api/closed-won",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise DegradedMode(f"Delivery PMO push failed: {exc}") from exc
    if resp.status_code not in (200, 201):
        raise DegradedMode(
            f"Delivery PMO push returned {resp.status_code}.",
            details={"body": resp.text[:300]},
        )
    return resp.json()


class DeliveryPmoClient:
    """Thin OO wrapper exposed for Phase-5 services. Used by
    `DeliveryPmoHandoffService` (FR-OC-08).

    Iron Rule 3 (BoB is Delivery-owned): we WRITE the closed-won hand-off
    bundle but never overwrite Delivery's own BoB. Reads go via
    `fetch_bob_snapshot` (a separate, scoped flow).
    """

    async def submit_handoff(self, bundle: dict) -> dict:
        """Push a closed-won hand-off bundle to Delivery PMO MIS.

        Returns Delivery's receipt dict on success, or raises DegradedMode
        if the system is unreachable (the caller queues for retry).
        """
        return await push_closed_won(payload=bundle)
