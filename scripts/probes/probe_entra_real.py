#!/usr/bin/env python3
"""probe_entra_real.py — live-fire probe for Microsoft Entra (Azure AD) SSO.

Phase 5 live-fire gate. Verifies the OIDC discovery + JWKS endpoints
respond and that the configured client-credentials grant succeeds.
Writes a timestamped JSON receipt under
`evidence/live-fire/entra-<isodate>.json`.

If credentials are missing the probe exits with code 2 and a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    ENTRA_TENANT_ID
    ENTRA_CLIENT_ID
    ENTRA_CLIENT_SECRET
Optional:
    ENTRA_SCOPE                — defaults to https://graph.microsoft.com/.default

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

REQUIRED = ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET")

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

    tenant = os.environ["ENTRA_TENANT_ID"]
    client_id = os.environ["ENTRA_CLIENT_ID"]
    client_secret = os.environ["ENTRA_CLIENT_SECRET"]
    scope = os.environ.get(
        "ENTRA_SCOPE", "https://graph.microsoft.com/.default"
    )

    receipt: dict = {
        "integration": "entra",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "tenant_id": tenant,
        "scope": scope,
        "read": None,
        "write": None,
        "outcome": "pending",
        "errors": [],
    }

    try:
        # READ: OIDC discovery + JWKS.
        discovery_url = (
            f"https://login.microsoftonline.com/{tenant}/v2.0/"
            ".well-known/openid-configuration"
        )
        disc = _get_json(discovery_url)
        jwks = _get_json(disc["jwks_uri"])
        receipt["read"] = {
            "discovery_url": discovery_url,
            "issuer": disc.get("issuer"),
            "jwks_uri": disc.get("jwks_uri"),
            "jwks_key_count": len(jwks.get("keys", [])),
        }

        # WRITE-equivalent: client-credentials grant (no real write, but
        # this exercises the auth path end-to-end).
        token_url = disc["token_endpoint"]
        data = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": scope,
                "grant_type": "client_credentials",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            token_url,
            data=data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            tok = json.loads(resp.read().decode("utf-8"))
        receipt["write"] = {
            "token_endpoint": token_url,
            "token_type": tok.get("token_type"),
            "expires_in": tok.get("expires_in"),
            "access_token_present": "access_token" in tok,
        }
        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_entra_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(f"probe_entra_real: OK — receipt at {receipt.get('_path')}")
    return 0


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"entra-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
