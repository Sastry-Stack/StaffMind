#!/usr/bin/env python3
"""Seed the STAFFING division with the book shown in the signed-off V1 screens.

Run (after seed_dev_data.py):
    docker compose exec -T api python scripts/seed_staffing.py

The data is the dataset of `StaffMind-for-Staffing-V1-Screens` (Kavya Rao's team,
AT&T / Stripe / Contoso Bank / Woodgrove Bank ...), so a walkthrough of the
app matches the walkthrough of the document: 9 accounts, 10 leads (one not
assigned), 6 requirements, 27 positions — 8 won, 4 lost, 15 open.

IDEMPOTENT AND NON-DESTRUCTIVE TO REAL WORK
-------------------------------------------
Users, accounts and contacts are upserted by their natural key (email / name),
so anything a person created in the app keeps pointing at the same rows. The
seed's OWN leads, requirements and activities are replaced on every run — they
are recognised by name, never by "everything in Staffing" — and the accounts
an earlier version of this seed created that the screens no longer use are
retired with their seeded records. A lead someone typed into the app is never
touched.

Dates are absolute (the screens are dated Nov 25, 2026), so "5 days ago"
reads as it does in the document on that day and ages honestly after it.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete, select, update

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
from src.models.requirement import Requirement, RequirementPosition, RequirementRole
from src.models.user import User, UserRole
from src.services.account_service import normalize_name

STAFFING = "staffing"


def at(y: int, m: int, d: int, h: int = 10) -> datetime:
    return datetime(y, m, d, h, 0, tzinfo=UTC)


# ── People ───────────────────────────────────────────────────────────────────
# (email, role, first, last)
USERS = [
    ("staffing.head.dev@pinacca.com", UserRole.STAFFING_HEAD, "Kavya", "Rao"),
    ("account.manager.dev@pinacca.com", UserRole.ACCOUNT_MANAGER, "Arjun", "Kumar"),
    ("recruiter.dev@pinacca.com", UserRole.RECRUITER, "Priya", "Raman"),
    ("meera.shah.staffing@pinacca.com", UserRole.ACCOUNT_MANAGER, "Meera", "Shah"),
    ("david.lee.staffing@pinacca.com", UserRole.RECRUITER, "David", "Lee"),
]
#: People an earlier seed created; retired (deactivated), never deleted.
RETIRED_USERS = ["rahul.mehta.staffing@pinacca.com", "neha.sharma.staffing@pinacca.com"]

KAVYA, ARJUN, PRIYA, MEERA, DAVID = (u[0] for u in USERS)

# ── Accounts ─────────────────────────────────────────────────────────────────
# (name, industry, city, state, website, agreement, signed, ends)
ACCOUNTS = [
    (
        "AT&T",
        "Telecom",
        "Dallas",
        "TX",
        "att.com",
        "msa_active",
        date(2024, 3, 12),
        date(2028, 3, 31),
    ),
    (
        "Stripe",
        "Fintech",
        "San Francisco",
        "CA",
        "stripe.com",
        "msa_active",
        date(2025, 2, 1),
        date(2028, 1, 31),
    ),
    (
        "Contoso Bank",
        "Banking",
        "Charlotte",
        "NC",
        "contosobank.com",
        "msa_active",
        date(2024, 6, 1),
        date(2027, 12, 31),
    ),
    (
        "Northwind Health",
        "Healthcare",
        "Dallas",
        "TX",
        "northwindhealth.com",
        "msa_active",
        date(2025, 4, 15),
        date(2028, 4, 14),
    ),
    (
        "Fabrikam Inc",
        "Manufacturing",
        "Austin",
        "TX",
        "fabrikam.com",
        "msa_active",
        date(2024, 9, 1),
        date(2027, 8, 31),
    ),
    (
        "Woodgrove Bank",
        "Banking",
        "Chicago",
        "IL",
        "woodgrovebank.com",
        "msa_active",
        date(2024, 2, 1),
        date(2027, 1, 31),
    ),
    (
        "Adatum Corp",
        "Technology",
        "Seattle",
        "WA",
        "adatum.com",
        "msa_active",
        date(2025, 1, 10),
        date(2028, 1, 9),
    ),
    (
        "Tailspin Toys",
        "Retail",
        "Denver",
        "CO",
        "tailspintoys.com",
        "previously_pursued",
        None,
        None,
    ),
    (
        "Wide World Importers",
        "Logistics",
        "Atlanta",
        "GA",
        "wideworldimporters.com",
        "msa_active",
        date(2025, 7, 1),
        date(2028, 6, 30),
    ),
]
#: Accounts an earlier seed created that the screens do not use.
RETIRED_ACCOUNTS = [
    "Verizon",
    "Comcast",
    "Walmart",
    "Bank of America",
    "UnitedHealth Group",
    "Humana",
    "Target",
]

# ── Contacts ─────────────────────────────────────────────────────────────────
# (account, first, last, email, title, dept, is_hm, phone, follow_up, follow_note, extra)
CONTACTS = [
    (
        "AT&T",
        "Dana",
        "Brooks",
        "dana.brooks@att.com",
        "Director, Mainframe Platforms",
        "Mainframe",
        True,
        "+1 214 555 0142",
        date(2026, 12, 1),
        "Ask about 2027 mainframe plans",
        {
            "reports_to": "VP, IT Infrastructure",
            "team_size": "About 60 people",
            "hires_for": "Mainframe, COBOL, testing",
            "contact_source": "Sales outreach",
            "location": "Dallas, TX",
        },
    ),
    (
        "AT&T",
        "Victor",
        "Hale",
        "victor.hale@att.com",
        "Head of Cybersecurity",
        "Security",
        True,
        "+1 214 555 0177",
        date(2026, 11, 28),
        "Send cybersecurity team profiles",
        {
            "reports_to": "CISO",
            "team_size": "About 25 people",
            "hires_for": "Security analysts, SOC",
            "contact_source": "Hiring manager",
            "location": "Dallas, TX",
        },
    ),
    (
        "AT&T",
        "Omar",
        "Reyes",
        "omar.reyes@att.com",
        "VP, Digital Channels",
        "Digital",
        True,
        "+1 214 555 0119",
        date(2026, 11, 26),
        "Check Java hiring plans",
        {
            "reports_to": "CDO",
            "hires_for": "Java, front-end",
            "contact_source": "Sales outreach",
            "location": "Dallas, TX",
        },
    ),
    (
        "AT&T",
        "Jill",
        "Warren",
        "jill.warren@att.com",
        "Vendor Management",
        "Procurement",
        False,
        "+1 214 555 0190",
        None,
        None,
        {"contact_source": "Sales outreach", "location": "Dallas, TX"},
    ),
    (
        "Stripe",
        "Lena",
        "Ortiz",
        "lena.ortiz@stripe.com",
        "Engineering Director",
        "Engineering",
        True,
        "+1 415 555 0133",
        date(2026, 11, 27),
        "Confirm squad start date",
        {
            "hires_for": "Platform engineers",
            "contact_source": "Hiring manager",
            "location": "San Francisco, CA",
        },
    ),
    (
        "Contoso Bank",
        "Sarah",
        "Lee",
        "sarah.lee@contosobank.com",
        "Director, IT Applications",
        "IT",
        True,
        "+1 704 555 0158",
        date(2026, 11, 26),
        "Share data engineer profiles",
        {
            "hires_for": "Data engineering",
            "contact_source": "Hiring manager",
            "location": "Charlotte, NC",
        },
    ),
    (
        "Contoso Bank",
        "Mark",
        "Chen",
        "mark.chen@contosobank.com",
        "Head of Risk Technology",
        "Risk",
        True,
        None,
        None,
        None,
        {"location": "Charlotte, NC"},
    ),
    (
        "Contoso Bank",
        "Anita",
        "Iyer",
        "anita.iyer@contosobank.com",
        "Payments Engineering Lead",
        "Payments",
        True,
        None,
        None,
        None,
        {"location": "Charlotte, NC"},
    ),
    (
        "Contoso Bank",
        "James",
        "Cole",
        "james.cole@contosobank.com",
        "Data Platform Manager",
        "Data",
        True,
        None,
        None,
        None,
        {"location": "Charlotte, NC"},
    ),
    (
        "Northwind Health",
        "Raj",
        "Patel",
        "raj.patel@northwindhealth.com",
        "IT Manager",
        "IT",
        True,
        "+1 214 555 0161",
        date(2026, 11, 27),
        "Salesforce admin profiles",
        {
            "hires_for": "Salesforce admins",
            "contact_source": "Hiring manager",
            "location": "Dallas, TX",
        },
    ),
    (
        "Northwind Health",
        "Linda",
        "Park",
        "linda.park@northwindhealth.com",
        "Clinical Systems Lead",
        "Clinical",
        True,
        None,
        None,
        None,
        {"location": "Dallas, TX"},
    ),
    (
        "Fabrikam Inc",
        "Emma",
        "Diaz",
        "emma.diaz@fabrikam.com",
        "Plant Engineering Lead",
        "Engineering",
        True,
        "+1 512 555 0144",
        date(2026, 11, 27),
        "QA lead shortlist",
        {
            "hires_for": "QA, test automation",
            "contact_source": "Hiring manager",
            "location": "Austin, TX",
        },
    ),
    (
        "Fabrikam Inc",
        "Carlos",
        "Ruiz",
        "carlos.ruiz@fabrikam.com",
        "Operations Director",
        "Operations",
        True,
        None,
        None,
        None,
        {"location": "Austin, TX"},
    ),
    (
        "Woodgrove Bank",
        "Tom",
        "Reed",
        "tom.reed@woodgrovebank.com",
        "Head of Digital",
        "Digital",
        True,
        "+1 312 555 0126",
        date(2026, 12, 1),
        "Contractor program review",
        {
            "hires_for": "Contractors across digital",
            "contact_source": "Sales outreach",
            "location": "Chicago, IL",
        },
    ),
    (
        "Woodgrove Bank",
        "Anna",
        "Bell",
        "anna.bell@woodgrovebank.com",
        "Risk Technology Manager",
        "Risk",
        True,
        None,
        None,
        None,
        {"location": "Chicago, IL"},
    ),
    (
        "Adatum Corp",
        "Nina",
        "Shah",
        "nina.shah@adatum.com",
        "Engineering Manager",
        "Cloud",
        True,
        "+1 206 555 0139",
        date(2026, 11, 25),
        "Cloud migration progress",
        {
            "hires_for": "Cloud engineers",
            "contact_source": "Sales outreach",
            "location": "Seattle, WA",
        },
    ),
    (
        "Tailspin Toys",
        "Kevin",
        "Moss",
        "kevin.moss@tailspintoys.com",
        "E-commerce Manager",
        "E-commerce",
        True,
        None,
        None,
        None,
        {"location": "Denver, CO"},
    ),
]

# ── Leads (the Leads list, top to bottom) ────────────────────────────────────
# (subject, account, hm_email|None, type, origin, est, status, owner|None, created, desc, disq)
LEADS = [
    (
        "Mainframe modernization",
        "AT&T",
        "dana.brooks@att.com",
        "tm_consulting",
        "sales_outreach",
        8,
        "converted",
        ARJUN,
        at(2026, 10, 14),
        "AT&T is modernizing its mainframe platform. Dana Brooks needs mainframe developers, mainframe "
        "testers and a program manager, starting January. Confirmed in a meeting on Oct 27: 8 people.",
        None,
    ),
    (
        "Cybersecurity team",
        "AT&T",
        "victor.hale@att.com",
        "tm_consulting",
        "hiring_manager",
        5,
        "working",
        PRIYA,
        at(2026, 11, 20),
        "Victor needs a cybersecurity team in Q1 — SOC analysts and an incident lead.",
        None,
    ),
    (
        "Java backend developers",
        "AT&T",
        None,
        "tm_consulting",
        "sales_outreach",
        3,
        "new",
        MEERA,
        at(2026, 11, 24),
        "Heard about Java backend work in Digital; hiring manager not known yet.",
        None,
    ),
    (
        "Stripe Next platform",
        "Stripe",
        "lena.ortiz@stripe.com",
        "sow_package",
        "hiring_manager",
        5,
        "converted",
        ARJUN,
        at(2026, 10, 30),
        "A platform engineering squad delivered as a package.",
        None,
    ),
    (
        "AI for Stripe",
        "Stripe",
        "lena.ortiz@stripe.com",
        "tm_consulting",
        "sales_outreach",
        2,
        "disqualified",
        ARJUN,
        at(2026, 10, 30),
        "Two ML engineers for a pilot.",
        "Stripe built the pilot in-house.",
    ),
    (
        "Data engineering pod",
        "Contoso Bank",
        "sarah.lee@contosobank.com",
        "tm_consulting",
        "hiring_manager",
        2,
        "working",
        PRIYA,
        at(2026, 11, 18),
        "Two data engineers for the payments data platform.",
        None,
    ),
    (
        "Contractor program 2027",
        "Woodgrove Bank",
        "tom.reed@woodgrovebank.com",
        "enterprise_account",
        "sales_outreach",
        10,
        "converted",
        DAVID,
        at(2026, 10, 2),
        "A 2027 contractor program across digital — ten roles.",
        None,
    ),
    (
        "QA lead (permanent)",
        "Fabrikam Inc",
        "emma.diaz@fabrikam.com",
        "full_time",
        "hiring_manager",
        1,
        "new",
        PRIYA,
        at(2026, 11, 21),
        "A permanent QA lead for plant systems.",
        None,
    ),
    (
        "Cloud migration",
        "Adatum Corp",
        "nina.shah@adatum.com",
        "sow_package",
        "sales_outreach",
        4,
        "converted",
        MEERA,
        at(2026, 10, 9),
        "Cloud migration engineers delivered as a package.",
        None,
    ),
    (
        "Salesforce admins",
        "Northwind Health",
        "raj.patel@northwindhealth.com",
        "tm_consulting",
        "hiring_manager",
        2,
        "new",
        None,
        at(2026, 11, 23),
        "Two Salesforce admins; nobody has taken it yet.",
        None,
    ),
]
#: Leads an earlier seed created (all on retired accounts except the first).
RETIRED_LEADS = [
    "Data platform migration",
    "Cyber defense analysts",
    "QA automation team",
    "Claims system support",
    "Cloud operations contractors",
    "Digital portal revamp",
]

# ── Requirements (the Requirements list) ─────────────────────────────────────
# (short_id, lead, title, type, owner, start, months, location, mode, skills, converted_at,
#  outcomes [(outcome, decided, note)])
N18, N20 = at(2026, 11, 18), at(2026, 11, 20)
#: Rates (V2, migration 0101) — the worked examples on the V2 screens. Every
#: figure the screens show is computed from these by the Formula Library.
REQ_RATES: dict[str, dict[str, float]] = {
    "REQ-0151": {"bill_rate": 95, "pay_rate": 70},  # Mainframe Developer
    "REQ-0152": {"bill_rate": 75, "pay_rate": 55},  # Mainframe Tester
    "REQ-0153": {"salary": 150_000, "fee_pct": 20},  # Program Manager (Full-Time)
    "REQ-0158": {"project_value": 640_000, "project_cost": 522_000},  # SOW
    "REQ-0146": {"project_value": 310_000, "project_cost": 249_000},  # SOW
    "REQ-0140": {"bill_rate": 80, "pay_rate": 62, "vms_fee_pct": 3},  # Enterprise
}

#: A lead's rough estimate, by type. One open lead is left without one so the
#: screens show what "not known yet" looks like.
LEAD_ESTIMATES: dict[str, dict[str, float]] = {
    "tm_consulting": {"est_bill_rate": 110, "est_pay_rate": 82},
    "enterprise_account": {"est_bill_rate": 80, "est_pay_rate": 62},
    "full_time": {"est_salary": 120_000, "est_fee_pct": 20},
    "sow_package": {"est_project_value": 400_000, "est_project_cost": 330_000},
}
LEADS_WITHOUT_ESTIMATE = {"Java backend developers"}

#: Where the open requirements are (set by their owners). Closed ones read
#: "Closed" whatever is stored — it follows the positions.
REQ_STAGES = {"REQ-0140": "interviewing", "REQ-0158": "sourcing", "REQ-0146": "submitted"}


def _money(values: dict[str, float]) -> dict[str, Decimal]:
    return {k: Decimal(str(v)) for k, v in values.items()}


REQUIREMENTS = [
    (
        "REQ-0151",
        "Mainframe modernization",
        "Mainframe Developer",
        "tm_consulting",
        ARJUN,
        date(2027, 1, 5),
        12,
        "Dallas, TX",
        "hybrid",
        "COBOL, DB2, CICS",
        at(2026, 10, 28),
        [
            ("won", N18, "Filled by Pinacca"),
            ("won", N18, "Filled by Pinacca"),
            ("lost", N20, "Filled by another vendor"),
            ("lost", N20, "Filled by another vendor"),
        ],
    ),
    (
        "REQ-0152",
        "Mainframe modernization",
        "Mainframe Tester",
        "tm_consulting",
        ARJUN,
        date(2027, 1, 5),
        12,
        "Dallas, TX",
        "onsite",
        "Mainframe testing, JCL",
        at(2026, 10, 28),
        [
            ("won", N18, "Filled by Pinacca"),
            ("lost", N20, "Filled by another vendor"),
            ("lost", N20, "Filled by another vendor"),
        ],
    ),
    (
        "REQ-0153",
        "Mainframe modernization",
        "Program Manager",
        "full_time",
        ARJUN,
        date(2027, 1, 12),
        None,
        "Dallas, TX",
        "hybrid",
        "Program management, PMP",
        at(2026, 10, 28),
        [("won", N18, "Filled by Pinacca")],
    ),
    (
        "REQ-0158",
        "Stripe Next platform",
        "Platform engineering squad",
        "sow_package",
        ARJUN,
        date(2027, 1, 12),
        9,
        "San Francisco, CA",
        "hybrid",
        "Go, Kubernetes, AWS",
        at(2026, 11, 4),
        [("open", None, None)] * 5,
    ),
    (
        "REQ-0146",
        "Cloud migration",
        "Cloud migration engineers",
        "sow_package",
        MEERA,
        date(2026, 12, 1),
        6,
        "Seattle, WA",
        "remote",
        "Azure, Terraform",
        at(2026, 10, 20),
        [("won", at(2026, 11, 12), "Filled by Pinacca")] + [("open", None, None)] * 3,
    ),
    (
        "REQ-0140",
        "Contractor program 2027",
        "Contractor program 2027",
        "enterprise_account",
        DAVID,
        date(2027, 1, 4),
        12,
        "Chicago, IL",
        "hybrid",
        "Java, .NET, QA",
        at(2026, 10, 15),
        [
            ("won", at(2026, 11, 6), "Filled by Pinacca"),
            ("won", at(2026, 11, 13), "Filled by Pinacca"),
            ("won", at(2026, 11, 19), "Filled by Pinacca"),
        ]
        + [("open", None, None)] * 7,
    ),
]

# ── Activities (calls, emails, meetings) ─────────────────────────────────────
# (account, contact_email|None, lead|None, type, subject, body, owner, when)
ACTIVITIES = [
    (
        "AT&T",
        "dana.brooks@att.com",
        "Mainframe modernization",
        ActivityType.MEETING,
        "Meeting with Dana Brooks",
        "Confirmed 4 dev, 3 test, 1 PM",
        ARJUN,
        at(2026, 10, 27),
    ),
    (
        "AT&T",
        "dana.brooks@att.com",
        None,
        ActivityType.CALL,
        "Call — feedback on placements",
        "Happy with both developers",
        ARJUN,
        at(2026, 11, 20),
    ),
    (
        "AT&T",
        "victor.hale@att.com",
        "Cybersecurity team",
        ActivityType.CALL,
        "Call with Victor Hale",
        "Needs a cybersecurity team in Q1",
        PRIYA,
        at(2026, 11, 24),
    ),
    (
        "AT&T",
        "omar.reyes@att.com",
        None,
        ActivityType.EMAIL,
        "Email to Omar Reyes",
        "Introduced our Java bench",
        MEERA,
        at(2026, 11, 3),
    ),
    (
        "Stripe",
        "lena.ortiz@stripe.com",
        None,
        ActivityType.EMAIL,
        "Email to Lena Ortiz",
        "Squad profiles sent",
        ARJUN,
        at(2026, 11, 22),
    ),
    (
        "Contoso Bank",
        "sarah.lee@contosobank.com",
        "Data engineering pod",
        ActivityType.CALL,
        "Call with Sarah Lee",
        "Discussed the data engineering pod",
        PRIYA,
        at(2026, 11, 23),
    ),
    (
        "Northwind Health",
        "raj.patel@northwindhealth.com",
        None,
        ActivityType.EMAIL,
        "Email to Raj Patel",
        "Asked about the Salesforce roles",
        KAVYA,
        at(2026, 11, 21),
    ),
    (
        "Fabrikam Inc",
        "emma.diaz@fabrikam.com",
        "QA lead (permanent)",
        ActivityType.MEETING,
        "Meeting with Emma Diaz",
        "QA lead role walkthrough",
        PRIYA,
        at(2026, 11, 19),
    ),
    (
        "Woodgrove Bank",
        "tom.reed@woodgrovebank.com",
        None,
        ActivityType.CALL,
        "Call with Tom Reed",
        "Contractor program check-in",
        DAVID,
        at(2026, 11, 13),
    ),
    (
        "Adatum Corp",
        "nina.shah@adatum.com",
        None,
        ActivityType.EMAIL,
        "Email to Nina Shah",
        "Cloud migration progress",
        MEERA,
        at(2026, 11, 10),
    ),
    (
        "Tailspin Toys",
        "kevin.moss@tailspintoys.com",
        None,
        ActivityType.CALL,
        "Call with Kevin Moss",
        "No hiring this year",
        KAVYA,
        at(2026, 10, 15),
    ),
]
SEED_ACTIVITY_SUBJECTS = {a[4] for a in ACTIVITIES} | {
    "Check-in call with Dana",
    "Check-in call with Lisa",
    "Check-in call with Marcus",
    "Check-in call with Sarah",
    "Check-in call with Tom",
    "Check-in call with James",
    "Check-in call with Emily",
    "Call with AT&T IT",
    "Feedback on placements",
}


async def seed(session) -> None:
    set_session_division(session, STAFFING)
    org = (
        await session.execute(select(Organization).where(Organization.slug == "pinacca"))
    ).scalar_one_or_none()
    if org is None:
        raise SystemExit("Run scripts/seed_dev_data.py first — the 'pinacca' org does not exist.")
    us = (
        await session.execute(select(Region).where(Region.org_id == org.id, Region.code == "US"))
    ).scalar_one()

    # ── users ──
    users: dict[str, User] = {}
    for email, role, first, last in USERS:
        u = (
            await session.execute(select(User).where(User.org_id == org.id, User.email == email))
        ).scalar_one_or_none()
        if u is None:
            u = User(
                org_id=org.id,
                email=email,
                region_id=us.id,
                approval_status="approved",
                entra_object_id=f"local-{uuid.uuid4()}",
                first_name=first,
                last_name=last,
                role=role,
            )
            session.add(u)
            print(f"+ User {first} {last}")
        u.first_name, u.last_name, u.role, u.division = first, last, role, STAFFING
        u.is_active, u.department = True, "Staffing"
        users[email] = u
    await session.execute(
        update(User)
        .where(User.org_id == org.id)
        .where(User.email.in_(RETIRED_USERS))
        .values(is_active=False)
    )
    await session.flush()
    uid = {e: u.id for e, u in users.items()}

    # ── retire the earlier seed's records ──
    old_accts = [
        a
        for (a,) in (
            await session.execute(
                select(Account.id).where(
                    Account.org_id == org.id,
                    Account.division == STAFFING,
                    Account.name.in_(RETIRED_ACCOUNTS),
                )
            )
        ).all()
    ]
    seeded_leads = [
        lid
        for (lid,) in (
            await session.execute(
                select(Lead.id).where(
                    Lead.org_id == org.id,
                    Lead.division == STAFFING,
                    Lead.subject.in_([s[0] for s in LEADS] + RETIRED_LEADS),
                )
            )
        ).all()
    ]
    await session.execute(
        delete(Requirement)
        .where(Requirement.org_id == org.id)
        .where(
            (Requirement.lead_id.in_(seeded_leads or [uuid.uuid4()]))
            | (Requirement.account_id.in_(old_accts or [uuid.uuid4()]))
            | Requirement.short_id.in_([r[0] for r in REQUIREMENTS])
        )
    )
    await session.execute(
        delete(Activity)
        .where(Activity.org_id == org.id)
        .where(
            (Activity.lead_id.in_(seeded_leads or [uuid.uuid4()]))
            | (Activity.account_id.in_(old_accts or [uuid.uuid4()]))
            | ((Activity.division == STAFFING) & Activity.subject.in_(SEED_ACTIVITY_SUBJECTS))
        )
    )
    # Audit rows are append-only (the database refuses a delete) — the old
    # rows stay as history of records that no longer exist, which is correct.
    await session.execute(delete(Lead).where(Lead.id.in_(seeded_leads or [uuid.uuid4()])))
    if old_accts:
        await session.execute(delete(Lead).where(Lead.account_id.in_(old_accts)))
        await session.execute(delete(Contact).where(Contact.account_id.in_(old_accts)))
        await session.execute(delete(Account).where(Account.id.in_(old_accts)))
        print(f"- retired {len(old_accts)} earlier demo accounts")
    await session.execute(
        delete(Contact).where(
            Contact.org_id == org.id,
            Contact.division == STAFFING,
            Contact.email == "kevin.shaw@att.com",
        )
    )
    await session.flush()

    # ── accounts ──
    async def industry(label: str) -> uuid.UUID:
        row = (
            await session.execute(select(IndustryType).where(IndustryType.name == label))
        ).scalar_one_or_none()
        if row is None:
            row = IndustryType(name=label)
            session.add(row)
            await session.flush()
        return row.id

    accounts: dict[str, Account] = {}
    for name, ind, city, state, web, ag, signed, ends in ACCOUNTS:
        a = (
            await session.execute(
                select(Account).where(
                    Account.org_id == org.id, Account.division == STAFFING, Account.name == name
                )
            )
        ).scalar_one_or_none()
        if a is None:
            a = Account(
                org_id=org.id,
                division=STAFFING,
                name=name,
                normalized_name=normalize_name(name),
                region_id=us.id,
                owner_user_id=uid[KAVYA],
            )
            session.add(a)
            print(f"+ Account {name}")
        a.industry_type_id = await industry(ind)
        a.address_city, a.address_state, a.website = city, state, web
        a.agreement_status, a.agreement_date, a.agreement_end_date = ag, signed, ends
        accounts[name] = a
    await session.flush()

    # ── contacts ──
    contacts: dict[str, Contact] = {}
    for acct, first, last, email, title, dept, is_hm, phone, fu, fu_note, extra in CONTACTS:
        c = (
            await session.execute(
                select(Contact).where(
                    Contact.org_id == org.id, Contact.division == STAFFING, Contact.email == email
                )
            )
        ).scalar_one_or_none()
        new = c is None
        if new:
            c = Contact(org_id=org.id, division=STAFFING, email=email, owner_user_id=uid[KAVYA])
            session.add(c)
        c.account_id, c.first_name, c.last_name, c.title = accounts[acct].id, first, last, title
        c.contact_department, c.is_hiring_manager, c.phone = dept, is_hm, phone
        c.next_follow_up_on, c.next_follow_up_note = fu, fu_note
        for k in ("reports_to", "team_size", "hires_for", "contact_source", "location"):
            setattr(c, k, extra.get(k))
        await session.flush()
        if new:
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=uid[ARJUN],
                    action="contact.created",
                    entity_type="contacts",
                    entity_id=c.id,
                    context={},
                    created_at=at(2026, 10, 14)
                    if email == "dana.brooks@att.com"
                    else at(2026, 9, 1),
                )
            )
        contacts[email] = c
    await session.flush()

    # ── leads (+ the audit rows the app would have written) ──
    st = {
        "new": LeadStatus.NEW,
        "working": LeadStatus.ENGAGED,
        "converted": LeadStatus.CONVERTED,
        "disqualified": LeadStatus.DISQUALIFIED,
    }
    leads: dict[str, Lead] = {}
    for subject, acct, hm, typ, origin, est, status, owner, created, desc, disq in LEADS:
        hm_id = contacts[hm].id if hm else None
        lead = Lead(
            org_id=org.id,
            division=STAFFING,
            subject=subject,
            account_id=accounts[acct].id,
            primary_contact_id=hm_id,
            hiring_manager_contact_id=hm_id,
            staffing_type=typ,
            lead_origin=origin,
            estimated_positions=est,
            status=st[status],
            owner_user_id=uid[owner] if owner else None,
            region_id=us.id,
            description=desc,
            close_without_conversion_reason=disq,
            created_at=created,
            updated_at=created,
            **(
                {}
                if subject in LEADS_WITHOUT_ESTIMATE
                else _money(LEAD_ESTIMATES.get(typ, {}))
            ),
        )
        session.add(lead)
        await session.flush()
        leads[subject] = lead
        actor = uid[owner] if owner else uid[KAVYA]
        if subject == "Mainframe modernization":
            # Created from a call, hiring manager identified two days later.
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=actor,
                    action="staffing.lead_created",
                    entity_type="leads",
                    entity_id=lead.id,
                    created_at=created,
                    context={"hiring_manager_contact_id": None},
                )
            )
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=actor,
                    action="staffing.lead_updated",
                    entity_type="leads",
                    entity_id=lead.id,
                    created_at=at(2026, 10, 16),
                    context={
                        "prior": {"hiring_manager_contact_id": None},
                        "hiring_manager_contact_id": str(hm_id),
                    },
                )
            )
        else:
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=actor,
                    action="staffing.lead_created",
                    entity_type="leads",
                    entity_id=lead.id,
                    created_at=created,
                    context={"hiring_manager_contact_id": str(hm_id) if hm_id else None},
                )
            )
        if status == "disqualified":
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=actor,
                    action="staffing.lead_status_changed",
                    entity_type="leads",
                    entity_id=lead.id,
                    created_at=created,
                    context={"from": "new", "to": "disqualified", "reason": disq},
                )
            )
    print(f"+ {len(LEADS)} leads")
    await session.flush()

    # ── requirements + positions ──
    by_lead: dict[str, list] = {}
    for spec in REQUIREMENTS:
        by_lead.setdefault(spec[1], []).append(spec)
    for lead_subject, specs in by_lead.items():
        lead = leads[lead_subject]
        total = 0
        for (
            sid,
            _l,
            title,
            typ,
            owner,
            start,
            months,
            loc,
            mode,
            skills,
            conv_at,
            outcomes,
        ) in specs:
            status = "open" if any(o == "open" for o, _, _ in outcomes) else "closed"
            decided = [d for o, d, _ in outcomes if d]
            req = Requirement(
                org_id=org.id,
                division=STAFFING,
                short_id=sid,
                title=title,
                staffing_type=typ,
                account_id=lead.account_id,
                lead_id=lead.id,
                hiring_manager_contact_id=lead.hiring_manager_contact_id,
                owner_user_id=uid[owner],
                region_id=us.id,
                location=loc,
                work_mode=mode,
                skills=skills,
                start_date=start,
                duration_months=months,
                status=status,
                closed_at=max(decided) if status == "closed" else None,
                created_at=conv_at,
                updated_at=conv_at,
                **_money(REQ_RATES.get(sid, {})),
                stage=REQ_STAGES.get(sid, "open"),
            )
            session.add(req)
            await session.flush()
            # Seats hang off a ROLE (0104). The seed builds single-role
            # requirements, mirroring what the create form still produces.
            role = RequirementRole(
                org_id=org.id,
                requirement_id=req.id,
                seq=1,
                title=title,
                staffing_type=typ,
                stage=REQ_STAGES.get(sid, "open"),
                status=status,
                closed_at=max(decided) if status == "closed" else None,
                location=loc,
                work_mode=mode,
                skills=skills,
                start_date=start,
                duration_months=months,
                created_at=conv_at,
                updated_at=conv_at,
                **_money(REQ_RATES.get(sid, {})),
            )
            session.add(role)
            await session.flush()
            total += len(outcomes)
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=uid[owner],
                    action="staffing.requirement_created",
                    entity_type="requirements",
                    entity_id=req.id,
                    created_at=conv_at,
                    context={"short_id": sid, "title": title, "positions": len(outcomes)},
                )
            )
            for seq, (outcome, when, note) in enumerate(outcomes, start=1):
                session.add(
                    RequirementPosition(
                        org_id=org.id,
                        requirement_id=req.id,
                        role_id=role.id,
                        seq=seq,
                        outcome=outcome,
                        outcome_reason=note,
                        decided_by_user_id=uid[owner] if when else None,
                        decided_at=when,
                    )
                )
                if when:
                    session.add(
                        AuditLog(
                            org_id=org.id,
                            user_id=uid[owner],
                            action=f"staffing.position_{outcome}",
                            entity_type="requirements",
                            entity_id=req.id,
                            created_at=when,
                            context={"seq": seq, "reason": note},
                        )
                    )
            if status == "closed":
                session.add(
                    AuditLog(
                        org_id=org.id,
                        user_id=uid[owner],
                        action="staffing.requirement_closed",
                        entity_type="requirements",
                        entity_id=req.id,
                        created_at=max(decided),
                        context={"status": "closed"},
                    )
                )
        conv_at = specs[0][10]
        session.add(
            AuditLog(
                org_id=org.id,
                user_id=lead.owner_user_id or uid[KAVYA],
                action="staffing.lead_converted",
                entity_type="leads",
                entity_id=lead.id,
                created_at=conv_at,
                context={"requirements": len(specs), "positions": total},
            )
        )
    print(f"+ {len(REQUIREMENTS)} requirements")

    # ── activities ──
    for acct, email, lead_subject, typ, subject, body, owner, when in ACTIVITIES:
        session.add(
            Activity(
                org_id=org.id,
                division=STAFFING,
                activity_type=typ,
                subject=subject,
                body=body,
                occurred_at=when,
                account_id=accounts[acct].id,
                contact_id=contacts[email].id if email else None,
                lead_id=leads[lead_subject].id if lead_subject else None,
                owner_user_id=uid[owner],
                owner_role="staffing",
            )
        )
    print(f"+ {len(ACTIVITIES)} activities")
    await session.commit()
    print("Staffing seed complete.")


async def main() -> None:
    async with get_session_factory()() as session:
        await seed(session)


if __name__ == "__main__":
    asyncio.run(main())
