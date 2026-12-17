#!/usr/bin/env python3

from __future__ import annotations

import asyncio
import os
import sys

from src.db.session import get_session_factory
from src.services.org_provisioning_service import provision_org_with_admin


async def main() -> int:
    email = os.environ.get("ADMIN_EMAIL", "").strip()
    if not email:
        print(
            "ADMIN_EMAIL is required — it is the person who will sign in via "
            "SSO and own this org.\n\n"
            "  ADMIN_EMAIL=first.admin@yourcompany.com \\\n"
            "  ADMIN_FIRST_NAME=Ada ADMIN_LAST_NAME=Lovelace \\\n"
            "  ORG_NAME=\"Your Company\" python scripts/bootstrap_prod.py",
            file=sys.stderr,
        )
        return 2

    factory = get_session_factory()
    async with factory() as session:
        try:
            report = await provision_org_with_admin(
                session,
                org_slug=os.environ.get("ORG_SLUG", "pinacca"),
                admin_email=email,
                admin_first_name=os.environ.get("ADMIN_FIRST_NAME", ""),
                admin_last_name=os.environ.get("ADMIN_LAST_NAME", ""),
                org_name=os.environ.get("ORG_NAME", "Pinacca Inc"),
                org_domain=os.environ.get("ORG_DOMAIN", ""),
                admin_region_code=os.environ.get("ADMIN_REGION", "US"),
            )
        except Exception as exc:  # noqa: BLE001 — report and commit nothing
            await session.rollback()
            print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            print("Rolled back. Nothing was created.", file=sys.stderr)
            return 1
        await session.commit()

    print("Organization : "
          + ("created" if report["org_created"] else "already present")
          + f"  ({report['org_id']})")
    cat = report["catalogs"]
    print("Catalogs     : " + ", ".join(f"{k}+{v}" for k, v in cat.items())
          + "   (0 = already had rows; manual config always wins)")
    if report["admin_created"]:
        print(f"Administrator: created  {email}  role=org_admin")
        print()
        print("NEXT: that person signs in via Entra SSO — NOT with a password.")
        print("      Their first SSO login links this row to their Entra")
        print("      identity and they arrive as org_admin.")
        print()
        print("      Requires, on the api app:")
        print("        ENTRA_DEV_MOCK=false + ENTRA_TENANT_ID / _CLIENT_ID / _CLIENT_SECRET")
        print("        ENTRA_REDIRECT_URI=<api-url>/api/v1/auth/sso/callback")
        print("          (that exact URI registered in the Entra app registration)")
        print("        FRONTEND_BASE_URL=<frontend-url>   ← else the post-SSO")
        print("          redirect has nowhere to land and login appears to hang")
    else:
        print(f"Administrator: already present  {email}  "
              f"role={report.get('admin_existing_role')}")
        if report.get("admin_existing_role") != "org_admin":
            print()
            print("  NOT PROMOTED, deliberately. This script will not grant")
            print("  org_admin to an account that already exists — change the")
            print("  role from Settings → Users with a real actor and an audit")
            print("  trail, or bootstrap with an address nobody holds yet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
