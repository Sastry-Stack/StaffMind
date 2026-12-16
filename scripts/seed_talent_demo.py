#!/usr/bin/env python3
"""Talent Solutions demo data — a fresh, realistic book for the AE ramp demo.

    docker compose exec -T api python scripts/seed_talent_demo.py --wipe \
        [--second-head <email>] [--member <email> ...]
    docker compose exec -T api python scripts/seed_talent_demo.py --reset-users

--reset-users (implies --wipe) also DELETES EVERY Talent Solutions user in
EVERY organisation, after wiping every organisation's Talent Solutions
records, and builds the team below from scratch: the three roles only - Head
of Operations (full access), Account Executive (moderate) and Recruiter (less)
- in two teams, each Head with the AEs and Recruiters who report to them.
"Delete" is the product's SOFT delete (`is_deleted` + inactive): a hard delete
is refused by the database because it would rewrite append-only audit rows, and
a soft-deleted user is gone from sign-in, Settings and every picker. A user
whose email belongs to the new team (the three dev sign-ins among them) is
restored and reshaped instead of duplicated. Services users and data are
untouched.

--wipe first DELETES every Talent Solutions business record in the org:
accounts, contacts, leads, requirements (roles, positions, submittal and
interview steps, recruiter assignments), meetings/calls/emails, tasks and
company research. Users, logins, settings, benchmarks, Today layouts and ALL
Services data are kept. Audit rows are append-only and stay as history. Take a
backup first (pg_dump); this refuses to run unless APP_ENV=development.

Then it builds, deterministically (same data on every run):
  * 30 client companies (fictional names) with MSA / pursued / connect status;
  * ~80 client contacts, hiring managers marked;
  * ~60 leads across every type, status, owner and origin, with estimates;
  * ~36 requirements holding ~55 roles and ~130 positions — won (start/end
    dates), lost (with a countable reason) and open — each position carrying
    its own submittal → interview steps, recruiters assigned to roles;
  * ~170 meetings (source-tagged, pain points, upcoming projects), calls and
    emails over the last four months.
The Account Executives are shaped to tell the ramp story: Jordan Vance and Nina
Patel (Days 1–90, hunting, no or one deal), Arjun Kumar and Omar Haddad (Days
91–180, converting), Meera Shah (Days 91–180, gone quiet), Daniel Okafor (Days
181+, full run-rate). Kavya Rao (the dev Head of Operations) manages Jordan,
Arjun, Meera and Daniel. Nina and Omar report to --second-head when given (so
a second Head of Operations has a "My team" of their own), else to Kavya.
--member gives an EXISTING Account Executive a small, steady book and points
their "reports to" at that second head; their hire date is left as it is.
Real people are only ever named on the command line, never in this file.
The attention queue gets every alert type: role aging, feedback stall,
roll-off, AE gone quiet.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text

from src.core.config import get_settings
from src.db.division_scope import set_session_division
from src.db.session import get_session_factory
from src.models.account import Account
from src.models.activity_transcript import Activity, ActivityType
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.industry_type import IndustryType
from src.models.lead import Lead, LeadStatus
from src.models.organization import Organization
from src.models.region import Region
from src.models.requirement import (
    Requirement,
    RequirementPosition,
    RequirementRole,
    RequirementRoleEvent,
    RoleAssignment,
)
from src.models.user import User, UserRole
from src.services.account_service import normalize_name

STAFFING = "staffing"
R = random.Random(20261208)
NOW = datetime.now(UTC).replace(microsecond=0)
TODAY = NOW.date()


def ago(days: float, hour: int = 10) -> datetime:
    d = NOW - timedelta(days=days)
    d = d.replace(hour=hour, minute=R.choice((0, 15, 30, 45)), second=0)
    # Never later than now: a meeting "today at 3pm" logged at 1pm is a future
    # meeting, and nothing counts those.
    if d > NOW - timedelta(minutes=30):
        d = NOW - timedelta(minutes=R.randint(30, 240))
    return d


def money(v: float) -> Decimal:
    return Decimal(str(round(v, 2)))


# ─────────────────────────────────────────────────────────────── people
HEADS = {"kavya": "staffing.head.dev@pinacca.com"}
#: --reset-users builds the whole team from these (fictional people).
HEAD_PEOPLE = {
    "kavya": ("staffing.head.dev@pinacca.com", "Kavya", "Rao"),
    "marcus": ("marcus.bennett.dev@pinacca.com", "Marcus", "Bennett"),
}
#: (email, first, last, manager key, days since hire)
RECRUITER_PEOPLE = [
    ("recruiter.dev@pinacca.com", "Priya", "Raman", "kavya", 300),
    ("david.lee.staffing@pinacca.com", "David", "Lee", "kavya", 210),
    ("neha.sharma.dev@pinacca.com", "Neha", "Sharma", "second", 160),
    ("sam.ortiz.dev@pinacca.com", "Sam", "Ortiz", "second", 75),
]
#: key: (email, first, last, days since hire or None = leave as is, manager key, profile)
AES = {
    "jordan": ("jordan.vance.dev@pinacca.com", "Jordan", "Vance", 38, "kavya", "hunter"),
    "nina": ("nina.patel.dev@pinacca.com", "Nina", "Patel", 44, "second", "hunter"),
    "arjun": ("account.manager.dev@pinacca.com", "Arjun", "Kumar", 112, "kavya", "converter"),
    "omar": ("omar.haddad.dev@pinacca.com", "Omar", "Haddad", 135, "second", "converter"),
    "meera": ("meera.shah.staffing@pinacca.com", "Meera", "Shah", 158, "kavya", "quiet"),
    "daniel": ("daniel.okafor.dev@pinacca.com", "Daniel", "Okafor", 240, "kavya", "veteran"),
}
RECRUITERS = [p[0] for p in RECRUITER_PEOPLE]

# ─────────────────────────────────────────────────────────────── companies
#: (name, industry, city, state, agreement, months the MSA has left or None)
COMPANIES = [
    ("Northwind Logistics", "Transportation & Logistics", "Dallas", "TX", "msa_active", 14),
    ("Bluestone Financial", "Banking & Financial Services", "Charlotte", "NC", "msa_active", 2),
    ("Harborview Health System", "Healthcare", "Boston", "MA", "msa_active", 20),
    ("Crestline Insurance Group", "Insurance", "Hartford", "CT", "msa_active", 9),
    ("Summit Ridge Energy", "Energy & Utilities", "Houston", "TX", "msa_active", 11),
    ("Lakeshore Retail Co.", "Retail", "Chicago", "IL", "msa_active", 1),
    ("Pinecrest Pharmaceuticals", "Life Sciences", "Princeton", "NJ", "msa_active", 16),
    ("Ironbridge Manufacturing", "Manufacturing", "Detroit", "MI", "msa_active", 7),
    ("Silverline Telecom", "Telecommunications", "Atlanta", "GA", "msa_active", 24),
    ("Redwood Analytics", "Technology", "San Jose", "CA", "msa_active", 5),
    ("Meridian Credit Union", "Banking & Financial Services", "Columbus", "OH", "msa_active", 13),
    ("Granite State Mutual", "Insurance", "Manchester", "NH", "msa_active", 18),
    ("Clearwater Foods", "Consumer Goods", "Minneapolis", "MN", "msa_active", 3),
    ("Evergreen University Health", "Healthcare", "Seattle", "WA", "msa_active", 10),
    ("Cobalt Aerospace", "Aerospace & Defense", "Phoenix", "AZ", "msa_active", 22),
    ("Westfield Capital Partners", "Banking & Financial Services", "New York", "NY", "msa_active", 8),
    ("Brightpath Education", "Education", "Austin", "TX", "previously_pursued", None),
    ("Oakmont Hospitality", "Hospitality", "Orlando", "FL", "previously_pursued", None),
    ("Trident Marine Systems", "Aerospace & Defense", "Norfolk", "VA", "previously_pursued", None),
    ("Sterling Legal Services", "Professional Services", "Philadelphia", "PA", "previously_pursued", None),
    ("Horizon Freight Lines", "Transportation & Logistics", "Memphis", "TN", "personal_connect", None),
    ("Cascade Software Labs", "Technology", "Portland", "OR", "personal_connect", None),
    ("Keystone Utilities", "Energy & Utilities", "Pittsburgh", "PA", "personal_connect", None),
    ("Bayside Medical Devices", "Life Sciences", "San Diego", "CA", "personal_connect", None),
    ("Riverbend Automotive", "Manufacturing", "Nashville", "TN", "none", None),
    ("Starling Media Group", "Media & Entertainment", "Los Angeles", "CA", "none", None),
    ("Copperfield Mining", "Mining & Materials", "Denver", "CO", "none", None),
    ("Willow Creek Senior Living", "Healthcare", "Tampa", "FL", "none", None),
    ("Atlas Payments", "Technology", "Jersey City", "NJ", "none", None),
    ("Fairhaven County Government", "Public Sector", "Richmond", "VA", "none", None),
]

FIRST = ["Rachel", "Marcus", "Priya", "Daniel", "Sofia", "Kevin", "Aisha", "Thomas", "Linda", "Carlos",
         "Hannah", "Victor", "Emily", "Brian", "Grace", "Raj", "Olivia", "Samuel", "Natalie", "Ethan",
         "Monica", "Patrick", "Leah", "Andre", "Julia", "Gregory", "Fatima", "Steven", "Chloe", "Jason",
         "Anita", "Robert", "Megan", "Hector", "Diana", "Paul", "Yuki", "Derek", "Laura", "Imran"]
LAST = ["Mitchell", "Chen", "Ramirez", "Patel", "Johnson", "Okafor", "Nguyen", "Sullivan", "Brennan",
        "Alvarez", "Kowalski", "Murphy", "Hughes", "Fischer", "Bennett", "Iyer", "Carter", "Moreno",
        "Walsh", "Thompson", "Hoffman", "Delgado", "Foster", "Rahman", "Gallagher", "Price", "Santos",
        "Harper", "Lindqvist", "Coleman"]
HM_TITLES = [("VP of Engineering", "Engineering"), ("Director, Data Platforms", "Data & Analytics"),
             ("IT Director", "Information Technology"), ("Head of QA", "Quality Engineering"),
             ("Director of Cloud Infrastructure", "Infrastructure"), ("CIO", "Information Technology"),
             ("Director, Application Development", "Engineering"), ("Head of Security", "Cybersecurity")]
OTHER_TITLES = [("Talent Acquisition Manager", "Human Resources"), ("Procurement Manager", "Procurement"),
                ("Vendor Management Lead", "Procurement"), ("Program Manager", "PMO"),
                ("Senior HR Business Partner", "Human Resources")]

# ─────────────────────────────────────────────────────────────── work
ROLE_TITLES = {
    "tm_consulting": ["Java Developer", "Senior .NET Developer", "Data Engineer", "Cloud DevOps Engineer",
                      "QA Automation Engineer", "Salesforce Developer", "React Front-End Developer",
                      "Python Developer", "Business Analyst", "Scrum Master", "ServiceNow Developer",
                      "Mainframe COBOL Developer", "Network Engineer", "Site Reliability Engineer"],
    "enterprise_account": ["Contract Software Engineer", "Help Desk Analyst", "Contract QA Analyst",
                           "Desktop Support Technician", "Contract Data Analyst", "Project Coordinator"],
    "full_time": ["Engineering Manager", "Director of Data Engineering", "Principal Architect",
                  "Head of Cybersecurity", "Senior Product Manager", "IT Operations Manager"],
    "sow_package": ["Cloud migration — phase 1", "Data warehouse modernization", "Test automation program",
                    "Mobile app rebuild", "ERP integration package", "Security assessment program"],
}
SKILLS = {
    "Java Developer": "Java, Spring Boot, Microservices", "Senior .NET Developer": ".NET, C#, Azure",
    "Data Engineer": "Python, Spark, Snowflake", "Cloud DevOps Engineer": "AWS, Terraform, Kubernetes",
    "QA Automation Engineer": "Selenium, Playwright, Java", "Salesforce Developer": "Apex, LWC, Salesforce",
    "React Front-End Developer": "React, TypeScript, CSS", "Python Developer": "Python, Django, PostgreSQL",
    "Business Analyst": "Requirements, Jira, SQL", "Scrum Master": "Scrum, Jira, SAFe",
    "ServiceNow Developer": "ServiceNow, JavaScript", "Mainframe COBOL Developer": "COBOL, JCL, DB2",
    "Network Engineer": "Cisco, Palo Alto, SD-WAN", "Site Reliability Engineer": "Linux, Go, Prometheus",
}
PAIN = ["Hiring is too slow for the roadmap", "Two key developers are leaving next quarter",
        "Their current vendor keeps missing on quality", "Budget approved but no internal recruiters",
        "Need niche skills they can't find locally", "Backlog of testing before a release",
        "Cloud migration is behind schedule", "Contractors rolling off with no replacements"]
PROJECTS = ["Data platform rebuild starting next quarter", "Mobile app relaunch in Q1",
            "Core banking upgrade — needs 4 developers", "Salesforce rollout to two more regions",
            "New security operations team", "Migrating the data centre to AWS",
            "QA automation for the claims platform", "ERP integration with the new warehouse system"]
MEETING_SUBJECTS = {
    "net_new_lead_list": ["Intro call", "Discovery meeting", "First meeting", "Capabilities intro"],
    "msa_new_manager": ["Met the new hiring manager", "Intro to a new department head", "New manager intro"],
    "msa_check_in": ["Account check-in", "Roles review", "Quarterly business review", "Monthly sync"],
}
LOSS_NOTES = {"rate": "Client chose a lower bill rate", "competitor": "Filled by another vendor",
              "client_hold": "Client put the role on hold", "other": "Candidate withdrew"}

#: How each AE's book is shaped.
PROFILE = {
    #           leads  reqs  meetings(net-new, msa)  win share  activity recency (days)
    "hunter":    (10,  2,    (16, 3),                0.15,      0),
    "converter": (8,   4,    (9, 10),                0.4,       0),
    "quiet":     (6,   3,    (3, 5),                 0.4,       22),
    "veteran":   (9,   7,    (10, 18),               0.55,      0),
    "steady":    (6,   3,    (4, 6),                 0.45,      2),
}


async def wipe(session, org_id: uuid.UUID) -> None:
    """Every Talent Solutions business row, children first (see the FK map)."""
    o = {"o": org_id}
    steps = [
        "DELETE FROM research_costs WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_views WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_facts WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_items WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_competitors WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_runs WHERE org_id=:o AND division='staffing'",
        "UPDATE research_subjects SET company_subject_id=NULL WHERE org_id=:o AND division='staffing'",
        "DELETE FROM research_subjects WHERE org_id=:o AND division='staffing'",
        "DELETE FROM requirement_role_events WHERE org_id=:o",
        "DELETE FROM role_assignments WHERE org_id=:o",
        "DELETE FROM requirement_positions WHERE org_id=:o",
        "DELETE FROM requirement_roles WHERE org_id=:o",
        "DELETE FROM action_items WHERE org_id=:o AND division='staffing'",
        "DELETE FROM activities WHERE org_id=:o AND division='staffing'",
        "DELETE FROM requirements WHERE org_id=:o",
        "DELETE FROM leads WHERE org_id=:o AND division='staffing'",
        "UPDATE accounts SET primary_contact_id=NULL WHERE org_id=:o AND division='staffing'",
        "DELETE FROM contacts WHERE org_id=:o AND division='staffing'",
        "UPDATE accounts SET parent_account_id=NULL WHERE org_id=:o AND division='staffing'",
        "DELETE FROM accounts WHERE org_id=:o AND division='staffing'",
    ]
    for sql in steps:
        res = await session.execute(text(sql), o)
        table = sql.split()[2] if sql.startswith("DELETE") else None
        if table:
            print(f"- {table}: {res.rowcount}")


async def reset_users(session) -> None:
    """Every organisation's Talent Solutions records, then every Talent
    Solutions user. Records first: leads, opportunities and recruiter
    assignments RESTRICT a user delete."""
    org_ids = [
        r[0]
        for r in (
            await session.execute(
                text(
                    "SELECT DISTINCT org_id FROM users WHERE division='staffing' "
                    "UNION SELECT DISTINCT org_id FROM accounts WHERE division='staffing' "
                    "UNION SELECT DISTINCT org_id FROM requirements"
                )
            )
        ).all()
    ]
    for oid in org_ids:
        print(f"Org {oid}:")
        await wipe(session, oid)
    keep = [e for e, *_ in HEAD_PEOPLE.values()] + [a[0] for a in AES.values()] + [r[0] for r in RECRUITER_PEOPLE]
    await session.execute(text("UPDATE users SET reports_to_user_id=NULL WHERE division='staffing'"))
    res = await session.execute(
        text(
            "UPDATE users SET is_deleted=true, deleted_at=now(), is_active=false "
            "WHERE division='staffing' AND is_deleted=false AND NOT (email = ANY(:keep) AND org_id IN "
            "(SELECT id FROM organizations WHERE slug='pinacca'))"
        ),
        {"keep": keep},
    )
    print(f"- users deleted (Talent Solutions, every org): {res.rowcount}")
    await session.flush()


async def build_team(session, org_id: uuid.UUID, region_id: uuid.UUID) -> None:
    """Two Heads of Operations, then (in seed) the AEs, then the Recruiters -
    every one reporting to a Head. Missing people are created."""
    existing = {
        u.email: u
        for u in (await session.execute(select(User).where(User.org_id == org_id))).scalars()
    }

    def person(email, first, last, role, hired=None):
        u = existing.get(email)
        if u is None:
            u = User(org_id=org_id, email=email, region_id=region_id, approval_status="approved",
                     entra_object_id=f"local-{uuid.uuid4()}")
            session.add(u)
        u.first_name, u.last_name, u.role, u.division = first, last, role, STAFFING
        u.region_id, u.department, u.approval_status = region_id, "Staffing", "approved"
        u.is_active, u.is_deleted, u.deleted_at, u.reports_to_user_id = True, False, None, None
        u.hire_date = TODAY - timedelta(days=hired) if hired is not None else None
        print(f"+ {role.value}: {first} {last}")
        return u

    for email, first, last in HEAD_PEOPLE.values():
        person(email, first, last, UserRole.STAFFING_HEAD, hired=900)
    for email, first, last, hired, _mgr, _p in AES.values():
        person(email, first, last, UserRole.ACCOUNT_MANAGER, hired=hired)
    for email, first, last, _mgr, hired in RECRUITER_PEOPLE:
        person(email, first, last, UserRole.RECRUITER, hired=hired)
    await session.flush()


async def seed(session, do_wipe: bool, second_head: str | None = None, members: list[str] | None = None,
               reset: bool = False) -> None:
    set_session_division(session, STAFFING)
    org = (await session.execute(select(Organization).where(Organization.slug == "pinacca"))).scalar_one()
    us = (await session.execute(select(Region).where(Region.org_id == org.id, Region.code == "US"))).scalar_one()
    if reset:
        await reset_users(session)
        await build_team(session, org.id, us.id)
        second_head = HEAD_PEOPLE["marcus"][0]
        members = []
    elif do_wipe:
        await wipe(session, org.id)
        await session.flush()

    by_email = {u.email: u for u in (await session.execute(select(User).where(User.org_id == org.id))).scalars()}
    heads = {k: by_email[e] for k, e in HEADS.items() if e in by_email}
    if "kavya" not in heads:
        raise SystemExit("Run scripts/seed_staffing.py once first — the dev Head of Operations is missing.")
    if second_head:
        if second_head not in by_email:
            raise SystemExit(f"No user {second_head!r} in this org.")
        heads["second"] = by_email[second_head]
    heads.setdefault("second", heads["kavya"])
    roster = dict(AES)
    for i, email in enumerate(members or [], start=1):
        if email not in by_email:
            raise SystemExit(f"No user {email!r} in this org.")
        m = by_email[email]
        roster[f"member{i}"] = (email, m.first_name, m.last_name, None, "second", "steady")
    aes: dict[str, User] = {}
    for key, (email, first, last, hired, mgr, _p) in roster.items():
        u = by_email.get(email)
        if u is None:
            if hired is None:
                continue  # a real person who is not in this database
            u = User(org_id=org.id, email=email, first_name=first, last_name=last,
                     role=UserRole.ACCOUNT_MANAGER, region_id=us.id, division=STAFFING,
                     approval_status="approved", entra_object_id=f"local-{uuid.uuid4()}", department="Staffing")
            session.add(u)
            await session.flush()
            print(f"+ User {first} {last}")
        if hired is not None:
            u.hire_date = TODAY - timedelta(days=hired)
        u.reports_to_user_id = heads[mgr].id
        u.is_active = True
        aes[key] = u
    recruiters = []
    for email, first, last, mgr, hired in RECRUITER_PEOPLE:
        u = by_email.get(email)
        if u is None and reset:
            u = User(org_id=org.id, email=email, first_name=first, last_name=last, role=UserRole.RECRUITER,
                     region_id=us.id, division=STAFFING, approval_status="approved",
                     entra_object_id=f"local-{uuid.uuid4()}", department="Staffing", is_active=True)
            session.add(u)
            await session.flush()
            print(f"+ recruiter: {first} {last}")
        if u is None:
            continue
        if reset:
            u.hire_date = TODAY - timedelta(days=hired)
            u.reports_to_user_id = heads[mgr].id
        recruiters.append(u)

    # ── companies ──
    industries: dict[str, uuid.UUID] = {}
    for name in {c[1] for c in COMPANIES}:
        row = (await session.execute(select(IndustryType).where(IndustryType.name == name))).scalar_one_or_none()
        if row is None:
            row = IndustryType(name=name)
            session.add(row)
            await session.flush()
        industries[name] = row.id
    ae_keys = list(aes)
    accounts: list[Account] = []
    owner_of: dict[uuid.UUID, str] = {}
    for i, (name, ind, city, state, ag, months_left) in enumerate(COMPANIES):
        key = ae_keys[i % len(ae_keys)]
        a = Account(
            org_id=org.id, division=STAFFING, name=name, normalized_name=normalize_name(name), region_id=us.id,
            owner_user_id=aes[key].id, industry_type_id=industries[ind], address_city=city, address_state=state,
            country="United States", agreement_status=ag,
            agreement_date=(TODAY - timedelta(days=R.randint(200, 900))) if ag == "msa_active" else None,
            agreement_end_date=(TODAY + timedelta(days=30 * months_left)) if months_left else None,
            phone=f"+1 555 {R.randint(200, 899)} {R.randint(1000, 9999)}",
            created_at=ago(R.randint(150, 400)),
        )
        session.add(a)
        accounts.append(a)
        owner_of[id(a)] = key
    await session.flush()

    # ── contacts ──
    contacts: dict[uuid.UUID, list[Contact]] = {}
    hms: dict[uuid.UUID, list[Contact]] = {}
    used: set[tuple[str, str]] = set()
    n_contacts = 0
    for a in accounts:
        dom = normalize_name(a.name).replace(" ", "")[:18] + ".com"
        n_hm = 2 if R.random() < 0.45 else 1
        for j in range(R.choice((2, 3, 3, 4))):
            while True:
                f, l = R.choice(FIRST), R.choice(LAST)
                if (f, l) not in used:
                    used.add((f, l))
                    break
            is_hm = j < n_hm
            title, dept = R.choice(HM_TITLES) if is_hm else R.choice(OTHER_TITLES)
            c = Contact(
                org_id=org.id, division=STAFFING, account_id=a.id, first_name=f, last_name=l,
                email=f"{f}.{l}@{dom}".lower(), phone=f"+1 555 {R.randint(200, 899)} {R.randint(1000, 9999)}",
                title=title, contact_department=dept, is_hiring_manager=is_hm, owner_user_id=a.owner_user_id,
                team_size=R.choice(("5-10", "10-25", "25-50", "50+")) if is_hm else None,
                hires_for=dept if is_hm else None, location=f"{a.address_city}, {a.address_state}",
                contact_source=R.choice(("LinkedIn", "Referral", "Conference", "Existing relationship")),
                is_primary=j == 0, created_at=ago(R.randint(30, 300)),
            )
            session.add(c)
            contacts.setdefault(a.id, []).append(c)
            if is_hm:
                hms.setdefault(a.id, []).append(c)
            n_contacts += 1
    await session.flush()
    for a in accounts:
        a.primary_contact_id = contacts[a.id][0].id

    def accounts_of(key: str) -> list[Account]:
        own = [a for a in accounts if owner_of[id(a)] == key]
        return own + R.sample([a for a in accounts if a not in own], 3)

    def rates(typ: str) -> dict[str, Decimal]:
        if typ == "tm_consulting":
            b = R.choice((85, 90, 95, 100, 105, 110, 120, 130))
            return {"bill_rate": money(b), "pay_rate": money(round(b * R.uniform(0.70, 0.78)))}
        if typ == "enterprise_account":
            b = R.choice((70, 75, 80, 85, 90, 95))
            return {"bill_rate": money(b), "pay_rate": money(round(b * R.uniform(0.74, 0.8))),
                    "vms_fee_pct": money(R.choice((2, 2.5, 3, 3.5, 4)))}
        if typ == "full_time":
            return {"salary": money(R.choice(range(110_000, 200_001, 5_000))), "fee_pct": money(R.choice((18, 20, 22, 25)))}
        v = R.choice(range(150_000, 700_001, 10_000))
        return {"project_value": money(v), "project_cost": money(round(v * R.uniform(0.76, 0.84), -3))}

    def est(typ: str) -> dict[str, Decimal]:
        # A lead's estimate has no VMS fee — that is settled on the requirement.
        return {f"est_{k}": v for k, v in rates(typ).items() if k != "vms_fee_pct"}

    # 2026-12-11 (Srikanth): rates are rarely known at the lead stage, and an
    # estimate on every lead confused the client. Only the FIRST open T&M lead
    # and the FIRST open Full-Time lead keep one - enough to show estimating is
    # possible. est() is still called for every lead and the result dropped, so
    # the random sequence - and every other record this script makes - is
    # unchanged.
    est_kept: set[str] = set()

    def lead_est(typ: str, open_: bool) -> dict[str, Decimal]:
        e = est(typ)
        if open_ and typ in ("tm_consulting", "full_time") and typ not in est_kept:
            est_kept.add(typ)
            return e
        return {}

    def pick_type() -> str:
        return R.choices(("tm_consulting", "enterprise_account", "full_time", "sow_package"), (50, 20, 18, 12))[0]

    # ── leads ──
    leads_by: dict[str, list[Lead]] = {}
    lead_role: dict[int, str] = {}  # the role a lead is about, so its requirement keeps it
    n_leads = 0
    for key, (_e, first, _l, _h, _m, profile) in roster.items():
        if key not in aes:
            continue
        n, n_req, *_ = PROFILE[profile]
        for k in range(n + n_req):
            a = R.choice(accounts_of(key))
            typ = pick_type()
            converting = k >= n  # the last n_req become requirements
            status = LeadStatus.CONVERTED if converting else R.choices(
                (LeadStatus.NEW, LeadStatus.ENGAGED, LeadStatus.DISQUALIFIED), (40, 48, 12))[0]
            age = R.randint(60, 150) if converting else R.randint(1, 70)
            if profile == "quiet" and not converting:
                age = R.randint(30, 90)
            hm = R.choice(hms[a.id])
            title = R.choice(ROLE_TITLES[typ])
            subject = title if typ == "sow_package" else f"{title}s" if R.random() < 0.5 else title
            # Where the lead started (0115): mostly account + hiring manager;
            # some from the account alone, some from a (non-HM) contact.
            start = R.choices(("account_hm", "account", "contact"), (55, 25, 20))[0]
            others = [c for c in contacts[a.id] if not c.is_hiring_manager]
            if start == "contact" and not others:
                start = "account_hm"
            primary = R.choice(others) if start == "contact" else hm
            lead = Lead(
                org_id=org.id, division=STAFFING, subject=f"{subject} — {a.name.split()[0]}",
                account_id=a.id, primary_contact_id=primary.id, hiring_manager_contact_id=hm.id, staffing_type=typ,
                lead_start=start,
                lead_origin=R.choice(("sales_outreach", "sales_outreach", "hiring_manager")),
                estimated_positions=1 if typ in ("full_time", "sow_package") else R.randint(1, 4),
                status=status, owner_user_id=aes[key].id, region_id=us.id,
                description=R.choice(PROJECTS),
                close_without_conversion_reason=R.choice(("Budget frozen", "Went with an incumbent vendor",
                                                          "Role filled internally"))
                if status == LeadStatus.DISQUALIFIED else None,
                created_at=ago(age), updated_at=ago(max(age - 3, 0)),
                **lead_est(typ, status in (LeadStatus.NEW, LeadStatus.ENGAGED)),
            )
            session.add(lead)
            leads_by.setdefault(key, []).append(lead)
            lead_role[id(lead)] = title
            n_leads += 1
    # two leads nobody has picked up yet — the team's to take
    for a in R.sample(accounts, 2):
        typ = pick_type()
        hm = R.choice(hms[a.id])
        session.add(Lead(
            org_id=org.id, division=STAFFING, subject=f"{R.choice(ROLE_TITLES[typ])} — {a.name.split()[0]}",
            account_id=a.id, primary_contact_id=hm.id, hiring_manager_contact_id=hm.id, staffing_type=typ,
            lead_start="account_hm",
            lead_origin="hiring_manager", estimated_positions=1, status=LeadStatus.NEW, owner_user_id=None,
            region_id=us.id, description=R.choice(PROJECTS), created_at=ago(R.randint(1, 6)),
            **lead_est(typ, True),
        ))
        n_leads += 1
    await session.flush()
    hm_name = {c.id: c for cs in hms.values() for c in cs}
    n_discovery = 0
    for key, ls in leads_by.items():
        for lead in ls:
            session.add(AuditLog(org_id=org.id, user_id=lead.owner_user_id, action="staffing.lead_created",
                                 entity_type="leads", entity_id=lead.id, created_at=lead.created_at,
                                 context={"hiring_manager_contact_id": str(lead.hiring_manager_contact_id)}))
            # 2026-12-10: a lead in First meeting / Discovery (or past it) got
            # there by a MEETING - log it on the lead, and the move it made.
            if lead.status not in (LeadStatus.ENGAGED, LeadStatus.CONVERTED):
                continue
            age = (NOW - lead.created_at).days
            met = ago(max(age - R.randint(1, max(1, min(age - 1, 6))), 0.3), R.randint(9, 16))
            acct = next(x for x in accounts if x.id == lead.account_id)
            source = (R.choice(("msa_new_manager", "msa_check_in"))
                      if acct.agreement_status == "msa_active" else "net_new_lead_list")
            hmc = hm_name.get(lead.hiring_manager_contact_id)
            meeting = Activity(
                org_id=org.id, division=STAFFING, activity_type=ActivityType.MEETING,
                subject=f"Discovery — {lead.subject}", occurred_at=met, account_id=lead.account_id,
                lead_id=lead.id, contact_id=lead.hiring_manager_contact_id, owner_user_id=lead.owner_user_id,
                owner_role="account_manager", meeting_source=source, pain_points=R.choice(PAIN),
                upcoming_projects=lead.description,
                body=f"First meeting with {hmc.first_name} {hmc.last_name} ({hmc.title})." if hmc else None,
                extracted_by_agent=False,
            )
            session.add(meeting)
            await session.flush()
            session.add(AuditLog(org_id=org.id, user_id=lead.owner_user_id, action="staffing.lead_discovery_started",
                                 entity_type="leads", entity_id=lead.id, created_at=met,
                                 context={"from": "new", "to": "working", "activity_id": str(meeting.id)}))
            n_discovery += 1

    # ── requirements, roles, positions, steps ──
    seq_no = 0
    n_reqs = n_roles = n_pos = n_steps = 0
    stalls_left = 3
    aging_left = 3
    quiet_won: dict[str, bool] = {}

    def step(req, role, pos, kind, days_ago, rnd=None, n=1, by=None, released=None):
        nonlocal n_steps
        n_steps += 1
        if released is not None:
            days_ago = min(days_ago, released)  # never before the requirement existed
        if kind != "interview_scheduled":
            days_ago = max(days_ago, 0)  # only a scheduled interview may be in the future
        session.add(RequirementRoleEvent(
            org_id=org.id, division=STAFFING, requirement_id=req.id, role_id=role.id, position_id=pos.id,
            kind=kind, occurred_on=TODAY - timedelta(days=days_ago), candidates=n if kind == "submittal" else 1,
            # 2026-12-10: a position's steps are Sourcing / Submitted /
            # Interview / Offer - one "Interview" step, no rounds.
            interview_round=None, logged_by_user_id=by,
        ))

    for key, (_e, _f, _l, _h, _m, profile) in roster.items():
        if key not in aes:
            continue
        ae = aes[key]
        win_share = PROFILE[profile][3]
        for lead in [x for x in leads_by[key] if x.status == LeadStatus.CONVERTED]:
            seq_no += 1
            age = (NOW - lead.created_at).days
            released = R.randint(5, 30) if profile == "hunter" else R.randint(10, 75)
            n_roles_here = 1 if lead.staffing_type in ("full_time", "sow_package") else R.choice((1, 1, 2, 2, 3))
            role_specs = []
            for r_i in range(n_roles_here):
                typ = lead.staffing_type if r_i == 0 else R.choice(("tm_consulting", "enterprise_account"))
                title = lead_role[id(lead)] if r_i == 0 else R.choice(ROLE_TITLES[typ])
                role_specs.append((typ, title, rates(typ)))
            first_typ, first_title, first_rates = role_specs[0]
            req = Requirement(
                org_id=org.id, division=STAFFING, short_id=f"REQ-{seq_no:04d}",
                title=lead.subject.split(" — ")[0] if n_roles_here > 1 else first_title,
                staffing_type=first_typ, account_id=lead.account_id, lead_id=lead.id,
                hiring_manager_contact_id=lead.hiring_manager_contact_id, owner_user_id=ae.id, region_id=us.id,
                location=R.choice(("Remote", "Dallas, TX", "Chicago, IL", "New York, NY", "Atlanta, GA")),
                work_mode=R.choice(("remote", "hybrid", "onsite")), skills=SKILLS.get(first_title),
                start_date=TODAY + timedelta(days=R.randint(-30, 30)),
                duration_months=None if first_typ == "full_time" else R.choice((6, 9, 12)),
                status="open", stage="open", created_at=ago(released), updated_at=ago(max(released - 2, 0)),
                **first_rates,
            )
            session.add(req)
            await session.flush()
            n_reqs += 1
            session.add(AuditLog(org_id=org.id, user_id=ae.id, action="staffing.lead_converted",
                                 entity_type="leads", entity_id=lead.id, created_at=ago(released),
                                 context={"requirements": 1, "roles": n_roles_here}))
            session.add(AuditLog(org_id=org.id, user_id=ae.id, action="staffing.requirement_created",
                                 entity_type="requirements", entity_id=req.id, created_at=ago(released),
                                 context={"short_id": req.short_id, "title": req.title}))
            req_open = False
            req_stage_rank = 0
            stage_order = ("open", "sourcing", "submitted", "interviewing", "offer")
            last_decided = None
            seat_no = 0  # seats are numbered across the whole requirement
            for r_i, (typ, title, rate) in enumerate(role_specs, start=1):
                n_seats = 1 if typ in ("full_time", "sow_package") else R.choice((1, 2, 2, 3, 4))
                role = RequirementRole(
                    org_id=org.id, requirement_id=req.id, seq=r_i, title=title, staffing_type=typ,
                    stage="open", status="open", start_date=req.start_date, duration_months=req.duration_months,
                    skills=SKILLS.get(title), work_mode=req.work_mode, location=req.location,
                    created_at=ago(released), updated_at=ago(released), **rate,
                )
                session.add(role)
                await session.flush()
                n_roles += 1
                team = R.sample(recruiters, k=min(len(recruiters), R.choice((1, 1, 2)))) if recruiters else []
                for rec in team:
                    session.add(RoleAssignment(org_id=org.id, division=STAFFING, role_id=role.id,
                                               user_id=rec.id, assigned_by_user_id=ae.id,
                                               created_at=ago(max(released - 1, 0))))
                recruiter_id = team[0].id if team else ae.id
                # one special case per kind, while they last
                special = None
                if aging_left and released >= 9 and profile in ("converter", "quiet", "steady") and r_i == 1:
                    special, aging_left = "aging", aging_left - 1
                elif stalls_left and released >= 12 and profile in ("converter", "veteran", "hunter"):
                    special, stalls_left = "stall", stalls_left - 1
                role_open = False
                role_rank = 0
                for _ in range(n_seats):
                    seat_no += 1
                    p_i = seat_no
                    if special == "aging":
                        outcome, decided = "open", None
                    elif special == "stall":
                        outcome, decided = "open", None
                    else:
                        roll = R.random()
                        old = released > 20
                        if old and roll < win_share:
                            outcome = "won"
                        elif old and roll < win_share + 0.25:
                            outcome = "lost"
                        else:
                            outcome = "open"
                        if profile == "hunter" and outcome == "won" and key == "jordan":
                            outcome = "open"  # Day 38: no deal yet, which is normal
                        decided = None
                        if outcome != "open":
                            lo = 1 if profile != "quiet" else 30
                            decided = R.randint(lo, max(lo, released - 4))
                        if profile == "quiet" and not quiet_won.get(key) and released >= 40:
                            # A deal some weeks back and nothing since: the dry spell.
                            outcome, decided = "won", R.randint(32, min(45, released - 3))
                            quiet_won[key] = True
                    start = end = None
                    reason = None
                    if outcome == "won":
                        start = TODAY - timedelta(days=decided) + timedelta(days=R.choice((0, 3, 7)))
                        if typ in ("tm_consulting", "enterprise_account"):
                            end = start + timedelta(days=30 * R.choice((6, 9, 12)))
                            if R.random() < 0.12:
                                end = TODAY + timedelta(days=R.randint(8, 28))  # rolling off soon
                        elif typ == "sow_package":
                            end = start + timedelta(days=30 * R.choice((4, 6, 9)))
                    elif outcome == "lost":
                        reason = R.choices(("rate", "competitor", "client_hold", "other"), (35, 35, 20, 10))[0]
                    pos = RequirementPosition(
                        org_id=org.id, requirement_id=req.id, role_id=role.id, seq=p_i, outcome=outcome,
                        decided_by_user_id=ae.id if decided is not None else None,
                        decided_at=ago(decided) if decided is not None else None,
                        start_date=start, end_date=end, loss_reason=reason,
                        outcome_reason=LOSS_NOTES[reason] if reason else ("Placed" if outcome == "won" else None),
                    )
                    session.add(pos)
                    await session.flush()
                    n_pos += 1
                    if decided is not None:
                        session.add(AuditLog(org_id=org.id, user_id=ae.id, action=f"staffing.position_{outcome}",
                                             entity_type="requirements", entity_id=req.id,
                                             created_at=ago(decided),
                                             context={"seq": p_i, "position_id": str(pos.id)}))
                        last_decided = min(last_decided or 9999, decided)
                    # the position's own story
                    if special == "aging":
                        continue
                    if special == "stall":
                        # Steps in order, the final interview > 5 days ago (the stall).
                        final = max(6, min(R.randint(6, 9), released - 6))
                        step(req, role, pos, "submittal", final + 6, n=R.randint(1, 3), by=recruiter_id, released=released)
                        step(req, role, pos, "interview_completed", final + 3, "first", by=recruiter_id, released=released)
                        step(req, role, pos, "interview_completed", final, "final", by=recruiter_id)
                        role_open, role_rank = True, max(role_rank, 3)
                        continue
                    if outcome == "open":
                        depth = R.choices((0, 1, 2, 3, 4), (15, 30, 25, 20, 10))[0]
                        if profile == "quiet":
                            depth = min(depth, 2)
                        span = max(min(released - 1, 28), 2)
                        days = sorted(R.sample(range(0, span), k=min(depth, span)), reverse=True)
                        if depth >= 2 and len(days) >= min(depth, 3):
                            # The latest completed interview is fresh; a stale one is a
                            # feedback stall, and those are placed on purpose (above).
                            last_done = min(depth, 3) - 1
                            days[last_done] = R.randint(0, 4)
                            for j in range(last_done):
                                days[j] = max(days[j], days[last_done] + (last_done - j) * 2)
                        kinds = [("submittal", None), ("interview_completed", None),
                                 ("interview_completed", None), ("offer", None)][:depth]
                        for (kind, rnd), d in zip(kinds, days):
                            if kind == "offer":
                                d = R.randint(0, 2)  # the client's answer, just in
                            if profile == "quiet":
                                d = max(d, 16)
                            step(req, role, pos, kind, d, rnd, n=R.randint(1, 3), by=recruiter_id)
                        role_open = True
                        role_rank = max(role_rank, {0: 1, 1: 2, 2: 3, 3: 3, 4: 3}[depth])
                    else:
                        # Submitted → first → (final) → decided, always in that order and
                        # never before the opportunity existed.
                        d0 = decided
                        sub = min(d0 + R.randint(10, 18), released)
                        first = max(min(d0 + R.randint(6, 9), sub - 1), d0)
                        step(req, role, pos, "submittal", sub, n=R.randint(2, 4), by=recruiter_id)
                        step(req, role, pos, "interview_completed", first, "first", by=recruiter_id)
                        if (outcome == "won" or R.random() < 0.5) and first - 1 > d0:
                            step(req, role, pos, "interview_completed", R.randint(d0, first - 1), "final", by=recruiter_id)
                status = "open" if role_open or special == "aging" else "closed"
                role.status = status
                role.stage = stage_order[role_rank] if status == "open" else "offer"
                if status == "open" and role_rank >= 3 and R.random() < 0.2:
                    role.stage = "offer"
                role.closed_at = None if status == "open" else ago(last_decided or 1)
                if status == "open":
                    req_open = True
                    req_stage_rank = max(req_stage_rank, stage_order.index(role.stage))
            req.status = "open" if req_open else "closed"
            req.stage = stage_order[req_stage_rank]
            req.closed_at = None if req_open else ago(last_decided or 1)

    # ── meetings, calls, emails ──
    n_acts = 0
    for key, (_e, _f, _l, _h, _m, profile) in roster.items():
        if key not in aes:
            continue
        ae = aes[key]
        net_new, msa = PROFILE[profile][2]
        quiet_for = PROFILE[profile][4]
        horizon = min(120, (TODAY - ae.hire_date).days) if ae.hire_date else 120
        msa_accts = [a for a in accounts_of(key) if a.agreement_status == "msa_active"] or accounts
        other_accts = [a for a in accounts_of(key) if a.agreement_status != "msa_active"] or accounts
        plan = [("net_new_lead_list", R.choice(other_accts)) for _ in range(net_new)]
        plan += [(R.choice(("msa_check_in", "msa_check_in", "msa_new_manager")), R.choice(msa_accts)) for _ in range(msa)]
        for i, (source, a) in enumerate(plan):
            # recent-heavy, and the first few land in the current week so Wk counts show
            in_week = 4 if profile == "hunter" else 2
            if i < in_week and not quiet_for:
                d = R.uniform(0.2, max((TODAY.weekday() or 1) - 0.1, 0.3))
            elif R.random() < 0.45:
                d = R.uniform(quiet_for or 0.5, max(quiet_for, 0) + 21)
            else:
                d = R.uniform(quiet_for or 0.5, horizon)
            c = R.choice(contacts[a.id])
            session.add(Activity(
                org_id=org.id, division=STAFFING, activity_type=ActivityType.MEETING,
                subject=f"{R.choice(MEETING_SUBJECTS[source])} — {a.name}", occurred_at=ago(d, R.randint(9, 16)),
                account_id=a.id, contact_id=c.id, owner_user_id=ae.id, owner_role="account_manager",
                meeting_source=source, pain_points=R.choice(PAIN), upcoming_projects=R.choice(PROJECTS),
                body=f"Met {c.first_name} {c.last_name} ({c.title}).", extracted_by_agent=False,
            ))
            n_acts += 1
        for _ in range(R.randint(6, 10)):
            a = R.choice(accounts_of(key))
            c = R.choice(contacts[a.id])
            kind = R.choice((ActivityType.CALL, ActivityType.CALL, ActivityType.EMAIL))
            session.add(Activity(
                org_id=org.id, division=STAFFING, activity_type=kind,
                subject=("Follow-up call with " if kind == ActivityType.CALL else "Sent profiles to ") + c.first_name,
                occurred_at=ago(R.uniform(quiet_for or 0.5, horizon), R.randint(9, 17)), account_id=a.id,
                contact_id=c.id, owner_user_id=ae.id, owner_role="account_manager", extracted_by_agent=False,
            ))
            n_acts += 1

    await session.commit()
    n_acts += n_discovery
    total = len(accounts) + n_contacts + n_leads + n_reqs + n_roles + n_pos + n_steps + n_acts
    print(f"Talent Solutions demo seed: {len(accounts)} accounts, {n_contacts} contacts, {n_leads} leads, "
          f"{n_reqs} requirements, {n_roles} roles, {n_pos} positions, {n_steps} position steps, "
          f"{n_acts} activities — {total} records.")


async def main() -> None:
    ap = argparse.ArgumentParser(description="Talent Solutions demo data.")
    ap.add_argument("--wipe", action="store_true", help="delete every Talent Solutions business record first")
    ap.add_argument("--second-head", help="email of a second Head of Operations; Nina and Omar report to them")
    ap.add_argument("--member", action="append", default=[], help="an existing Account Executive to add to that team")
    ap.add_argument("--reset-users", action="store_true",
                    help="also DELETE every Talent Solutions user in every org and build the team from scratch")
    args = ap.parse_args()
    if get_settings().APP_ENV != "development":
        raise SystemExit("Refusing: this script only runs with APP_ENV=development.")
    async with get_session_factory()() as session:
        await seed(session, args.wipe or args.reset_users, args.second_head, args.member, reset=args.reset_users)


if __name__ == "__main__":
    asyncio.run(main())
