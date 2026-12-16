#!/usr/bin/env python3
"""probe_delivery_pmo_real.py — live-fire probe for Delivery PMO MIS.

Phase 5 live-fire gate. Calls the Delivery PMO MIS for one read
(BoB snapshot for the configured org) and — when permitted — one write
(POST a closed-won handoff probe). Writes a timestamped JSON receipt
under `evidence/live-fire/delivery_pmo-<isodate>.json`.

If credentials are missing the probe exits with code 2 with a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    DELIVERY_PMO_BASE_URL
    DELIVERY_PMO_API_TOKEN
Optional:
    DELIVERY_PMO_READ_PATH      — defaults to /api/v1/bob/snapshot?limit=3
    DELIVERY_PMO_WRITE_PATH     — defaults to /api/v1/handoff (probe-only)
    DELIVERY_PMO_WRITE_ENABLED  — set to "true" to actually perform the write

Exit codes:
    0  probe succeeded
    1  probe failed
    2  missing credentials
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REQUIRED = ("DELIVERY_PMO_BASE_URL", "DELIVERY_PMO_API_TOKEN")

EVIDENCE_DIR = Path(
    "/Users/oudi/sandbox/staffmind-spec/staffmind/evidence/live-fire"
)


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

    base_url = os.environ["DELIVERY_PMO_BASE_URL"].rstrip("/")
    token = os.environ["DELIVERY_PMO_API_TOKEN"]
    read_path = os.environ.get(
        "DELIVERY_PMO_READ_PATH", "/api/v1/bob/snapshot?limit=3"
    )
    write_path = os.environ.get(
        "DELIVERY_PMO_WRITE_PATH", "/api/v1/handoff"
    )
    write_enabled = (
        os.environ.get("DELIVERY_PMO_WRITE_ENABLED", "false").lower()
        == "true"
    )

    receipt: dict = {
        "integration": "delivery_pmo",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "read": None,
        "write": None,
        "outcome": "pending",
        "errors": [],
    }

    try:
        read_url = base_url + read_path
        body = _http_get_json(read_url, token)
        receipt["read"] = {
            "url": read_url,
            "status": 200,
            "sample": _summarise(body),
        }

        if write_enabled:
            write_url = base_url + write_path
            payload = {
                "source": "staffmind probe_delivery_pmo_real",
                "probe_at": datetime.now(timezone.utc).isoformat(),
                "note": "live-fire handoff probe; safe to ignore",
            }
            status = _http_post_json(write_url, token, payload)
            receipt["write"] = {"url": write_url, "status": status}
        else:
            receipt["write"] = {
                "skipped": True,
                "reason": "DELIVERY_PMO_WRITE_ENABLED != true",
            }
        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_delivery_pmo_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(
        f"probe_delivery_pmo_real: OK — receipt at {receipt.get('_path')}"
    )
    return 0


def _summarise(body) -> dict:
    if isinstance(body, dict):
        return {
            "keys": sorted(body.keys())[:10],
            "item_count": (
                len(body.get("items"))
                if isinstance(body.get("items"), list)
                else None
            ),
        }
    if isinstance(body, list):
        return {"length": len(body)}
    return {"type": type(body).__name__}


def _http_get_json(url: str, token: str):
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, token: str, payload: dict) -> int:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"delivery_pmo-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
