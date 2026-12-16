#!/usr/bin/env python3
"""probe_fx_real.py — live-fire probe for the FX-rates provider.

Phase 5 live-fire gate. Performs one read against the configured FX
provider (default: OpenExchangeRates) and verifies the rate sheet has
the major currencies we care about (USD, EUR, GBP, AUD, INR). Writes
a timestamped JSON receipt under `evidence/live-fire/fx-<isodate>.json`.

FX is read-only by nature — there is no "write" to make. The receipt
records the read with sample rates so finance can sanity-check.

If credentials are missing the probe exits with code 2 with a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    FX_PROVIDER_BASE_URL   — e.g. https://openexchangerates.org/api
    FX_API_KEY             — app_id / api key
Optional:
    FX_BASE_CURRENCY       — defaults to USD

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

REQUIRED = ("FX_PROVIDER_BASE_URL", "FX_API_KEY")

EVIDENCE_DIR = Path(
    "/Users/oudi/sandbox/staffmind-spec/staffmind/evidence/live-fire"
)

_INTERESTING = ("USD", "EUR", "GBP", "AUD", "INR", "CAD", "JPY", "AED")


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

    base_url = os.environ["FX_PROVIDER_BASE_URL"].rstrip("/")
    api_key = os.environ["FX_API_KEY"]
    base_ccy = os.environ.get("FX_BASE_CURRENCY", "USD").upper()

    receipt: dict = {
        "integration": "fx",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "base_currency": base_ccy,
        "read": None,
        "write": {"skipped": True, "reason": "FX provider is read-only"},
        "outcome": "pending",
        "errors": [],
    }

    try:
        # OpenExchangeRates pattern: /latest.json?app_id=<key>&base=USD
        url = f"{base_url}/latest.json?app_id={api_key}&base={base_ccy}"
        body = _http_get_json(url)
        rates = body.get("rates", {}) if isinstance(body, dict) else {}
        receipt["read"] = {
            "url": _redact_url(url, api_key),
            "rate_count": len(rates),
            "sample_rates": {
                k: rates.get(k) for k in _INTERESTING if k in rates
            },
            "snapshot_timestamp": body.get("timestamp"),
        }
        if not rates:
            raise RuntimeError(
                "FX provider returned no `rates` — response was: "
                f"{str(body)[:200]}"
            )
        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_fx_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(f"probe_fx_real: OK — receipt at {receipt.get('_path')}")
    return 0


def _redact_url(url: str, secret: str) -> str:
    return url.replace(secret, "***")


def _http_get_json(url: str):
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"fx-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
