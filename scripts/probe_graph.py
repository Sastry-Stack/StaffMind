#!/usr/bin/env python3
"""probe_graph.py — verify Microsoft Graph integration against a real tenant.

Closes Phase-1.5 limit §E.2 ("no live Microsoft Graph call has been made").

Usage:
    export GRAPH_TENANT_ID=<tenant-uuid>
    export GRAPH_CLIENT_ID=<app-id>
    export GRAPH_CLIENT_SECRET=<secret>
    export GRAPH_OPPORTUNITY_TEAM_ID=<team-id>
    export GRAPH_DEV_MOCK=false
    python3 scripts/probe_graph.py --probe channel --short-id PROBE-$(date +%s)

The script:
  1. Verifies env vars are set + non-mock mode is selected.
  2. Authenticates via OAuth 2.0 client-credentials.
  3. Creates a test channel (auto-removable by name pattern).
  4. Prints the resulting channel id + URL for ops to verify in Teams.

Exit codes:
    0   probe succeeded — Graph integration works against this tenant.
    1   probe failed — DegradedMode raised. Caller must read stderr for cause.
    2   misconfigured (missing env vars).

This is the ONLY way the bare-metal Graph path gets exercised before
staging. Run it once when the Entra app + Team are provisioned.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys


REQUIRED_ENV = ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET")


def _ensure_real_mode() -> None:
    if os.environ.get("GRAPH_DEV_MOCK", "true").lower() == "true":
        print(
            "GRAPH_DEV_MOCK is true — this probe only validates the REAL path. "
            "Set GRAPH_DEV_MOCK=false and the prod creds before re-running.",
            file=sys.stderr,
        )
        sys.exit(2)
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        print(f"missing env: {missing}", file=sys.stderr)
        sys.exit(2)


async def probe_channel(short_id: str) -> int:
    """Create a Teams channel via Graph and report the result."""
    from src.integrations import graph as g  # local import — uses GRAPH_* env

    try:
        channel = await g.create_opportunity_channel(opportunity_short_id=short_id)
    except Exception as exc:  # noqa: BLE001
        print(f"❌ Graph create_channel failed: {exc}", file=sys.stderr)
        return 1
    print("✅ Graph create_channel OK")
    print(f"   channel_id   = {channel.channel_id}")
    print(f"   channel_name = {channel.channel_name}")
    print(f"   web_url      = {channel.web_url}")
    return 0


async def probe_chat(upn: str) -> int:
    """Send a 1:1 Teams chat to a user (UPN = their email/sign-in name)."""
    from src.integrations import graph as g

    try:
        result = await g.post_chat_message(
            user_principal_name=upn,
            title="StaffMind probe",
            body="If you can read this, the Graph integration works.",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"❌ Graph chat send failed: {exc}", file=sys.stderr)
        return 1
    print("✅ Graph chat message OK")
    print(f"   message_id = {result.message_id}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", choices=("channel", "chat"), required=True)
    parser.add_argument("--short-id", default="PROBE-LOCAL",
                        help="Opportunity short-id used for the channel name.")
    parser.add_argument("--upn", default="",
                        help="User Principal Name (email) for chat probe.")
    args = parser.parse_args()

    _ensure_real_mode()

    if args.probe == "channel":
        return asyncio.run(probe_channel(args.short_id))
    if args.probe == "chat":
        if not args.upn:
            print("--upn required for chat probe", file=sys.stderr)
            return 2
        return asyncio.run(probe_chat(args.upn))
    return 2


if __name__ == "__main__":
    sys.exit(main())
