#!/usr/bin/env python3

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_engine, get_session_factory


FULL_WIPE_TABLES = [
    "transcript_tags",
    "meeting_transcripts",
    "action_items",
    "activities",
    "opportunity_goal_tags",
    "goals_aspirations",
    "down_size_events",
    "sales_forecasts",
    "bob_snapshots",
    "gtm_targets",
    "claim_status_surface",
    "sow_references",
    "opportunity_partners",
    "opportunities",
    "leads",
    "contacts",
    "accounts",
    "agent_decisions",
    "agent_settings",
    "notifications",
    "teams_channels",
    "integration_health",
    "restricted_partners",
    "sister_companies",
    "users",
    "service_offerings",
    "regions",
    "organizations",
    "audit_logs",
]


PIPELINE_WIPE_TABLES = [
    "transcript_tags",
    "meeting_transcripts",
    "action_items",
    "activities",
    "opportunity_goal_tags",
    "goals_aspirations",
    "down_size_events",
    "sales_forecasts",
    "bob_snapshots",
    "gtm_targets",
    "claim_status_surface",
    "sow_references",
    "opportunity_partners",
    "opportunities",
    "leads",
    "contacts",
    "accounts",
    "agent_decisions",
    "notifications",
    "teams_channels",
    "integration_health",
    "audit_logs",
]


DEMO_USER_PATTERN = (
    "admin@pinacca.com",
    "sales.leader.us@pinacca.com",
    "rep.us@pinacca.com",
    "rep.au@pinacca.com",
    "rep.in@pinacca.com",
    "rep.me@pinacca.com",
    "presales.us@pinacca.com",
    "marketing@pinacca.com",
    "ops@pinacca.com",
    "partner.acme@external.com",
)

DEMO_ACCOUNT_NAMES = (
    "Acme Corporation",
    "Northwind Trading",
    "Globex Industries",
    "Initech Software",
    "Outback Logistics",
    "Sydney FinCo",
    "Bengaluru Health",
    "Hyderabad Robotics",
    "Dubai Hospitality",
    "Riyadh Energy",
)


async def _count(session: AsyncSession, table: str) -> int:
    res = await session.execute(text(f"SELECT count(*) FROM {table}"))
    return int(res.scalar() or 0)


async def wipe_full(session: AsyncSession) -> None:
    print("─── FULL WIPE (TRUNCATE every tenant table CASCADE) ──────────────")
    tables = ", ".join(FULL_WIPE_TABLES)
    await session.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
    print(f"  ✔ Truncated {len(FULL_WIPE_TABLES)} tables.")
    print("  → Run `make seed-docker` (foundation) and optionally `make seed-demo` (demo data).")


async def wipe_pipeline(session: AsyncSession) -> None:
    print("─── PIPELINE WIPE (drop transactional rows, keep foundation) ─────")
    tables = ", ".join(PIPELINE_WIPE_TABLES)
    await session.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
    res = await session.execute(text(
        "DELETE FROM users WHERE role NOT IN ('org_admin', 'super_admin')"
    ))
    print(f"  ✔ Truncated {len(PIPELINE_WIPE_TABLES)} transactional tables.")
    print(f"  ✔ Removed {res.rowcount} non-admin user(s).")
    print("  → Foundation kept. Run `make seed-demo` to re-populate demo data.")


async def wipe_demo(session: AsyncSession) -> None:
    print("─── DEMO WIPE (delete only the demo seed) ────────────────────────")


    for t in ("transcript_tags", "meeting_transcripts"):
        res = await session.execute(text(f"DELETE FROM {t}"))
        print(f"  ✔ {t}: {res.rowcount} row(s) removed")


    res = await session.execute(text("""
        DELETE FROM goals_aspirations
        WHERE account_id IN (SELECT id FROM accounts WHERE name = ANY(:names))
    """), {"names": list(DEMO_ACCOUNT_NAMES)})
    print(f"  ✔ goals_aspirations: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM gtm_targets
        WHERE salesperson_user_id IN (SELECT id FROM users WHERE email = ANY(:emails))
    """), {"emails": list(DEMO_USER_PATTERN)})
    print(f"  ✔ gtm_targets: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM bob_snapshots
        WHERE source_reference LIKE 'DEMO-%'
           OR salesperson_user_id IN (SELECT id FROM users WHERE email = ANY(:emails))
    """), {"emails": list(DEMO_USER_PATTERN)})
    print(f"  ✔ bob_snapshots: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM opportunities
        WHERE account_id IN (SELECT id FROM accounts WHERE name = ANY(:names))
    """), {"names": list(DEMO_ACCOUNT_NAMES)})
    print(f"  ✔ opportunities: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM leads
        WHERE owner_user_id IN (SELECT id FROM users WHERE email = ANY(:emails))
    """), {"emails": list(DEMO_USER_PATTERN)})
    print(f"  ✔ leads: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM accounts WHERE name = ANY(:names)
    """), {"names": list(DEMO_ACCOUNT_NAMES)})
    print(f"  ✔ accounts: {res.rowcount} demo row(s) removed")

    res = await session.execute(text("""
        DELETE FROM users WHERE email = ANY(:emails)
    """), {"emails": list(DEMO_USER_PATTERN)})
    print(f"  ✔ users: {res.rowcount} demo row(s) removed")

    print("  → Foundation + non-demo data preserved.")


async def print_summary(session: AsyncSession) -> None:
    print("\n─── Current row counts ──────────────────────────────────────────")
    for t in (
        "organizations", "regions", "service_offerings",
        "users", "accounts", "contacts", "leads", "opportunities",
        "goals_aspirations", "gtm_targets", "bob_snapshots", "claim_status_surface",
        "activities", "action_items", "meeting_transcripts", "transcript_tags",
        "agent_decisions", "notifications",
    ):
        try:
            n = await _count(session, t)
            mark = " " if n == 0 else "•"
            print(f"  {mark} {t:30s} {n}")
        except Exception:
            print(f"    {t:30s} (table missing — schema mismatch?)")


def confirm(mode: str, force: bool) -> bool:
    if force:
        return True
    print(f"\n⚠️  About to run WIPE mode: {mode}")
    print("    Type the mode name exactly to confirm, or anything else to abort.")
    answer = input(f"    Confirm by typing  '{mode}'  >> ").strip()
    return answer == mode


def _refuse_in_production() -> None:
    import os
    app_env = os.environ.get("APP_ENV", "development").lower()
    db_url = os.environ.get("DATABASE_URL", "")
    prod_signals = [
        app_env == "production",
        "azure.com" in db_url,
        "rds.amazonaws" in db_url,
        "cloudsql" in db_url,
        ".prod." in db_url,
    ]
    if any(prod_signals):
        raise SystemExit(
            "REFUSING to run: this looks like a production target.\n"
            f"  APP_ENV={app_env!r}\n"
            f"  DATABASE_URL host contains a managed-DB signature\n"
            "\n"
            "If this is a mistake (e.g. you're on a genuinely-empty staging "
            "clone), set APP_ENV=development AND point DATABASE_URL at your "
            "local Postgres. Do not disable this check in the script."
        )


async def _refuse_when_multi_tenant(session: AsyncSession, org_slug: str | None) -> None:
    slugs = (
        await session.execute(text("SELECT slug FROM organizations ORDER BY slug"))
    ).scalars().all()

    if org_slug is not None and org_slug not in slugs:
        raise SystemExit(
            f"REFUSING to run: no organization with slug {org_slug!r} exists.\n"
            f"  Known slugs: {', '.join(slugs) or '(none)'}"
        )

    if len(slugs) > 1:
        raise SystemExit(
            "REFUSING to run: this database holds more than one organization.\n"
            f"  Found {len(slugs)}: {', '.join(slugs)}\n"
            "\n"
            "Every mode in this script is a table-wide TRUNCATE CASCADE. There\n"
            "is no org predicate on a TRUNCATE, so it cannot wipe one tenant\n"
            "without wiping the rest (LIF-11).\n"
            "\n"
            "To remove ONE tenant's data, use the offboarding purge, which is\n"
            "inventory-driven, audited and produces deletion evidence."
        )


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", required=True, choices=("demo", "pipeline", "full"))
    parser.add_argument("--org-slug", default=None,
                        help="The organization you intend to wipe. Required for "
                             "any destructive mode — it makes the target explicit "
                             "and is verified against the database (JOB-11).")
    parser.add_argument("--force", action="store_true",
                        help="Skip interactive confirmation (for scripts/CI).")
    parser.add_argument("--summary-only", action="store_true",
                        help="Print row counts without changing anything.")
    args = parser.parse_args()

    _refuse_in_production()

    factory = get_session_factory()
    async with factory() as session:
        if args.summary_only:
            await print_summary(session)
            return 0

        if args.org_slug is None:
            raise SystemExit(
                "REFUSING to run: --org-slug is required for a destructive mode.\n"
                "  Name the organization you intend to wipe, e.g. --org-slug=pinacca\n"
                "  It is verified against the database before anything is touched."
            )
        await _refuse_when_multi_tenant(session, args.org_slug)

        if not confirm(args.mode, args.force):
            print("Aborted.")
            return 1

        try:
            if args.mode == "demo":
                await wipe_demo(session)
            elif args.mode == "pipeline":
                await wipe_pipeline(session)
            else:
                await wipe_full(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise

        print("\n✅ Wipe complete.")
        await print_summary(session)
    engine = get_engine()
    await engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
