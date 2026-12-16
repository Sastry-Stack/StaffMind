#!/usr/bin/env python3
"""Dev data for AE ramp & recency (0113) — run AFTER scripts/seed_staffing.py.

    docker compose exec -T api python scripts/seed_ae_ramp.py

Gives the seeded Talent Solutions team what the new screens read:
  * hire dates + "reports to" (Arjun Kumar → day 112, Days 91–180; a second
    Account Executive, Jordan Vance, at day 38 with no deals yet);
  * meetings with a source tag over the last two weeks;
  * submittals and client interviews on Arjun's open roles — one role left
    with no submittal (role aging) and one with a stalled interview;
  * start/end dates on won seats so one rolls off inside 30 days.

IDEMPOTENT: its own meetings carry the subject prefix "[Ramp seed]" and its
events the note "[ramp-seed]"; both are replaced on every run. Nothing a
person created is touched. Dev only.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update

from src.db.division_scope import set_session_division
from src.db.session import get_session_factory
from src.models.activity_transcript import Activity, ActivityType
from src.models.organization import Organization
from src.models.requirement import (
    Requirement,
    RequirementPosition,
    RequirementRole,
    RequirementRoleEvent,
)
from src.models.user import User, UserRole

STAFFING = "staffing"
TAG = "[ramp-seed]"
PREFIX = "[Ramp seed] "


async def seed(session) -> None:
    set_session_division(session, STAFFING)
    org = (await session.execute(select(Organization).where(Organization.slug == "pinacca"))).scalar_one()
    today = datetime.now(UTC).date()
    now = datetime.now(UTC)

    def user(email: str) -> User | None:
        return next((u for u in users if u.email == email), None)

    users = list((await session.execute(select(User).where(User.org_id == org.id))).scalars())
    head = user("staffing.head.dev@pinacca.com")
    arjun = user("account.manager.dev@pinacca.com")
    if head is None or arjun is None:
        raise SystemExit("Run scripts/seed_staffing.py first.")

    jordan = user("jordan.vance.dev@pinacca.com")
    if jordan is None:
        jordan = User(
            org_id=org.id, email="jordan.vance.dev@pinacca.com", first_name="Jordan", last_name="Vance",
            role=UserRole.ACCOUNT_MANAGER, region_id=arjun.region_id, division=STAFFING,
            approval_status="approved", entra_object_id=f"local-{uuid.uuid4()}", department="Staffing",
        )
        session.add(jordan)
        await session.flush()
        print("+ User Jordan Vance")
    arjun.hire_date, arjun.reports_to_user_id = today - timedelta(days=112), head.id
    jordan.hire_date, jordan.reports_to_user_id = today - timedelta(days=38), head.id
    meera = user("meera.shah.staffing@pinacca.com")
    if meera is not None:
        meera.hire_date, meera.reports_to_user_id = today - timedelta(days=158), head.id
    seed_owners = [u.id for u in users if u.email in (
        "account.manager.dev@pinacca.com", "meera.shah.staffing@pinacca.com",
        "david.lee.staffing@pinacca.com", "staffing.head.dev@pinacca.com",
    )]

    # ── meetings ──
    await session.execute(delete(Activity).where(Activity.org_id == org.id).where(Activity.subject.like(f"{PREFIX}%")))
    accts = [
        r[0] for r in (await session.execute(
            select(Requirement.account_id).where(Requirement.org_id == org.id).where(Requirement.is_deleted.is_(False))
        )).all()
    ]
    acct = accts[0] if accts else None
    if acct is None:
        raise SystemExit("No Staffing requirements found — run scripts/seed_staffing.py first.")
    plan = [
        (arjun, 2, "net_new_lead_list", "Intro with a new data team"),
        (arjun, 1, "msa_check_in", "Quarterly check-in"),
        (arjun, 3, "msa_check_in", "Roles review"),
        (arjun, 9, "msa_new_manager", "Met the new mainframe lead"),
        (jordan, 1, "net_new_lead_list", "Cold intro: logistics firm"),
        (jordan, 2, "net_new_lead_list", "Cold intro: health network"),
        (jordan, 3, "net_new_lead_list", "Discovery: fintech"),
        (jordan, 4, "net_new_lead_list", "Discovery: retailer"),
        (jordan, 5, "msa_check_in", "Shadowed an account review"),
    ]
    for who, days, source, subject in plan:
        session.add(Activity(
            org_id=org.id, division=STAFFING, activity_type=ActivityType.MEETING,
            occurred_at=now - timedelta(days=days, hours=2), subject=PREFIX + subject,
            account_id=acct, owner_user_id=who.id, owner_role=getattr(who.role, "value", who.role),
            meeting_source=source, extracted_by_agent=False,
            pain_points="Hiring is too slow" if source == "net_new_lead_list" else None,
        ))

    # ── submittals & interviews on Arjun's open roles ──
    await session.execute(
        delete(RequirementRoleEvent).where(RequirementRoleEvent.org_id == org.id).where(RequirementRoleEvent.note == TAG)
    )
    roles = list((await session.execute(
        select(RequirementRole, Requirement)
        .join(Requirement, Requirement.id == RequirementRole.requirement_id)
        .where(Requirement.org_id == org.id)
        .where(Requirement.owner_user_id.in_(seed_owners))
        .where(Requirement.is_deleted.is_(False))
        .where(RequirementRole.status == "open")
        .order_by(RequirementRole.created_at)
    )).all())
    for i, (role, _req) in enumerate(roles):
        if i == 0:
            # Left alone, released 11 days ago: role aging.
            role.created_at = now - timedelta(days=11)
            continue
        ev = lambda kind, d, n, rnd=None: RequirementRoleEvent(  # noqa: E731
            org_id=org.id, division=STAFFING, requirement_id=role.requirement_id, role_id=role.id,
            kind=kind, occurred_on=today - timedelta(days=d), candidates=n, interview_round=rnd,
            note=TAG, logged_by_user_id=arjun.id,
        )
        session.add(ev("submittal", 12, 3))
        if i == 1:
            # Final interview 6 days ago, no decision: feedback stall.
            session.add(ev("interview_completed", 6, 2, "final"))
            role.stage = "interviewing"
        elif i == 2:
            session.add(ev("interview_completed", 12, 1, "first"))
            role.stage = "interviewing"
        else:
            role.stage = "submitted"

    # ── one won seat rolls off inside 30 days ──
    won = (await session.execute(
        select(RequirementPosition, RequirementRole)
        .join(RequirementRole, RequirementRole.id == RequirementPosition.role_id)
        .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
        .where(RequirementPosition.org_id == org.id)
        .where(Requirement.is_deleted.is_(False))
        .where(Requirement.owner_user_id.in_(seed_owners))
        .where(RequirementPosition.outcome == "won")
        .where(RequirementRole.staffing_type.in_(("tm_consulting", "enterprise_account")))
        .order_by(RequirementPosition.id)
        .limit(1)
    )).first()
    if won:
        pos, _role = won
        await session.execute(
            update(RequirementPosition).where(RequirementPosition.id == pos.id).values(
                start_date=today - timedelta(days=150), end_date=today + timedelta(days=24)
            )
        )
    await session.commit()
    print(f"AE ramp seed done: {len(plan)} meetings, {max(len(roles) - 1, 0)} roles with events.")


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        await seed(session)


if __name__ == "__main__":
    asyncio.run(main())
