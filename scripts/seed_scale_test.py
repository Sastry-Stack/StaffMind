"""Seed N accounts / contacts / leads / opportunities for ONE org.

PURPOSE: a volume fixture for the Phase 11 region migration, so the
expand -> backfill -> verify -> enforce ladder can be timed and observed
against a realistic row count instead of the handful a dev database carries.

LOCAL ONLY. It refuses to run against anything that does not look like a local
database, because its whole job is to write thousands of rows.

WHY DIRECT INSERTS AND NOT THE SERVICES
---------------------------------------
The services are the right path for data a human will use; they validate,
audit, emit events and fire agent work. None of that changes what the MIGRATION
has to do, and all of it makes 2,000 rows slow enough to discourage re-running
the experiment. What matters here is the SHAPE the migration sees: the right
org, a region reference, and the NOT NULL columns satisfied.

Rows are tagged `SCALE-TEST` in their name/subject so `--purge` can remove
exactly what this script created and nothing else.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

TAG = "SCALE-TEST"

LOCAL_HINTS = ("localhost", "127.0.0.1", "pinacca-postgres", "@postgres")


def _assert_local(url: str) -> None:
    if not any(h in url for h in LOCAL_HINTS):
        sys.exit(
            "REFUSING TO RUN: the database URL does not look local.\n"
            "This script writes thousands of rows and exists for a local "
            "migration experiment only."
        )


async def _ids(conn, org_slug: str) -> dict:
    org = (await conn.execute(
        text("SELECT id FROM organizations WHERE slug = :s"), {"s": org_slug}
    )).scalar_one_or_none()
    if org is None:
        sys.exit(f"No organization with slug {org_slug!r}.")

    region = (await conn.execute(
        text("SELECT id FROM regions WHERE org_id = :o ORDER BY code LIMIT 1"),
        {"o": org},
    )).scalar_one_or_none()
    # Before the Phase 11 migration `regions` has no org_id at all; fall back so
    # the seeder works on BOTH sides of the ladder, which is the point of it.
    if region is None:
        region = (await conn.execute(
            text("SELECT id FROM regions ORDER BY code LIMIT 1")
        )).scalar_one_or_none()
    if region is None:
        sys.exit("No regions exist; seed the catalogues first.")

    owner = (await conn.execute(
        text("SELECT id FROM users WHERE org_id = :o AND is_active ORDER BY created_at LIMIT 1"),
        {"o": org},
    )).scalar_one_or_none()
    if owner is None:
        sys.exit("That org has no active user to own the records.")

    offering = (await conn.execute(
        text("SELECT id FROM service_offerings WHERE org_id = :o LIMIT 1"), {"o": org}
    )).scalar_one_or_none()

    return {"org": org, "region": region, "owner": owner, "offering": offering}


async def seed(url: str, org_slug: str, n: int) -> None:
    engine = create_async_engine(url, echo=False)
    async with engine.begin() as conn:
        ids = await _ids(conn, org_slug)
        if ids["offering"] is None:
            sys.exit("That org has no service_offering; opportunities need one.")

        run = uuid.uuid4().hex[:6]
        params = {"org": ids["org"], "region": ids["region"],
                  "owner": ids["owner"], "offering": ids["offering"],
                  "n": n, "run": run, "tag": TAG}

        await conn.execute(text(f"""
            INSERT INTO accounts (id, org_id, name, normalized_name, region_id,
                                  owner_user_id, created_at, updated_at)
            SELECT uuid_generate_v4(), :org,
                   '{TAG} Account ' || :run || '-' || g,
                   'scaletest' || :run || g,
                   :region, :owner, now(), now()
            FROM generate_series(1, :n) g
        """), params)

        # Contacts hang off the accounts just created, so the graph is realistic
        # rather than 500 orphans.
        await conn.execute(text(f"""
            INSERT INTO contacts (id, org_id, account_id, first_name, last_name,
                                  email, created_at, updated_at)
            SELECT uuid_generate_v4(), :org, a.id, 'Scale', 'Contact ' || :run,
                   'scale.' || :run || '.' || row_number() OVER () || '@example.test',
                   now(), now()
            FROM accounts a
            WHERE a.org_id = :org AND a.normalized_name LIKE 'scaletest' || :run || '%'
        """), params)

        await conn.execute(text(f"""
            INSERT INTO leads (id, org_id, subject, owner_user_id, region_id,
                               created_at, updated_at)
            SELECT uuid_generate_v4(), :org,
                   '{TAG} Lead ' || :run || '-' || g,
                   :owner, :region, now(), now()
            FROM generate_series(1, :n) g
        """), params)

        # A third of the opportunities get NO region. That is not noise: a NULL
        # `region_id` is a first-class state ("Global / Unassigned") carrying
        # most of the real book, and the migration must leave it exactly alone.
        # Seeding only region-bearing rows would hide a backfill that filled it.
        await conn.execute(text(f"""
            INSERT INTO opportunities (id, org_id, short_id, name, owner_user_id,
                                       service_offering_id, tcv_currency,
                                       region_id, stage, created_at, updated_at)
            SELECT uuid_generate_v4(), :org,
                   'ST-' || :run || '-' || g,
                   '{TAG} Opportunity ' || :run || '-' || g,
                   :owner, :offering, 'USD',
                   CASE WHEN g % 3 = 0 THEN NULL ELSE CAST(:region AS uuid) END,
                   'qualifying', now(), now()
            FROM generate_series(1, :n) g
        """), params)

        print(f"seeded {n} x 4 for org {org_slug!r} (run tag {run})")

    await engine.dispose()


async def purge(url: str) -> None:
    engine = create_async_engine(url, echo=False)
    async with engine.begin() as conn:
        # Children first: contacts reference accounts.
        for sql in (
            f"DELETE FROM contacts WHERE last_name LIKE 'Contact %' "
            f"AND account_id IN (SELECT id FROM accounts WHERE name LIKE '{TAG}%')",
            f"DELETE FROM opportunities WHERE name LIKE '{TAG}%'",
            f"DELETE FROM leads WHERE subject LIKE '{TAG}%'",
            f"DELETE FROM accounts WHERE name LIKE '{TAG}%'",
        ):
            r = await conn.execute(text(sql))
            print(f"  removed {r.rowcount}")
    await engine.dispose()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org-slug", default="pinacca")
    ap.add_argument("--count", type=int, default=500)
    ap.add_argument("--purge", action="store_true")
    args = ap.parse_args()

    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("DATABASE_URL is not set.")
    _assert_local(url)
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    url = url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")

    asyncio.run(purge(url) if args.purge else seed(url, args.org_slug, args.count))


if __name__ == "__main__":
    main()
