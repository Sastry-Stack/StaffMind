#!/usr/bin/env python3

from __future__ import annotations

import asyncio
import csv
import os
import sys
from pathlib import Path

from sqlalchemy import func, select

from src.core.exceptions import Conflict
from src.db.session import get_session_factory
from src.models.organization import Organization
from src.models.region import Region
from src.models.user import User, UserRole
from src.services.base import ActorContext
ORG_SLUG = os.environ.get("ORG_SLUG", "pinacca")
from src.services.user_management_service import UserManagementService

APPLY = os.environ.get("APPLY", "0") == "1"
ROSTER = os.environ.get("ROSTER", "roster.csv")
DEFAULT_REGION = os.environ.get("ROSTER_DEFAULT_REGION", "US")

DEMO_MARKERS = (".dev@", "demo@", "test@", "example.com")

VALID_ROLES = {r.value for r in UserRole}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [
            {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            for row in csv.DictReader(fh)
        ]


async def main() -> int:
    path = Path(ROSTER)
    if not path.exists():
        print(f"ROSTER file not found: {path}", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        return 2

    rows = _rows(path)
    if not rows:
        print(f"{path} has no data rows.", file=sys.stderr)
        return 2

    print(f"Roster : {path}  ({len(rows)} row(s))")
    print(f"Mode   : {'APPLY' if APPLY else 'DRY RUN (set APPLY=1 to execute)'}")
    print()

    factory = get_session_factory()
    async with factory() as session:
        org = (
            await session.execute(
                select(Organization).where(Organization.slug == ORG_SLUG)
            )
        ).scalar_one_or_none()
        if org is None:
            print(
                f"No organization with slug {ORG_SLUG!r} exists. Run "
                "scripts/bootstrap_prod.py first -- users hang off an org.",
                file=sys.stderr,
            )
            return 1

        admin = (
            await session.execute(
                select(User)
                .where(User.org_id == org.id)
                .where(User.role == UserRole.ORG_ADMIN)
                .limit(1)
            )
        ).scalars().first()
        if admin is None:
            print(
                "No org_admin exists to act as. Run scripts/bootstrap_prod.py "
                "first.", file=sys.stderr,
            )
            return 1
        actor = ActorContext(
            org_id=org.id, user_id=admin.id, role="org_admin",
            region_id=admin.region_id, is_restricted_partner=False,
        )
        svc = UserManagementService(session, actor)

        regions = {
            code.lower(): rid
            for rid, code in (
                await session.execute(select(Region.id, Region.code))
            ).all()
        }
        existing = {
            e.lower()
            for (e,) in (
                await session.execute(
                    select(func.lower(User.email)).where(User.org_id == org.id)
                )
            ).all()
        }

        created = skipped = refused = present = 0
        for i, row in enumerate(rows, start=2):
            email = row.get("email", "").lower()
            role = row.get("role", "").lower()
            region_code = (row.get("region_code") or DEFAULT_REGION).lower()

            if not email or "@" not in email:
                print(f"  line {i}: REFUSED -- not an email: {email!r}")
                refused += 1
                continue
            if any(m in email for m in DEMO_MARKERS):
                print(f"  {email}: REFUSED -- demo address, forbidden in "
                      "production (DEPLOYMENT.md §7)")
                refused += 1
                continue
            if role not in VALID_ROLES:
                print(f"  {email}: REFUSED -- unknown role {role!r}; expected "
                      f"one of {sorted(VALID_ROLES)}")
                refused += 1
                continue
            if email in existing:
                print(f"  {email}: already present -- left unchanged, "
                      "including its role")
                present += 1
                continue
            region_id = regions.get(region_code)
            if region_id is None:
                print(f"  {email}: REFUSED -- no region with code "
                      f"{region_code!r}")
                refused += 1
                continue

            if not APPLY:
                print(f"  {email}: would create  role={role} "
                      f"region={region_code.upper()}  (no password)")
                created += 1
                continue
            try:
                await svc.create(
                    email=email,
                    first_name=row.get("first_name") or email.split("@")[0],
                    last_name=row.get("last_name") or "",
                    role=role,
                    region_id=region_id,
                    password=None,
                )
                print(f"  {email}: created  role={role}")
                created += 1
            except Conflict as exc:
                print(f"  {email}: already present -- {exc}")
                present += 1
            except Exception as exc:  # noqa: BLE001 -- one bad row must not
                print(f"  {email}: FAILED -- {type(exc).__name__}: {exc}")
                skipped += 1

        if APPLY:
            await session.commit()

    print()
    print(f"{'created' if APPLY else 'would create'}: {created}   "
          f"already present: {present}   refused: {refused}   failed: {skipped}")
    if created and APPLY:
        print()
        print("Each of these signs in with Microsoft SSO -- there is no password")
        print("to send them. Their first sign-in links the row to their Entra")
        print("identity and they arrive with the role set above.")
    return 0 if not skipped else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
