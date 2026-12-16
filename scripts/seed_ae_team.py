#!/usr/bin/env python3
"""Dev data: give one Head of Operations a team of their own on AE ramp & recency.

    docker compose exec -T api python scripts/seed_ae_team.py --head <email> [--member <email> ...]

"My team" on the AE ramp blocks lists the Account Executives whose
"reports to" is the signed-in person, so a Head of Operations nobody reports to
sees an empty table. This adds two dev Account Executives reporting to --head
(Nina Patel, day ~40, Days 1–90; Omar Haddad, day ~135, Days 91–180), each
with what the screens read: meetings with a source tag, open leads with
estimates, requirements with roles and positions (some won this quarter, some
open with submittals and interviews logged on the position), so every column of
the scorecard and every row of the pipeline has something in it.

--member also points an EXISTING Account Executive's "reports to" at --head
(nothing else about them is changed).

IDEMPOTENT: everything it creates is tagged "[team-seed]" (meeting subjects,
lead and requirement descriptions, event notes) and is replaced on every run.
Nothing a person created is touched. Run after scripts/seed_staffing.py. Dev only.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select

from src.db.division_scope import set_session_division
from src.db.session import get_session_factory
from src.models.account import Account
from src.models.activity_transcript import Activity, ActivityType
from src.models.lead import Lead, LeadStatus
from src.models.organization import Organization
from src.models.requirement import (
    Requirement,
    RequirementPosition,
    RequirementRole,
    RequirementRoleEvent,
)
from src.models.user import User, UserRole

STAFFING = "staffing"
TAG = "[team-seed]"
PREFIX = "[Team seed] "

D = lambda v: Decimal(str(v))  # noqa: E731

#: (email, first, last, days since hire)
AES = [
    ("nina.patel.dev@pinacca.com", "Nina", "Patel", 40),
    ("omar.haddad.dev@pinacca.com", "Omar", "Haddad", 135),
]

#: per AE: meetings (days ago, source, subject)
MEETINGS = {
    "Nina": [
        (1, "net_new_lead_list", "Cold intro: regional bank"),
        (2, "net_new_lead_list", "Discovery: insurance carrier"),
        (4, "net_new_lead_list", "Intro: retail analytics team"),
        (6, "msa_check_in", "Shadowed a quarterly review"),
        (12, "net_new_lead_list", "Cold intro: logistics platform"),
    ],
    "Omar": [
        (0, "msa_check_in", "Monthly roles review"),
        (1, "msa_new_manager", "Met the new QA director"),
        (3, "net_new_lead_list", "Intro: healthcare data team"),
        (5, "msa_check_in", "Contractor renewals check-in"),
        (9, "msa_new_manager", "Met the new cloud lead"),
        (20, "msa_check_in", "Quarterly business review"),
    ],
}

#: per AE: open leads (subject, type, est. positions, status, days ago)
LEADS = {
    "Nina": [
        ("Data engineers for the bank's lakehouse", "tm_consulting", 3, LeadStatus.ENGAGED, 2),
        ("Claims platform testers", "enterprise_account", 4, LeadStatus.NEW, 5),
        ("Head of analytics (permanent)", "full_time", 1, LeadStatus.NEW, 8),
    ],
    "Omar": [
        ("Cloud migration squad", "sow_package", 1, LeadStatus.ENGAGED, 3),
        ("QA automation contractors", "tm_consulting", 2, LeadStatus.ENGAGED, 6),
    ],
}
LEAD_EST = {
    "tm_consulting": {"est_bill_rate": 105, "est_pay_rate": 80},
    "enterprise_account": {"est_bill_rate": 82, "est_pay_rate": 63},
    "full_time": {"est_salary": 140_000, "est_fee_pct": 20},
    "sow_package": {"est_project_value": 360_000, "est_project_cost": 290_000},
}

#: per AE: requirements (title, type, stage, rates, days since released, positions)
#: a position is (outcome, days since decided or None, loss reason or None, steps)
#: where steps are (days ago, kind, round, candidates) logged ON that position.
REQS = {
    "Nina": [
        ("Lakehouse data engineers", "tm_consulting", "interviewing",
         {"bill_rate": 105, "pay_rate": 80}, 14, [
             ("won", 3, None, [(12, "submittal", None, 3), (8, "interview_completed", "first", 1),
                               (5, "interview_completed", "second", 1)]),
             ("open", None, None, [(10, "submittal", None, 2), (4, "interview_completed", "first", 1)]),
             ("open", None, None, [(6, "submittal", None, 2)]),
         ]),
        # Final interview 6 days ago and nothing decided since: feedback stall.
        ("Data engineer", "tm_consulting", "interviewing",
         {"bill_rate": 100, "pay_rate": 75}, 15, [
             ("open", None, None, [(13, "submittal", None, 2), (6, "interview_completed", "final", 1)]),
             ("open", None, None, [(13, "submittal", None, 1), (6, "interview_completed", "final", 1)]),
         ]),
        ("Claims platform QA", "enterprise_account", "submitted",
         {"bill_rate": 82, "pay_rate": 63, "vms_fee_pct": 3}, 9, [
             ("open", None, None, [(3, "submittal", None, 2)]),
             ("open", None, None, []),
         ]),
    ],
    "Omar": [
        ("QA automation contractors", "tm_consulting", "interviewing",
         {"bill_rate": 95, "pay_rate": 72}, 40, [
             ("won", 25, None, [(35, "submittal", None, 3), (30, "interview_completed", "final", 1)]),
             ("won", 6, None, [(20, "submittal", None, 2), (12, "interview_completed", "second", 1)]),
             ("lost", 10, "rate", [(22, "submittal", None, 2), (15, "interview_completed", "first", 1)]),
             ("open", None, None, [(7, "submittal", None, 2), (2, "interview_scheduled", "final", 1)]),
         ]),
        ("Director of quality engineering", "full_time", "offer",
         {"salary": 175_000, "fee_pct": 22}, 30, [
             ("won", 4, None, [(25, "submittal", None, 4), (15, "interview_completed", "final", 1)]),
         ]),
        ("Cloud migration — phase 1", "sow_package", "sourcing",
         {"project_value": 420_000, "project_cost": 336_000}, 11, [
             ("open", None, None, []),
         ]),
    ],
}


async def seed(session, head_email: str, members: list[str]) -> None:
    set_session_division(session, STAFFING)
    org = (await session.execute(select(Organization).where(Organization.slug == "pinacca"))).scalar_one()
    now = datetime.now(UTC)
    today = now.date()
    users = list((await session.execute(select(User).where(User.org_id == org.id))).scalars())
    by_email = {u.email: u for u in users}
    head = by_email.get(head_email)
    if head is None:
        raise SystemExit(f"No user {head_email!r} in this org.")
    template = by_email.get("account.manager.dev@pinacca.com")
    if template is None:
        raise SystemExit("Run scripts/seed_staffing.py first.")

    for email in members:
        m = by_email.get(email)
        if m is None:
            raise SystemExit(f"No user {email!r} in this org.")
        m.reports_to_user_id = head.id
        print(f"~ {m.first_name} {m.last_name} now reports to {head.first_name}")

    aes: dict[str, User] = {}
    for email, first, last, days in AES:
        u = by_email.get(email)
        if u is None:
            u = User(
                org_id=org.id, email=email, first_name=first, last_name=last,
                role=UserRole.ACCOUNT_MANAGER, region_id=template.region_id, division=STAFFING,
                approval_status="approved", entra_object_id=f"local-{uuid.uuid4()}", department="Staffing",
            )
            session.add(u)
            await session.flush()
            print(f"+ User {first} {last}")
        u.hire_date, u.reports_to_user_id = today - timedelta(days=days), head.id
        aes[first] = u

    # ── clear the previous run ──
    old_reqs = select(Requirement.id).where(Requirement.org_id == org.id).where(Requirement.description == TAG)
    await session.execute(delete(RequirementRoleEvent).where(RequirementRoleEvent.requirement_id.in_(old_reqs)))
    await session.execute(delete(RequirementPosition).where(RequirementPosition.requirement_id.in_(old_reqs)))
    await session.execute(delete(RequirementRole).where(RequirementRole.requirement_id.in_(old_reqs)))
    await session.execute(delete(Requirement).where(Requirement.org_id == org.id).where(Requirement.description == TAG))
    await session.execute(delete(Lead).where(Lead.org_id == org.id).where(Lead.description == TAG))
    await session.execute(delete(Activity).where(Activity.org_id == org.id).where(Activity.subject.like(f"{PREFIX}%")))

    accounts = list((await session.execute(
        select(Account).where(Account.org_id == org.id).where(Account.is_deleted.is_(False)).order_by(Account.name)
    )).scalars())
    if not accounts:
        raise SystemExit("No Talent Solutions accounts — run scripts/seed_staffing.py first.")
    acct = lambda i: accounts[i % len(accounts)]  # noqa: E731

    nums = (await session.execute(select(Requirement.short_id).where(Requirement.org_id == org.id))).scalars().all()
    next_num = max([int(str(s).split("-", 1)[1]) for s in nums if str(s).split("-", 1)[-1].isdigit()] or [0]) + 1

    n_meet = n_lead = n_req = 0
    for k, (first, ae) in enumerate(aes.items()):
        for days, source, subject in MEETINGS[first]:
            session.add(Activity(
                org_id=org.id, division=STAFFING, activity_type=ActivityType.MEETING,
                occurred_at=now - timedelta(days=days, hours=3), subject=PREFIX + subject,
                account_id=acct(k + days).id, owner_user_id=ae.id, owner_role="account_manager",
                meeting_source=source, extracted_by_agent=False,
                pain_points="Hiring is too slow" if source == "net_new_lead_list" else None,
            ))
            n_meet += 1
        for i, (subject, typ, est, status, days) in enumerate(LEADS[first]):
            created = now - timedelta(days=days)
            session.add(Lead(
                org_id=org.id, division=STAFFING, subject=subject, account_id=acct(k * 3 + i).id,
                staffing_type=typ, lead_origin="sales_outreach", estimated_positions=est, status=status,
                owner_user_id=ae.id, region_id=ae.region_id, description=TAG,
                created_at=created, updated_at=created,
                **{f: D(v) for f, v in LEAD_EST[typ].items()},
            ))
            n_lead += 1
        for i, (title, typ, stage, rates, released, seats) in enumerate(REQS[first]):
            created = now - timedelta(days=released)
            status = "open" if any(o == "open" for o, *_ in seats) else "closed"
            closed = (now - timedelta(days=min(d for _, d, *_ in seats if d is not None))) if status == "closed" else None
            money = {f: D(v) for f, v in rates.items()}
            req = Requirement(
                org_id=org.id, division=STAFFING, short_id=f"REQ-{next_num:04d}", title=title, staffing_type=typ,
                account_id=acct(k * 2 + i + 1).id, owner_user_id=ae.id, region_id=ae.region_id,
                description=TAG, status=status, stage=stage, closed_at=closed,
                start_date=today + timedelta(days=14), duration_months=None if typ == "full_time" else 12,
                created_at=created, updated_at=created, **money,
            )
            next_num += 1
            session.add(req)
            await session.flush()
            role = RequirementRole(
                org_id=org.id, requirement_id=req.id, seq=1, title=title, staffing_type=typ, stage=stage,
                status=status, closed_at=closed, start_date=req.start_date, duration_months=req.duration_months,
                created_at=created, updated_at=created, **money,
            )
            session.add(role)
            await session.flush()
            for seq, (outcome, decided, reason, steps) in enumerate(seats, start=1):
                when = now - timedelta(days=decided) if decided is not None else None
                # A won seat starts the day it was won, so it is already in the weekly GP run-rate.
                start = when.date() if outcome == "won" and when else None
                pos = RequirementPosition(
                    org_id=org.id, requirement_id=req.id, role_id=role.id, seq=seq, outcome=outcome,
                    decided_by_user_id=ae.id if when else None, decided_at=when,
                    loss_reason=reason, outcome_reason="Lost on rate" if reason else None,
                    start_date=start,
                    end_date=(start + timedelta(days=365)) if start and typ != "full_time" else None,
                )
                session.add(pos)
                await session.flush()
                for days_ago, kind, rnd, n in steps:
                    session.add(RequirementRoleEvent(
                        org_id=org.id, division=STAFFING, requirement_id=req.id, role_id=role.id,
                        position_id=pos.id, kind=kind, occurred_on=today - timedelta(days=days_ago),
                        candidates=n if kind == "submittal" else 1, interview_round=rnd,
                        note=TAG, logged_by_user_id=ae.id,
                    ))
            n_req += 1
    await session.commit()
    print(f"Team seed done for {head.first_name}: {len(aes)} Account Executives, "
          f"{n_meet} meetings, {n_lead} leads, {n_req} requirements.")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--head", required=True, help="email of the Head of Operations the team reports to")
    ap.add_argument("--member", action="append", default=[], help="an existing Account Executive to add")
    args = ap.parse_args()
    async with get_session_factory()() as session:
        await seed(session, args.head, args.member)


if __name__ == "__main__":
    asyncio.run(main())
