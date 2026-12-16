"""Claim integration — Phase 4.

Spec: §09.06 claim, IR-2 (Claim is the Source of Truth for contracts),
      FR-OC-02, AGT-11.

The StaffMind is READ-MOSTLY against Claim:
  * Periodic pull: every 30 min, refresh status for every active
    opportunity that has a `claim_link_id`.
  * Webhook: Claim pushes status changes; verified with shared secret.

StaffMind NEVER writes NDA/MSA/SOW content into Claim — that's an IR-2
violation. The only "write" is the bookkeeping that an opportunity
points at a Claim record (`Opportunity.claim_link_id` — column added
elsewhere or stored in `claim_status_surface.claim_id`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ClaimStatus:
    """One status snapshot from Claim — NDA / MSA / SOW state per opp."""
    opportunity_short_id: str
    claim_artefact_id: str
    artefact_type: str          # "nda" | "msa" | "sow" | "amendment"
    status: str                 # "draft" | "in_review" | "signed" | "expired"
    signed_at: datetime | None
    expires_at: datetime | None
    outstanding_redlines: int
    signed_pdf_url: str | None
    last_updated_at: datetime


_MOCK_STATUSES = [
    ClaimStatus(
        opportunity_short_id="OPP-MOCK-1",
        claim_artefact_id="claim-mock-msa-1",
        artefact_type="msa",
        status="signed",
        signed_at=datetime(2026, 3, 15, tzinfo=UTC),
        expires_at=datetime(2027, 3, 15, tzinfo=UTC),
        outstanding_redlines=0,
        signed_pdf_url="https://claim.example/mock/msa-1.pdf",
        last_updated_at=datetime.now(UTC),
    ),
    ClaimStatus(
        opportunity_short_id="OPP-MOCK-1",
        claim_artefact_id="claim-mock-sow-1",
        artefact_type="sow",
        status="in_review",
        signed_at=None,
        expires_at=None,
        outstanding_redlines=2,
        signed_pdf_url=None,
        last_updated_at=datetime.now(UTC),
    ),
]


async def fetch_status_for_opp(*, opportunity_short_id: str) -> list[ClaimStatus]:
    """Pull status for one opportunity. Returns 0..N artefacts."""
    cfg = get_settings()
    if cfg.CLAIM_DEV_MOCK:
        log.info("claim.fetch.mock", opp=opportunity_short_id)
        return [
            ClaimStatus(
                opportunity_short_id=opportunity_short_id,
                claim_artefact_id=s.claim_artefact_id,
                artefact_type=s.artefact_type,
                status=s.status,
                signed_at=s.signed_at, expires_at=s.expires_at,
                outstanding_redlines=s.outstanding_redlines,
                signed_pdf_url=s.signed_pdf_url,
                last_updated_at=s.last_updated_at,
            )
            for s in _MOCK_STATUSES
        ]
    if not cfg.CLAIM_BASE_URL or not cfg.CLAIM_API_TOKEN:
        raise DegradedMode("Claim integration not configured.")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{cfg.CLAIM_BASE_URL}/api/status/by-opp/{opportunity_short_id}",
                headers={"Authorization": f"Bearer {cfg.CLAIM_API_TOKEN}"},
            )
    except httpx.HTTPError as exc:
        raise DegradedMode(f"Claim fetch failed: {exc}") from exc
    if resp.status_code == 404:
        return []
    if resp.status_code != 200:
        raise DegradedMode(
            f"Claim returned {resp.status_code}",
            details={"body": resp.text[:300]},
        )
    out: list[ClaimStatus] = []
    for r in resp.json().get("artefacts", []):
        out.append(ClaimStatus(
            opportunity_short_id=opportunity_short_id,
            claim_artefact_id=r["id"],
            artefact_type=r["type"],
            status=r["status"],
            signed_at=(datetime.fromisoformat(r["signed_at"].replace("Z", "+00:00"))
                       if r.get("signed_at") else None),
            expires_at=(datetime.fromisoformat(r["expires_at"].replace("Z", "+00:00"))
                        if r.get("expires_at") else None),
            outstanding_redlines=int(r.get("outstanding_redlines", 0)),
            signed_pdf_url=r.get("signed_pdf_url"),
            last_updated_at=datetime.fromisoformat(
                r["last_updated_at"].replace("Z", "+00:00")
            ),
        ))
    return out


class ClaimClient:
    """Thin OO wrapper around the module-level functions so services can
    inject a single object. Phase-5 — used by `SowAutoFetchService` (FR-OC-03).

    Iron Rule 2 (Claim is SoT for contracts; StaffMind is read-mostly): every
    method here is a READ. Adding write methods to this class is a guarded
    operation — see `tests/test_phase4.py::test_p4_claim_adapter_has_no_write_functions`.
    """

    async def get_signed_sow_for_opportunity(
        self, opportunity_id
    ) -> dict | None:
        """Return the signed-SOW payload for a given opportunity, or None.

        Read-only by construction. Returns None if Claim has no signed SOW
        yet (e.g., contract still in redline). Raises DegradedMode if the
        Claim API is unreachable — the caller (SowAutoFetchService) handles
        this without blocking the close-won flow (IR-8).
        """
        # RA6-C1 fix: ClaimStatus is a frozen+slots dataclass — its real
        # fields are artefact_type / status / claim_artefact_id /
        # signed_pdf_url / signed_at, NOT sow_status / claim_sow_id / etc.
        # We translate from the adapter dataclass to the SOW-shaped dict
        # the SowAutoFetchService expects.
        rows = await fetch_status_for_opp(opportunity_short_id=str(opportunity_id))
        signed = next(
            (
                r for r in rows
                if r.artefact_type == "sow" and r.status == "signed"
                   and r.signed_at is not None
            ),
            None,
        )
        if signed is None:
            return None
        return {
            "sow_id": signed.claim_artefact_id,
            "docusign_envelope_id": None,  # Claim doesn't expose envelope IDs in status payload
            "file_object_key": signed.signed_pdf_url,
            "signed_at": signed.signed_at,
            # total_amount / currency / payment_terms come from the SOW
            # detail endpoint (out of scope for the status surface).
            "total_amount": None,
            "currency": None,
            "payment_terms": {},
        }
