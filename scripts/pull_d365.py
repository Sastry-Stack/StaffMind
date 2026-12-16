#!/usr/bin/env python3
"""Run the Dynamics import inside the API container. Driven by env vars.

Invoked by `scripts/pull_d365_as_me.sh`, which mints a delegated token on the
host and passes it to this process only — see that script for why the delegated
path exists and why the token is never stored.

    PULL_ENTITY       check | accounts | contacts | leads | opportunities | all
    PULL_REGION_CODE  landing region for accounts/leads/opportunities (default US)

`check` reads a few rows and writes NOTHING — always run it first, because a
misconfigured environment reads as "0 rows imported" rather than as an error.
"""

from __future__ import annotations

import asyncio
import os
import sys

from sqlalchemy import func, select

from src.core.exceptions import DegradedMode
from src.db.session import get_session_factory
from src.models.account import Account
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.models.user import User
from src.services.base import ActorContext
from src.services.dynamics_migration import DynamicsMigrationService

ENTITY = os.environ.get("PULL_ENTITY", "check")
REGION_CODE = os.environ.get("PULL_REGION_CODE", "US")
ORDER = ("accounts", "contacts", "leads", "opportunities")


async def _actor(session) -> ActorContext:
    """An org_admin actor — the same context the HTTP layer builds for the
    migration endpoints, which are sales_ops/admin gated."""
    user = (
        await session.execute(
            select(User).where(User.role == "org_admin").limit(1)
        )
    ).scalars().first()
    if user is None:
        raise SystemExit("No org_admin user in this database.")
    return ActorContext(
        org_id=user.org_id, user_id=user.id, role="org_admin",
        region_id=user.region_id, is_restricted_partner=False,
    )


async def _counts(session, org_id) -> dict[str, int]:
    out = {}
    for label, model in (
        ("accounts", Account), ("contacts", Contact),
        ("leads", Lead), ("opportunities", Opportunity),
    ):
        out[label] = (
            await session.execute(
                select(func.count()).select_from(model)
                .where(model.org_id == org_id)
                .where(model.is_deleted.is_(False))
            )
        ).scalar_one()
    return out


async def check() -> bool:
    """Read a few rows of each entity. Writes nothing.

    Reports an EMPTY source distinctly from a broken one: an environment with no
    Sales module returns "not present" for leads/opportunities, and an empty one
    returns zero rows. Both look identical in an import report that says "0
    created", which is how a wrong environment gets mistaken for a bug.
    """
    from src.integrations import dynamics_odata as d

    ok = True
    for label, it in (
        ("accounts", d.iter_accounts(page_size=5)),
        ("contacts", d.iter_contacts(page_size=5)),
        ("leads", d.iter_leads(page_size=5)),
        ("opportunities", d.iter_opportunities(page_size=5)),
    ):
        try:
            n = 0
            first = None
            async for row in it:
                n += 1
                if first is None:
                    first = row
                if n >= 5:
                    break
            sample = ""
            if first is not None:
                name = getattr(first, "name", None) or getattr(first, "subject", None) \
                    or getattr(first, "firstname", None) or "?"
                sample = f"  e.g. {name!r} createdon={getattr(first, 'createdon', None)}"
            print(f"  {label:<15} {n} row(s) read{sample}")
            if n == 0:
                print(f"  {'':<15} ^ EMPTY in the source — nothing to import")
        except DegradedMode as exc:
            ok = False
            body = (getattr(exc, "details", None) or {}).get("body", "")
            print(f"  {label:<15} FAILED — {exc}")
            if body:
                print(f"  {'':<15} {body[:220]}")
    return ok


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        actor = await _actor(session)
        before = await _counts(session, actor.org_id)

        print(f"Entity requested   : {ENTITY}")
        print(f"Local before       : " + ", ".join(f"{k}={v}" for k, v in before.items()))
        print()

        if ENTITY == "check":
            print("Connectivity check (read-only, writes nothing):")
            ok = await check()
            print()
            print("Source looks reachable." if ok else "Source NOT reachable — see above.")
            return

        region_id = (
            await session.execute(
                select(Region.id).where(func.lower(Region.code) == REGION_CODE.lower())
            )
        ).scalar_one_or_none()
        if region_id is None:
            raise SystemExit(f"No region with code {REGION_CODE!r} — set PULL_REGION_CODE.")

        entities = ORDER if ENTITY == "all" else (ENTITY,)
        for name in entities:
            if name not in ORDER:
                raise SystemExit(f"Unknown entity {name!r}; expected one of {ORDER} or 'all'.")

        svc = DynamicsMigrationService(session, actor)
        for name in entities:
            print(f"── {name} ─────────────────────────────────")
            try:
                if name == "accounts":
                    rep = await svc.ingest_accounts_odata(region_id=region_id)
                elif name == "contacts":
                    rep = await svc.ingest_contacts_odata()
                elif name == "leads":
                    rep = await svc.ingest_leads_odata(region_id=region_id)
                else:
                    rep = await svc.ingest_opportunities_odata(region_id=region_id)
            except Exception as exc:  # noqa: BLE001 — report and stop, never half-commit
                await session.rollback()
                print(f"  FAILED: {type(exc).__name__}: {str(exc)[:300]}")
                print("  Rolled back. Nothing from this entity was imported.")
                return
            created = (
                rep.accounts_created + rep.contacts_created
                + rep.leads_created + rep.opportunities_created
            )
            skipped = (
                rep.accounts_dedup_skipped + rep.contacts_dedup_skipped
                + rep.leads_dedup_skipped + rep.opportunities_dedup_skipped
            )
            print(f"  rows read {rep.total_rows} · created {created} · "
                  f"already here {skipped} · errors {len(rep.errors)}")
            for err in rep.errors[:8]:
                print(f"    - {err}")
            if len(rep.errors) > 8:
                print(f"    … and {len(rep.errors) - 8} more")

        await session.commit()
        after = await _counts(session, actor.org_id)
        print()
        print("Local after        : " + ", ".join(f"{k}={v}" for k, v in after.items()))
        for k in after:
            if after[k] != before[k]:
                print(f"  {k}: +{after[k] - before[k]}")


if __name__ == "__main__":
    if not os.environ.get("DYNAMICS_ACCESS_TOKEN"):
        print("No DYNAMICS_ACCESS_TOKEN in this process — run via "
              "scripts/pull_d365_as_me.sh so a delegated token is minted.",
              file=sys.stderr)
    asyncio.run(main())
