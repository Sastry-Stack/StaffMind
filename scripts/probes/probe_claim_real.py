#!/usr/bin/env python3
"""probe_claim_real.py — live-fire probe for Claim (contract management).

Phase 5 live-fire gate. Calls the configured Claim API for one read
(list / status query) and writes a timestamped JSON receipt under
``evidence/live-fire/claim-<isodate>.json``.

This probe is intentionally READ-ONLY. There is no opt-in write path:
even if Claim eventually exposes a probe-write endpoint, a live-fire
probe must not mutate a partner-managed system.

If credentials are missing the probe exits with code 2 with a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    CLAIM_BASE_URL
    CLAIM_API_TOKEN
Optional:
    CLAIM_READ_PATH         — defaults to /api/v1/contracts?limit=3
    CLAIM_PROBE_CONTRACT_ID — when present, included in read query string

Exit codes:
    0  probe succeeded
    1  probe failed
    2  missing credentials
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REQUIRED = ("CLAIM_BASE_URL", "CLAIM_API_TOKEN")

# Evidence path resolves relative to the repo root (scripts/probes/<file>
# → repo_root = parents[2]) so the probe is portable across machines.
EVIDENCE_DIR = Path(__file__).resolve().parents[2] / "evidence" / "live-fire"


# Phase 5 live-fire entry point — FR live-fire gate.
def main() -> int:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        print(
            f"MISSING_CREDENTIALS: please export {missing} before running this "
            "probe.",
            file=sys.stderr,
        )
        return 2

    base_url = os.environ["CLAIM_BASE_URL"].rstrip("/")
    token = os.environ["CLAIM_API_TOKEN"]
    read_path = os.environ.get("CLAIM_READ_PATH", "/api/v1/contracts?limit=3")
    probe_contract_id = os.environ.get("CLAIM_PROBE_CONTRACT_ID")

    receipt: dict = {
        "integration": "claim",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "read": None,
        "outcome": "pending",
        "errors": [],
    }

    try:
        read_url = base_url + read_path
        if probe_contract_id:
            sep = "&" if "?" in read_url else "?"
            read_url = (
                f"{read_url}{sep}contract_id="
                f"{urllib.parse.quote(probe_contract_id)}"
            )
        body = _http_get_json(read_url, token)
        receipt["read"] = {
            "url": read_url,
            "status": 200,
            "sample_keys": sorted(list(body.keys()))[:10]
            if isinstance(body, dict)
            else None,
        }
        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_claim_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(f"probe_claim_real: OK — receipt at {receipt.get('_path')}")
    return 0


def _http_get_json(url: str, token: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"claim-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
