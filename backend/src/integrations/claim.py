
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
    opportunity_short_id: str
    claim_artefact_id: str
    artefact_type: str
    status: str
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

    async def get_signed_sow_for_opportunity(
        self, opportunity_id
    ) -> dict | None:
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
            "docusign_envelope_id": None,
            "file_object_key": signed.signed_pdf_url,
            "signed_at": signed.signed_at,
            "total_amount": None,
            "currency": None,
            "payment_terms": {},
        }
