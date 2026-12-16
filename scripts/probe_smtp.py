#!/usr/bin/env python3
"""probe_smtp.py — verify SMTP integration against a real MTA.

Closes Phase-1.5 limit §E.3 ("no live SMTP call").

Usage:
    export SMTP_HOST=smtp.mailgun.org
    export SMTP_PORT=587
    export SMTP_USERNAME=postmaster@pinacca.com
    export SMTP_PASSWORD=...
    export SMTP_FROM_ADDRESS=no-reply@pinacca.com
    export SMTP_DEV_MOCK=false
    python3 scripts/probe_smtp.py --to your-email@pinacca.com
"""

from __future__ import annotations

import argparse
import os
import sys


REQUIRED_ENV = ("SMTP_HOST", "SMTP_FROM_ADDRESS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", required=True)
    parser.add_argument("--subject", default="StaffMind probe")
    parser.add_argument("--body", default="If you got this, SMTP integration works.")
    args = parser.parse_args()

    if os.environ.get("SMTP_DEV_MOCK", "true").lower() == "true":
        print("SMTP_DEV_MOCK=true; set false and provide creds first.", file=sys.stderr)
        return 2
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        print(f"missing env: {missing}", file=sys.stderr)
        return 2

    from src.integrations import smtp_email

    try:
        result = smtp_email.send_email(
            to_address=args.to, subject=args.subject, text_body=args.body
        )
    except Exception as exc:  # noqa: BLE001
        print(f"❌ SMTP send failed: {exc}", file=sys.stderr)
        return 1
    print("✅ SMTP send OK")
    print(f"   message_id = {result.message_id}")
    print(f"   accepted   = {result.accepted}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
