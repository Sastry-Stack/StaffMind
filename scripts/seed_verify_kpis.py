#!/usr/bin/env python3
"""LOCAL-ONLY seed for hand-verifying two 2026-12-09 fixes.

Creates, in the `pinacca` dev org:
  * decided opportunities (WON + LOST), closed TODAY so they fall inside the
    month / quarter / year windows the Opportunities win-rate tile uses --
    without them the tile reads 0% and its drill has nothing to land on;
  * 60+ activities spread across the last ~40 days, so the Activities
    calendar proves it is showing more than the old silent 50.

Idempotent: every row is tagged and re-running top-ups rather than doubling.
Pass --undo to remove exactly what this script created and nothing else.

Refuses to run against anything but a local database -- this is verification
scaffolding, never something to point at dev or prod.

    python scripts/seed_verify_kpis.py
    python scripts/seed_verify_kpis.py --undo
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select

from src.db.session import get_session_factory
from src.models.account import Account
from src.models.activity_transcript import Activity, ActivityType
from src.models.opportunity import (
    ClosedLostReason, CloseOutcome, Opportunity, OppStage,
)
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.models.user import User

# Every row this script writes carries one of these, so --undo can be exact.
TAG_OPP = "[kpi-verify]"
TAG_ACT = "[kpi-verify]"

WON_NAMES = [
    "Integration platform rollout", "Data lakehouse migration",
    "Agentic support desk", "Legacy ESB decommission",
    "Partner API gateway", "Procurement automation",
    "Claims triage copilot", "Warehouse telemetry pipeline",
    "Identity consolidation", "Regulatory reporting refresh",
    "Customer 360 build", "Field service scheduling",
]
LOST_NAMES = [
    "Marketing data platform", "ERP interface refresh",
    "Contact centre analytics", "Supplier portal rebuild",
    "Billing reconciliation engine", "Network observability",
    "HR systems integration", "Document AI pilot",
    "Inventory forecasting", "Payments orchestration",
    "Loyalty platform", "Quote configurator",
    "Compliance evidence store", "Asset tracking rollout",
    "Mobile onboarding app", "Fraud scoring service",
    "Chat deflection assistant", "Returns automation",
]
ACTIVITY_SUBJECTS = [
    "Discovery call", "Architecture deep-dive", "Commercial review",
    "Stakeholder intro", "Technical Q&A", "Proposal walkthrough",
    "Security questionnaire", "Pricing discussion", "Scope workshop",
    "Executive check-in", "Reference call", "Kick-off planning",
    "Status update", "Risk review", "Integration design session",
]
ACTIVITY_TYPES = [
    ActivityType.MEETING, ActivityType.CALL, ActivityType.EMAIL,
    ActivityType.NOTE, ActivityType.CHAT,
]


# A region deliberately left EMPTY -- no deals, no targets, no actuals. It
# exists so the Forecast region filter can be exercised on the case that
# used to trap the page: pick a region with no numbers and the boundary
# swaps in an empty state. Every seeded region in this org carries 140+
# deals, so without this there is nothing to reproduce with.
EMPTY_REGION_NAME = "Antarctica (test — no data)"
EMPTY_REGION_CODE = "ZZ-TEST"


async def _ensure_empty_region(session, org) -> tuple[Region, bool]:
    existing = (await session.execute(
        select(Region).where(Region.org_id == org.id)
        .where(Region.code == EMPTY_REGION_CODE)
    )).scalar_one_or_none()
    if existing is not None:
        return existing, False
    region = Region(
        org_id=org.id, code=EMPTY_REGION_CODE,
        name=EMPTY_REGION_NAME, default_currency="USD", is_active=True,
    )
    session.add(region)
    await session.flush()
    return region, True


def _assert_local(url: str) -> None:
    """This script WRITES. It runs against a local database or not at all.

    Dev is read-only by standing instruction and prod is prod; a seeding
    script that can be pointed at either by an unset env var is an accident
    waiting to happen, so the check is here rather than in a comment.
    """
    low = url.lower()
    local_host = any(h in low for h in ("localhost", "127.0.0.1", "@postgres", "@db:"))
    remote_smell = any(h in low for h in (
        "azure", "amazonaws", "staffmind", "pinacca.app", ".database.", "rds."))
    if remote_smell or not local_host:
        print("REFUSED: this seeder only runs against a local database.")
        print(f"  DATABASE_URL points at: {url.split('@')[-1][:60]}")
        raise SystemExit(2)


async def _context(session):
    org = (await session.execute(
        select(Organization).where(Organization.slug == "pinacca")
    )).scalar_one_or_none()
    if org is None:
        print("REFUSED: no 'pinacca' org — run `make seed-dev` first.")
        raise SystemExit(2)

    accounts = (await session.execute(
        select(Account).where(Account.org_id == org.id)
        .where(Account.is_deleted.is_(False)).limit(40)
    )).scalars().all()
    # IDs only, deliberately. This local database still holds at least one
    # user whose `role` ("account_manager") predates the current UserRole
    # enum, and loading the ORM object raises LookupError on it. The seeder
    # only ever needs an owner id, so it never has to decode the column.
    users = [r[0] for r in (await session.execute(
        select(User.id).where(User.org_id == org.id).where(User.is_active.is_(True))
    )).all()]
    offerings = (await session.execute(
        select(ServiceOffering).where(ServiceOffering.org_id == org.id)
    )).scalars().all()
    if not (accounts and users and offerings):
        print(f"REFUSED: org is not seeded (accounts={len(accounts)} "
              f"users={len(users)} offerings={len(offerings)}).")
        raise SystemExit(2)
    return org, accounts, users, offerings


async def undo(session) -> None:
    org, *_ = await _context(session)
    opps = (await session.execute(
        select(Opportunity).where(Opportunity.org_id == org.id)
        .where(Opportunity.name.like(f"%{TAG_OPP}%"))
    )).scalars().all()
    opp_ids = [o.id for o in opps]
    # BOTH deletes are counted. Reporting only the second one said "0
    # activities" while the first had just removed 65 of them -- a cleanup
    # that understates what it deleted is worse than one that says nothing.
    n_act = 0
    if opp_ids:
        n_act += (await session.execute(
            delete(Activity).where(Activity.opportunity_id.in_(opp_ids))
        )).rowcount or 0
    n_act += (await session.execute(
        delete(Activity).where(Activity.org_id == org.id)
        .where(Activity.subject.like(f"%{TAG_ACT}%"))
    )).rowcount or 0
    for o in opps:
        await session.delete(o)

    # The empty region is a CATALOG row, and catalog entities may be removed
    # when unused (CLAUDE.md rule 13). Checked, not assumed: if anything has
    # since been filed against it, it stays and the script says so rather
    # than cascading a delete through real records.
    region = (await session.execute(
        select(Region).where(Region.org_id == org.id)
        .where(Region.code == EMPTY_REGION_CODE)
    )).scalar_one_or_none()
    region_note = "no empty region to remove"
    if region is not None:
        used = (await session.execute(
            select(func.count()).select_from(Opportunity)
            .where(Opportunity.region_id == region.id)
        )).scalar_one()
        if used:
            region_note = (f"KEPT {EMPTY_REGION_NAME!r} — {used} opportunit"
                           f"{'y' if used == 1 else 'ies'} now reference it")
        else:
            await session.delete(region)
            region_note = f"removed region {EMPTY_REGION_NAME!r}"

    await session.commit()
    print(f"removed {len(opps)} opportunities and {n_act} activities; {region_note}")


async def seed(session, n_won: int, n_lost: int, n_activities: int,
               same_day: date | None = None) -> None:
    org, accounts, users, offerings = await _context(session)
    rng = random.Random(20261209)

    region, fresh = await _ensure_empty_region(session, org)
    print(('+ ' if fresh else '. ') + f'empty region {EMPTY_REGION_NAME!r}'
          + ('' if fresh else ' already present'))

    now = datetime.now(UTC)

    have = (await session.execute(
        select(func.count()).select_from(Opportunity)
        .where(Opportunity.org_id == org.id)
        .where(Opportunity.name.like(f"%{TAG_OPP}%"))
    )).scalar_one()
    seq = (await session.execute(
        select(func.count()).select_from(Opportunity)
        .where(Opportunity.org_id == org.id)
    )).scalar_one()

    made = []
    # Compare against what this script can ACTUALLY make, not what was asked
    # for: the name lists are finite, so `--lost 20` against 18 names made the
    # target unreachable and the "already present" guard never fired. Every
    # re-run then seeded another full batch and silently doubled the book.
    can_make = min(n_won, len(WON_NAMES)) + min(n_lost, len(LOST_NAMES))
    if have >= can_make:
        print(f". {have} tagged opportunities already present — skipping")
    else:
        plan = ([(CloseOutcome.WON, n) for n in WON_NAMES[:n_won]]
                + [(CloseOutcome.LOST, n) for n in LOST_NAMES[:n_lost]])
        for i, (outcome, base) in enumerate(plan, start=1):
            acct = rng.choice(accounts)
            owner_id = rng.choice(users)
            off = rng.choice(offerings)
            # Decided within the last few days so the row sits inside the
            # month window as well as quarter and year — all three period
            # tabs on the strip then have something to show.
            decided_at = now - timedelta(days=rng.randint(0, 5),
                                         hours=rng.randint(0, 20))
            tcv = Decimal(str(rng.randrange(40_000, 900_000, 5_000)))
            opp = Opportunity(
                id=uuid.uuid4(), org_id=org.id,
                short_id=f"OPP-{seq + i:05d}",
                name=f"{base} — {acct.name[:28]} {TAG_OPP}",
                account_id=acct.id,
                owner_user_id=owner_id,
                service_offering_id=off.id,
                region_id=getattr(acct, "region_id", None),
                stage=OppStage.CLOSING,
                stage_changed_at=decided_at,
                probability_pct=100 if outcome == CloseOutcome.WON else 0,
                tcv_amount=tcv,
                tcv_currency="USD",
                expected_close_date=decided_at.date(),
                close_outcome=outcome,
                close_outcome_at=decided_at,
            )
            if outcome == CloseOutcome.LOST:
                # A lost deal without a reason is not a realistic row, and the
                # field is a real enum (`closed_lost_reason`), not free text.
                opp.closed_lost_reason = rng.choice([
                    ClosedLostReason.PRICE, ClosedLostReason.COMPETITION,
                    ClosedLostReason.BUDGET, ClosedLostReason.PROJECT_CANCELLED,
                ])
            session.add(opp)
            made.append(opp)
        await session.flush()
        print(f"+ {sum(1 for o in made if o.close_outcome == CloseOutcome.WON)} won, "
              f"{sum(1 for o in made if o.close_outcome == CloseOutcome.LOST)} lost")

    # ── Activities ────────────────────────────────────────────────────────
    have_act = (await session.execute(
        select(func.count()).select_from(Activity)
        .where(Activity.org_id == org.id)
        .where(Activity.subject.like(f"%{TAG_ACT}%"))
    )).scalar_one()
    todo = max(0, n_activities - have_act)
    if not todo:
        print(f". {have_act} tagged activities already present — skipping")
    else:
        anchors = made or (await session.execute(
            select(Opportunity).where(Opportunity.org_id == org.id)
            .where(Opportunity.is_deleted.is_(False)).limit(30)
        )).scalars().all()
        for i in range(todo):
            if same_day:
                # Everything on ONE date, staggered through the working day.
                # This is the sharper proof of the fetch fix: under the old
                # `page_size` typo the server returned 50 rows for the WHOLE
                # dataset, so no single day could ever show more than 50 --
                # a day cell holding 60 is impossible unless the fetch is
                # really unbounded.
                base = datetime.combine(same_day, datetime.min.time(), tzinfo=UTC)
                when = base + timedelta(minutes=7 * 60 + (i * 11) % (11 * 60),
                                        seconds=rng.randint(0, 59))
            else:
                # Spread across ~40 days so the calendar has several populated
                # months and the month-to-month arrows show real movement.
                when = now - timedelta(days=rng.randint(0, 40),
                                   hours=rng.randint(0, 23),
                                   minutes=rng.randint(0, 59))
            anchor = rng.choice(anchors) if anchors else None
            acct_id = getattr(anchor, "account_id", None) if anchor else rng.choice(accounts).id
            session.add(Activity(
                id=uuid.uuid4(), org_id=org.id,
                activity_type=rng.choice(ACTIVITY_TYPES).value,
                subject=f"{rng.choice(ACTIVITY_SUBJECTS)} #{have_act + i + 1} {TAG_ACT}",
                body="Seeded locally to verify the Activities calendar is not capped.",
                occurred_at=when,
                opportunity_id=getattr(anchor, "id", None) if anchor else None,
                account_id=acct_id,
                extracted_by_agent=False,
            ))
        print(f"+ {todo} activities")

    await session.commit()

    # ── What the screens should now show ──────────────────────────────────
    won = (await session.execute(
        select(func.count()).select_from(Opportunity)
        .where(Opportunity.org_id == org.id)
        .where(Opportunity.is_deleted.is_(False))
        .where(Opportunity.close_outcome == CloseOutcome.WON)
        .where(Opportunity.close_outcome_at >= now - timedelta(days=90))
    )).scalar_one()
    decided = (await session.execute(
        select(func.count()).select_from(Opportunity)
        .where(Opportunity.org_id == org.id)
        .where(Opportunity.is_deleted.is_(False))
        .where(Opportunity.close_outcome.in_(
            [CloseOutcome.WON, CloseOutcome.LOST]))
        .where(Opportunity.close_outcome_at >= now - timedelta(days=90))
    )).scalar_one()
    acts = (await session.execute(
        select(func.count()).select_from(Activity)
        .where(Activity.org_id == org.id)
    )).scalar_one()

    print()
    print("Expect to see:")
    rate = f"{round(won / decided * 100, 1)}%" if decided else "0%"
    print(f"  Opportunities -> Win rate this quarter : {rate} "
          f"({won} won of {decided} decided, last 90d)")
    print(f"     clicking it should land on {decided} deals, not Revenue Attainment")
    print(f"  Activities    -> total activities      : {acts}")
    print("     the chip count and calendar should both exceed 50")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--undo", action="store_true", help="remove what this seeded")
    ap.add_argument("--won", type=int, default=9)
    ap.add_argument("--lost", type=int, default=20)
    ap.add_argument("--activities", type=int, default=65)
    ap.add_argument(
        "--same-day", nargs="?", const="today", default=None,
        metavar="YYYY-MM-DD",
        help="Put every activity on ONE date (default today), so a single "
             "calendar cell holds them all.")
    args = ap.parse_args()

    url = os.environ.get("DATABASE_URL", "")
    if not url:
        print("REFUSED: DATABASE_URL is not set.")
        raise SystemExit(2)
    _assert_local(url)

    factory = get_session_factory()
    async with factory() as session:
        if args.undo:
            await undo(session)
        else:
            day = None
            if args.same_day:
                day = (date.today() if args.same_day == 'today'
                       else date.fromisoformat(args.same_day))
            await seed(session, args.won, args.lost, args.activities, day)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
