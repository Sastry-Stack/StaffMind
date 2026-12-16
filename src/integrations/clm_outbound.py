"""Claim OUTBOUND — the single StaffMind→CLM write seam (MVP-1): initiate a
contract request.

Deliberately NOT in `claim.py`, which is read-only by tombstone
(`tests/test_phase4.py::test_p4_claim_adapter_has_no_write_functions`
forbids create_/update_/write_/post_to_claim there). A contract *request*
merely asks CLM ("Claim") to START its contracting process; CLM still owns
all contract content, redlining, signature, and execution (the
non-negotiable StaffMind/CLM boundary in CLAUDE.md). StaffMind keeps only the returned
request id as a sync field.

Dev-mock (`CLAIM_DEV_MOCK`, the default) returns a synthetic request id and
logs. Prod POSTs to Claim and FAILS LOUDLY (`DegradedMode`) if unconfigured
— an initiated contract request is never silently pretended.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from decimal import Decimal

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ContractRequestResult:
    clm_request_id: str
    accepted: bool


async def request_contract(
    *,
    opportunity_short_id: str,
    account_name: str,
    value: Decimal | None,
    currency: str | None,
) -> ContractRequestResult:
    """Ask Claim to open a contract request for a won-in-principle deal.
    Returns the CLM request id StaffMind stores as a sync field."""
    cfg = get_settings()
    if cfg.CLAIM_DEV_MOCK:
        req_id = f"clmreq-{secrets.token_hex(6)}"
        log.info(
            "clm.request.mock",
            opportunity=opportunity_short_id,
            request_id=req_id,
            value=str(value) if value is not None else None,
        )
        return ContractRequestResult(clm_request_id=req_id, accepted=True)

    if not (cfg.CLAIM_BASE_URL and cfg.CLAIM_API_TOKEN):
        raise DegradedMode(
            "Claim not configured for contract requests.",
            details={"missing": "CLAIM_BASE_URL or CLAIM_API_TOKEN"},
        )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{cfg.CLAIM_BASE_URL}/api/contract-requests",
            headers={"Authorization": f"Bearer {cfg.CLAIM_API_TOKEN}"},
            json={
                "opportunity_short_id": opportunity_short_id,
                "account_name": account_name,
                "value": str(value) if value is not None else None,
                "currency": currency,
            },
        )
    if resp.status_code >= 400:
        raise DegradedMode(
            f"Claim rejected the contract request ({resp.status_code}).",
            details={"body": resp.text[:300]},
        )
    data = resp.json()
    return ContractRequestResult(
        clm_request_id=str(data["request_id"]), accepted=True
    )
