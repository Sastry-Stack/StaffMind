#!/usr/bin/env python3
"""probe_dynamics_real.py — live-fire probe for Dynamics CRM migration source.

Phase 5 live-fire gate. Connects to the configured Dynamics tenant using
DYNAMICS_* env vars, makes one read (list a small batch of accounts /
opportunities) and — when permitted — one write (a synthetic Note on a
test record). Writes a timestamped JSON receipt under
`evidence/live-fire/dynamics-<isodate>.json`.

If credentials are missing the probe exits with code 2 and a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    DYNAMICS_BASE_URL          e.g. https://contoso.crm.dynamics.com
    DYNAMICS_TENANT_ID
    DYNAMICS_CLIENT_ID
    DYNAMICS_CLIENT_SECRET
Optional:
    DYNAMICS_WRITE_PROBE_RECORD_ID   — if set, write a Note against this id
    DYNAMICS_API_VERSION             — defaults to v9.2

Exit codes:
    0  probe succeeded — receipt written.
    1  probe failed — see stderr / receipt.
    2  missing credentials.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REQUIRED = (
    "DYNAMICS_BASE_URL",
    "DYNAMICS_TENANT_ID",
    "DYNAMICS_CLIENT_ID",
    "DYNAMICS_CLIENT_SECRET",
)

EVIDENCE_DIR = Path(
    "/Users/oudi/sandbox/staffmind-spec/staffmind/evidence/live-fire"
)


# Phase 5 live-fire entry point — FR live-fire gate.
def main() -> int:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        print(
            f"MISSING_CREDENTIALS: please export {missing} before running this "
            "probe. The probe failing without credentials is the right "
            "behaviour; the existence of this script unblocks the live-fire "
            "gate when credentials arrive.",
            file=sys.stderr,
        )
        return 2

    base_url = os.environ["DYNAMICS_BASE_URL"].rstrip("/")
    tenant = os.environ["DYNAMICS_TENANT_ID"]
    client_id = os.environ["DYNAMICS_CLIENT_ID"]
    client_secret = os.environ["DYNAMICS_CLIENT_SECRET"]
    api_version = os.environ.get("DYNAMICS_API_VERSION", "v9.2")
    write_id = os.environ.get("DYNAMICS_WRITE_PROBE_RECORD_ID")

    receipt: dict = {
        "integration": "dynamics",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "api_version": api_version,
        "read": None,
        "write": None,
        "outcome": "pending",
        "errors": [],
    }

    try:
        token = _oauth_token(tenant, client_id, client_secret, base_url)
        receipt["token_acquired"] = True

        # READ: list a small batch of accounts.
        list_url = (
            f"{base_url}/api/data/{api_version}/accounts?$select=name&$top=3"
        )
        accounts = _http_get_json(list_url, token)
        receipt["read"] = {
            "url": list_url,
            "count": len(accounts.get("value", [])),
            "sample": [
                {"name": a.get("name")} for a in accounts.get("value", [])[:3]
            ],
        }

        # WRITE (only when explicitly opted-in): a Note on a known record.
        if write_id:
            write_url = f"{base_url}/api/data/{api_version}/annotations"
            payload = {
                "subject": "staffmind live-fire probe",
                "notetext": "Probe write at "
                + datetime.now(timezone.utc).isoformat(),
                "objectid_account@odata.bind": f"/accounts({write_id})",
            }
            status = _http_post_json(write_url, token, payload)
            receipt["write"] = {"url": write_url, "status": status}
        else:
            receipt["write"] = {
                "skipped": True,
                "reason": "DYNAMICS_WRITE_PROBE_RECORD_ID not set",
            }

        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001 — capture everything
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_dynamics_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(f"probe_dynamics_real: OK — receipt at {receipt.get('_path')}")
    return 0


def _oauth_token(
    tenant: str, client_id: str, client_secret: str, resource: str
) -> str:
    url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    data = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": f"{resource}/.default",
            "grant_type": "client_credentials",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["access_token"]


def _http_get_json(url: str, token: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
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
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"dynamics-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
