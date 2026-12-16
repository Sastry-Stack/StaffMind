#!/usr/bin/env python3
"""probe_graph_real.py — live-fire probe for Microsoft Graph (Teams).

Phase 5 live-fire gate. Reads the signed-in app's profile (`/me`-equivalent
for app-only is `/applications/{id}` or `/organization`) and — when a team
id is configured — creates and immediately deletes a probe channel.
Writes a timestamped JSON receipt under
`evidence/live-fire/graph-<isodate>.json`.

If credentials are missing the probe exits with code 2 and a clear
MISSING_CREDENTIALS message — DO NOT silently mock.

Required env vars:
    GRAPH_TENANT_ID
    GRAPH_CLIENT_ID
    GRAPH_CLIENT_SECRET
Optional:
    GRAPH_OPPORTUNITY_TEAM_ID   — if set, do a real channel create+delete

Exit codes:
    0  probe succeeded
    1  probe failed
    2  missing credentials
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REQUIRED = ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET")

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

    tenant = os.environ["GRAPH_TENANT_ID"]
    client_id = os.environ["GRAPH_CLIENT_ID"]
    client_secret = os.environ["GRAPH_CLIENT_SECRET"]
    team_id = os.environ.get("GRAPH_OPPORTUNITY_TEAM_ID")

    receipt: dict = {
        "integration": "graph",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "tenant_id": tenant,
        "read": None,
        "write": None,
        "outcome": "pending",
        "errors": [],
    }

    try:
        token = _client_credentials(
            tenant, client_id, client_secret,
            "https://graph.microsoft.com/.default",
        )

        # READ: /organization
        org = _http_get_json(
            "https://graph.microsoft.com/v1.0/organization", token
        )
        receipt["read"] = {
            "url": "/v1.0/organization",
            "count": len(org.get("value", [])),
            "display_names": [
                o.get("displayName") for o in org.get("value", [])
            ],
        }

        # WRITE: create + delete a probe channel if a team id is configured.
        if team_id:
            probe_name = f"pinacca-probe-{secrets.token_hex(3)}"
            create_url = (
                f"https://graph.microsoft.com/v1.0/teams/{team_id}/channels"
            )
            ch = _http_post_json(
                create_url,
                token,
                {
                    "displayName": probe_name,
                    "description": "staffmind live-fire probe (auto-deleted)",
                    "membershipType": "standard",
                },
            )
            channel_id = ch.get("id")
            receipt["write"] = {
                "create_url": create_url,
                "channel_id": channel_id,
                "display_name": probe_name,
            }
            if channel_id:
                # Best-effort cleanup.
                _http_delete(
                    f"https://graph.microsoft.com/v1.0/teams/{team_id}/"
                    f"channels/{urllib.parse.quote(channel_id, safe='')}",
                    token,
                )
                receipt["write"]["deleted"] = True
        else:
            receipt["write"] = {
                "skipped": True,
                "reason": "GRAPH_OPPORTUNITY_TEAM_ID not set",
            }
        receipt["outcome"] = "success"
    except Exception as exc:  # noqa: BLE001
        receipt["outcome"] = "failed"
        receipt["errors"].append(str(exc))
        _write_receipt(receipt)
        print(f"probe_graph_real: FAILED — {exc}", file=sys.stderr)
        return 1

    receipt["finished_at"] = datetime.now(timezone.utc).isoformat()
    _write_receipt(receipt)
    print(f"probe_graph_real: OK — receipt at {receipt.get('_path')}")
    return 0


def _client_credentials(
    tenant: str, client_id: str, client_secret: str, scope: str
) -> str:
    url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    data = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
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
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, token: str, payload: dict) -> dict:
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
        return json.loads(resp.read().decode("utf-8"))


def _http_delete(url: str, token: str) -> int:
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {token}"},
        method="DELETE",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def _write_receipt(receipt: dict) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = EVIDENCE_DIR / f"graph-{iso}.json"
    path.write_text(json.dumps(receipt, indent=2, default=str))
    receipt["_path"] = str(path)


if __name__ == "__main__":
    sys.exit(main())
