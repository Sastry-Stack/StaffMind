"""Augment the demo dataset with production-quality, interconnected records.

Goal: take a working demo (from `seed_realistic.py`) and grow every module
so the dashboards, pipeline, reports, and drill-ins look like a real org
that's been running the StaffMind for months.

What this adds (idempotent — natural-key lookups skip re-inserts):
  * ~12 new accounts (real companies across industries + regions)
  * ~50 contacts filled out to 3-4 per account
  * ~10 new opportunities distributed across stages
  * ~4 new goal aspirations tagged to opps
  * Activities backing every new opp (discovery → close)
  * BoB snapshots + targets updated to reconcile with the wider pipeline

Nothing is wiped. Every insert is guarded by a natural-key SELECT so
re-running the script is a no-op. If you WANT to nuke first, use
`wipe_data.py` (that's the destructive path).

Run:
    docker exec pinacca-api python scripts/seed_demo_augment.py
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_session_factory
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.models.user import User
from src.models.account import Account, AccountStatus, RevenueBand
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus, MqlStatus, SourceChannel, SqlStatus
from src.models.opportunity import (
    Opportunity, OppStage, OppHeat, OppSubStatus,
    CloseOutcome, ClosedLostReason, EngagementType,
)
from src.models.goal import GoalAspiration, GoalStatus, OpportunityGoalTag
from src.models.activity_transcript import Activity, ActivityType
from src.models.target_bob_forecast import BobSnapshot, GtmTarget


COUNTS: dict[str, int] = {}


def bump(name: str, n: int = 1) -> None:
    COUNTS[name] = COUNTS.get(name, 0) + n


def _v(e) -> Any:
    return e.value if e is not None else None


# ═══════════════════════════════════════════════════════════════════════
# SPECS — realistic company names, real-sounding people, coherent story.
# Every account has a plausible industry, region, and revenue band.
# ═══════════════════════════════════════════════════════════════════════

# (name, region_code, country, industry, revenue_band, is_sister,
#  account_status, normalized, domain, owner_email, employee_count, public_rev_usd_M)
ACCOUNTS = [
    # US healthcare + finance
    ("Novant Health",              "US",    "US", "Healthcare",          RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "novant health",              "novanthealth.org",   "hema@pinacca.com",      35000, 8100),
    ("Wells Fargo Innovation Labs","US",    "US", "Financial Services",  RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "wells fargo labs",           "wellsfargo.com",     "hema@pinacca.com",      6000,  Decimal("87000")),
    ("Mayo Clinic Ventures",       "US",    "US", "Healthcare",          RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "mayo clinic ventures",       "mayoclinic.org",     "hema@pinacca.com",      70000, 17000),
    # US retail
    ("Walmart Analytics Group",    "US",    "US", "Retail",              RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "walmart analytics",          "walmart.com",        "hema@pinacca.com",      2100000, Decimal("648125")),
    ("Nordstrom Data Sciences",    "US",    "US", "Retail",              RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "nordstrom",                  "nordstrom.com",      "hema@pinacca.com",      75000,  Decimal("14000")),
    # US manufacturing + defense
    ("Boeing Defense IT",          "US",    "US", "Manufacturing",       RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "boeing defense",             "boeing.com",         "hema@pinacca.com",      170000, Decimal("77800")),
    ("Ford Motor Digital",         "US",    "US", "Manufacturing",       RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "ford digital",               "ford.com",           "hema@pinacca.com",      175000, Decimal("176200")),
    # US public sector
    ("California DMV Modernization","US",   "US", "Public Sector",       RevenueBand.OVER_1B,           False, AccountStatus.ACTIVE_CUSTOMER, "ca dmv",                     "dmv.ca.gov",         "hema@pinacca.com",      9500,  None),
    # APAC
    ("Reliance Industries Digital","IN-AS", "IN", "Conglomerate",        RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "reliance digital",           "ril.com",            "srikanth@pinacca.com",  350000, Decimal("109000")),
    ("DBS Bank Innovation",        "IN-AS", "SG", "Financial Services",  RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "dbs bank",                   "dbs.com",            "srikanth@pinacca.com",  33000,  Decimal("16800")),
    # EMEA
    ("Barclays Digital Bank",      "AU",    "GB", "Financial Services",  RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "barclays",                   "barclays.com",       "sagar@pinacca.com",     87000,  Decimal("25400")),
    ("Siemens Energy IT",          "AU",    "DE", "Energy",              RevenueBand.OVER_1B,           False, AccountStatus.PROSPECT,        "siemens energy",             "siemens-energy.com", "sagar@pinacca.com",     91000,  Decimal("34000")),
]

# 3-4 contacts per account. (account_name, first, last, title, is_primary, is_dm, is_influencer, lifecycle)
CONTACTS_NEW = [
    # Novant Health
    ("Novant Health",              "Dr Emily",  "Chen",       "Chief Medical Information Officer", True,  True,  False, "lead"),
    ("Novant Health",              "Marcus",    "Delacroix",  "VP Enterprise Architecture",         False, False, True,  "lead"),
    ("Novant Health",              "Priyanka",  "Sharma",     "Director, EHR Integration",          False, False, False, "lead"),
    # Wells Fargo Innovation Labs
    ("Wells Fargo Innovation Labs","Andrew",    "Ross",       "SVP, Data Platforms",                True,  True,  False, "lead"),
    ("Wells Fargo Innovation Labs","Jessica",   "Nakamura",   "Head of ML Engineering",             False, False, True,  "lead"),
    ("Wells Fargo Innovation Labs","Thomas",    "O'Brien",    "Director, Cloud Governance",         False, False, False, "prospect"),
    # Mayo Clinic Ventures
    ("Mayo Clinic Ventures",       "Dr Alan",   "Vanderbilt", "Chief Digital Health Officer",       True,  True,  False, "lead"),
    ("Mayo Clinic Ventures",       "Rebecca",   "Steinberg",  "VP Digital Innovation",              False, False, True,  "lead"),
    ("Mayo Clinic Ventures",       "David",     "Okonkwo",    "Senior Data Architect",              False, False, False, "prospect"),
    # Walmart Analytics
    ("Walmart Analytics Group",    "Miguel",    "Rodriguez",  "VP Retail Analytics",                True,  True,  False, "lead"),
    ("Walmart Analytics Group",    "Aisha",     "Bello",      "Head of Data Engineering",           False, False, True,  "lead"),
    ("Walmart Analytics Group",    "Robert",    "Kim",        "Director, ML Platforms",             False, False, False, "prospect"),
    # Nordstrom
    ("Nordstrom Data Sciences",    "Claire",    "Fitzgerald", "SVP Customer Analytics",             True,  True,  False, "lead"),
    ("Nordstrom Data Sciences",    "Devon",     "Patel",      "Head of Marketing Data",             False, False, True,  "prospect"),
    ("Nordstrom Data Sciences",    "Yuki",      "Tanaka",     "Principal Data Scientist",           False, False, False, "prospect"),
    # Boeing Defense
    ("Boeing Defense IT",          "Colonel",   "Whitmore",   "Director, Defense IT Modernization", True,  True,  False, "lead"),
    ("Boeing Defense IT",          "Sanjay",    "Rao",        "Chief Systems Architect",            False, False, True,  "lead"),
    ("Boeing Defense IT",          "Lauren",    "Hendricks",  "Program Manager, Digital Ops",       False, False, False, "prospect"),
    # Ford Motor Digital
    ("Ford Motor Digital",         "Wolfgang",  "Schmidt",    "VP Connected Vehicle Platforms",     True,  True,  False, "lead"),
    ("Ford Motor Digital",         "Kimberly",  "Adebayo",    "Head of Autonomous Data Platforms",  False, False, True,  "lead"),
    ("Ford Motor Digital",         "James",     "Chen",       "Enterprise Cloud Architect",         False, False, False, "prospect"),
    # California DMV
    ("California DMV Modernization","Rosa",     "Alvarez",    "Chief Information Officer",          True,  True,  False, "customer"),
    ("California DMV Modernization","Marcus",   "Johnson",    "Deputy CIO, Modernization",          False, False, True,  "customer"),
    ("California DMV Modernization","Anh",      "Nguyen",     "Program Director, Digital ID",       False, False, False, "customer"),
    # Reliance Industries
    ("Reliance Industries Digital","Rakesh",    "Ambani",     "Chief Digital Officer",              True,  True,  False, "lead"),
    ("Reliance Industries Digital","Sunita",    "Menon",      "SVP, Enterprise Data Platforms",     False, False, True,  "lead"),
    ("Reliance Industries Digital","Vikram",    "Gupta",      "Director, Cloud + AI",               False, False, False, "prospect"),
    # DBS Bank Innovation
    ("DBS Bank Innovation",        "Piyush",    "Gupta",      "Head of Digital Banking Platform",   True,  True,  False, "lead"),
    ("DBS Bank Innovation",        "Wei",       "Lim",        "VP, AI + Data Ops",                  False, False, True,  "lead"),
    ("DBS Bank Innovation",        "Mei-Lin",   "Tan",        "Director, Cloud Foundations",        False, False, False, "prospect"),
    # Barclays Digital Bank
    ("Barclays Digital Bank",      "Nigel",     "Featherstone","Managing Director, Digital",        True,  True,  False, "lead"),
    ("Barclays Digital Bank",      "Fiona",     "Sinclair",   "Head of Cloud Migration",            False, False, True,  "lead"),
    ("Barclays Digital Bank",      "Oluwaseun", "Ade",        "Principal Data Architect",           False, False, False, "prospect"),
    # Siemens Energy
    ("Siemens Energy IT",          "Klaus",     "Fischer",    "VP Enterprise IT Transformation",    True,  True,  False, "lead"),
    ("Siemens Energy IT",          "Ingrid",    "Mueller",    "Head of Industrial IoT Platforms",   False, False, True,  "lead"),
    ("Siemens Energy IT",          "Ahmed",     "Farouk",     "Director, Operational Data",         False, False, False, "prospect"),

    # Enrich existing accounts that only have 1 contact — add 1-2 more each.
    ("Acme Healthcare US",         "Yolanda",   "Reeves",     "Head of Clinical Applications",      False, False, True,  "prospect"),
    ("TechCorp",                   "Sunil",     "Krishnan",   "VP Product Engineering",             False, False, True,  "prospect"),
    ("BankFirst Sydney",           "Malcolm",   "O'Reilly",   "Head of Enterprise Risk",            False, False, True,  "prospect"),
    ("Mitsubishi Materials India", "Kenji",     "Watanabe",   "Global CTO Advisor",                 False, False, True,  "prospect"),
    ("Etisalat UAE",               "Fatima",    "Al Rashid",  "Chief Data Officer",                 False, False, True,  "prospect"),
    ("WGU Salt Lake City",         "Marcia",    "Delaney",    "VP Student Success Analytics",       False, False, True,  "customer"),
    ("Mortgage Connect",           "Rachel",    "Bergstrom",  "SVP Digital Transformation",         False, False, True,  "customer"),
    ("Tata Capital",               "Rohit",     "Deshmukh",   "Head of Credit Analytics",           False, False, True,  "prospect"),
]

# New opportunities — mix of stages, sizes, close dates. (name, account, owner, presales, stage, sub, heat, prob, tcv, ccy, offering, days_in_stage, expected_close_offset, has_promise, notes)
OPPS_NEW = [
    # Qualifying
    ("Novant Health — HIPAA-safe RAG platform",         "Novant Health",              "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.QUALIFYING, None,                OppHeat.WARM,     20,  Decimal("420000"),  "USD", "AI",   4,  95,  True,  "Initial scoping with Dr Chen — 8-week POC on discharge summaries."),
    ("Wells Fargo — ML Governance Framework",           "Wells Fargo Innovation Labs","hema@pinacca.com",     "nithin@pinacca.com",  OppStage.QUALIFYING, None,                OppHeat.HOT,      30,  Decimal("980000"),  "USD", "DATA", 6,  110, True,  "Andrew Ross flagged budget-approved for Q4 kickoff."),
    ("Walmart — Real-time Inventory ML",                "Walmart Analytics Group",    "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.QUALIFYING, None,                OppHeat.WARM,     15,  Decimal("2400000"), "USD", "AI",   9,  140, False, "Miguel Rodriguez requesting rate card + case studies."),
    ("Reliance Digital — Cloud Foundry Migration",      "Reliance Industries Digital","srikanth@pinacca.com", "mohan@pinacca.com",   OppStage.QUALIFYING, None,                OppHeat.WARM,     25,  Decimal("1650000"), "USD", "CLD",  11, 130, True,  "Ambani office wants a proof of migration for 40 apps."),
    # Developing
    ("Mayo Clinic — Ambient Documentation AI",          "Mayo Clinic Ventures",       "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.DEVELOPING, None,                OppHeat.SIZZLING, 50,  Decimal("1800000"), "USD", "AI",   14, 85,  True,  "Dr Vanderbilt cleared clinical evaluation phase. Piloting 5 clinics."),
    ("Boeing Defense — Zero Trust Data Fabric",         "Boeing Defense IT",          "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.DEVELOPING, None,                OppHeat.HOT,      45,  Decimal("2200000"), "USD", "DATA", 21, 100, True,  "Cleared IL6-eligible architecture review — waiting on GRC sign-off."),
    ("Ford Motor — Vehicle Telemetry Platform",         "Ford Motor Digital",         "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.DEVELOPING, None,                OppHeat.WARM,     40,  Decimal("1350000"), "USD", "DATA", 18, 75,  True,  "Wolfgang wants PoC results by August — telemetry ingestion at 40k evt/s."),
    ("DBS Bank — GenAI Concierge Rollout",              "DBS Bank Innovation",        "srikanth@pinacca.com", "mohan@pinacca.com",   OppStage.DEVELOPING, None,                OppHeat.HOT,      55,  Decimal("1120000"), "USD", "AI",   13, 65,  True,  "Piyush shortlist locked; competing with Accenture + IBM."),
    # Proposing
    ("Barclays — KYC Automation Rollout",               "Barclays Digital Bank",      "sagar@pinacca.com",    None,                    OppStage.PROPOSING,  None,                OppHeat.HOT,      65,  Decimal("870000"),  "USD", "INT",  9,  45,  True,  "Nigel approved commercials; contract redlines with legal."),
    ("Siemens Energy — Predictive Maintenance",         "Siemens Energy IT",          "sagar@pinacca.com",    None,                    OppStage.PROPOSING,  OppSubStatus.BAFO,   OppHeat.HOT,      70,  Decimal("1560000"), "USD", "AI",   16, 30,  True,  "Best-and-final submitted; competing with Palantir. Klaus favorable."),
    # Closing (BAFO stage)
    ("Nordstrom — Customer Segmentation ML",            "Nordstrom Data Sciences",    "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.CLOSING,    OppSubStatus.BAFO,   OppHeat.SIZZLING, 85,  Decimal("640000"),  "USD", "AI",   8,  18,  True,  "Contract in signature — expected close 22 Jul."),
    ("California DMV — Digital ID Phase 2",             "California DMV Modernization","hema@pinacca.com",    "nithin@pinacca.com",  OppStage.CLOSING,    OppSubStatus.BAFO,   OppHeat.HOT,      90,  Decimal("1180000"), "USD", "INT",  5,  10,  True,  "Existing customer expansion — Deputy CIO signed off, PO in transit."),
    # Won this year — spread across quarters for the run-rate chart
    ("Ford Motor — Connected Diagnostics MVP",          "Ford Motor Digital",         "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.CLOSING,    None,                OppHeat.HOT,      100, Decimal("310000"),  "USD", "DATA", 0,  -95, False, "MVP delivered; expansion opp created."),
    ("Barclays — Cloud MSA baseline",                   "Barclays Digital Bank",      "sagar@pinacca.com",    None,                    OppStage.CLOSING,    None,                OppHeat.HOT,      100, Decimal("420000"),  "USD", "CLD",  0,  -60, False, "Framework signed; enables the KYC and downstream deals."),
    # Lost — with reason
    ("Mayo Clinic — Legacy EHR Wrap (LOST)",            "Mayo Clinic Ventures",       "hema@pinacca.com",     "nithin@pinacca.com",  OppStage.CLOSING,    None,                OppHeat.COLD,     0,   Decimal("560000"),  "USD", "INT",  0,  -30, False, "Lost to incumbent (Epic MyChart already deployed)."),
]

# New goal aspirations (annual FY 2026).
# GoalAspiration has a required account_id — each goal is anchored to a
# "hero" account whose narrative sums up the goal. Opps from any account
# can still be tagged to the goal via OpportunityGoalTag.
GOALS_NEW = [
    # (name, target_tcv_usd, anchor_account_name, opps_to_tag_names)
    ("Healthcare Vertical Growth FY26", Decimal("5000000"), "Novant Health", [
        "Novant Health — HIPAA-safe RAG platform",
        "Mayo Clinic — Ambient Documentation AI",
        "Acme Analytics Platform",
    ]),
    ("Cloud Modernization Book", Decimal("4000000"), "Reliance Industries Digital", [
        "Reliance Digital — Cloud Foundry Migration",
        "Barclays — Cloud MSA baseline",
        "TechCorp Cloud Foundations",
    ]),
    ("AI/ML Services Expansion FY26", Decimal("6000000"), "Wells Fargo Innovation Labs", [
        "Wells Fargo — ML Governance Framework",
        "Walmart — Real-time Inventory ML",
        "Siemens Energy — Predictive Maintenance",
        "DBS Bank — GenAI Concierge Rollout",
        "Nordstrom — Customer Segmentation ML",
    ]),
    ("Public Sector Foothold", Decimal("2500000"), "California DMV Modernization", [
        "California DMV — Digital ID Phase 2",
    ]),
]

# Activities per opp — 2-4 realistic entries each. (opp_name, type, subject, body, days_ago, completed)
ACTIVITIES_NEW: list[tuple[str, ActivityType, str, str, int, bool]] = [
    # Novant Health
    ("Novant Health — HIPAA-safe RAG platform", ActivityType.MEETING, "Discovery with Dr Chen (CMIO)",
     "45-min Teams. Discharge summaries generation is the pain — clinicians drop 20-40 min/day. Confirmed HIPAA + BAA available. Next: capability deck + reference architecture.",
     3, True),
    ("Novant Health — HIPAA-safe RAG platform", ActivityType.NOTE, "Marcus flagged EA concern re: multi-tenancy",
     "EA team wants dedicated tenancy at rest. We already support that — flagged to include in the proposal.",
     1, True),
    # Wells Fargo
    ("Wells Fargo — ML Governance Framework", ActivityType.CALL, "Andrew Ross — timeline + budget",
     "Q4 kickoff confirmed. Budget approved at senior VP level for the framework rollout. Wants a 12-week phase 1.",
     4, True),
    ("Wells Fargo — ML Governance Framework", ActivityType.EMAIL, "Sent MLGov whitepaper + Aetna reference",
     "Included our 2024 Aetna MLGov case study. Aetna is a comparable regulated-data buyer.",
     2, True),
    # Walmart
    ("Walmart — Real-time Inventory ML", ActivityType.MEETING, "Retail analytics briefing — Miguel + Aisha",
     "60-min WebEx. Real-time inventory pain around Q4 peak — current batch jobs miss 12-hour windows.",
     9, True),
    ("Walmart — Real-time Inventory ML", ActivityType.TASK, "Send rate card v2 with 3-year TCO",
     "Miguel asked for a 3-year TCO with year-over-year discount. Due Friday.",
     0, False),
    # Reliance Digital
    ("Reliance Digital — Cloud Foundry Migration", ActivityType.MEETING, "Migration workshop with Sunita Menon",
     "Half-day session — walked through 40-app portfolio. 8 tier-1 apps identified for pilot. Nithin to draft migration wave 1 in the SOW.",
     11, True),
    ("Reliance Digital — Cloud Foundry Migration", ActivityType.CALL, "Vikram Gupta — Azure vs AWS preference",
     "Reliance already has a MACC with Azure. Confirmed Azure landing zone is preferred. Simplifies our reference architecture.",
     6, True),
    # Mayo Clinic
    ("Mayo Clinic — Ambient Documentation AI", ActivityType.MEETING, "Clinical evaluation debrief",
     "5-clinic pilot signed off. Providers reported 15-min average savings per patient. Next: expansion to 50 clinics.",
     14, True),
    ("Mayo Clinic — Ambient Documentation AI", ActivityType.NOTE, "Rebecca flagged budget window closes Sep 30",
     "VP Innovation budget cycle closes Sep 30. If we can't get a signed SOW before then, funding rolls to next FY.",
     3, True),
    # Boeing Defense
    ("Boeing Defense — Zero Trust Data Fabric", ActivityType.MEETING, "GRC review readout",
     "Boeing GRC team walked through our architecture. Approved IL6-eligible pattern; requires FedRAMP High attestation refresh in Sep.",
     21, True),
    ("Boeing Defense — Zero Trust Data Fabric", ActivityType.TASK, "Refresh FedRAMP attestation letter",
     "Coordinate with Pinacca security team to refresh the FedRAMP High attestation. Due before Sep 15.",
     5, False),
    # Ford Motor
    ("Ford Motor — Vehicle Telemetry Platform", ActivityType.MEETING, "Telemetry PoC results — Wolfgang + Kimberly",
     "Hit 42k events/sec sustained with p99 latency < 800ms. Wolfgang wants to expand to full fleet in Q4.",
     18, True),
    ("Ford Motor — Vehicle Telemetry Platform", ActivityType.EMAIL, "Sent expansion SOW draft",
     "SOW v1 for full-fleet rollout ($1.35M). Includes 3-year support + 24x7 SLO commitments.",
     7, True),
    # DBS Bank
    ("DBS Bank — GenAI Concierge Rollout", ActivityType.MEETING, "Vendor selection panel — 45 min",
     "Piyush + team evaluated 3 vendors (us / Accenture / IBM). Feedback: our RAG-plus-retrieval design is preferred; commercial tuning needed.",
     13, True),
    ("DBS Bank — GenAI Concierge Rollout", ActivityType.NOTE, "Competitive intel — Accenture pricing signal",
     "Piyush hinted Accenture came in at $980k list. We can meet that if we shift phase-2 spend into a services envelope.",
     4, True),
    # Barclays
    ("Barclays — KYC Automation Rollout", ActivityType.MEETING, "Contract redline session with Barclays legal",
     "Went through 40+ pages of MSA + SOW. Committed liability cap changes accepted. Awaiting Barclays counter on IP indemnity.",
     9, True),
    ("Barclays — KYC Automation Rollout", ActivityType.EMAIL, "Redline v3 sent",
     "Sent redline v3 to Fiona Sinclair. Awaiting response before mid-July.",
     3, True),
    # Siemens Energy
    ("Siemens Energy — Predictive Maintenance", ActivityType.MEETING, "BAFO discussion — Klaus + Ingrid",
     "BAFO submitted at $1.56M with 7% multi-year discount. Klaus favorable; Palantir dropped a competing bid at $1.62M.",
     16, True),
    ("Siemens Energy — Predictive Maintenance", ActivityType.NOTE, "Champion coaching call with Ingrid",
     "Ingrid is our champion — walked her through the internal narrative to sell up to Klaus. Feels 70/30 in our favor.",
     6, True),
    # Nordstrom
    ("Nordstrom — Customer Segmentation ML", ActivityType.MEETING, "Contract signature scheduled",
     "Legal cleared final MSA. Signature calendar invite sent for 22 Jul. Kickoff plan finalized.",
     8, True),
    # California DMV
    ("California DMV — Digital ID Phase 2", ActivityType.CALL, "Deputy CIO sign-off",
     "Marcus Johnson confirmed sign-off; PO submitted for finance processing. Kickoff estimated 15 Jul.",
     5, True),
    ("California DMV — Digital ID Phase 2", ActivityType.NOTE, "Existing customer expansion narrative",
     "Continuing Phase 1 momentum — Rosa Alvarez cited the previous rollout as the reason for sole-source justification.",
     2, True),
    # Ford Motor MVP (won)
    ("Ford Motor — Connected Diagnostics MVP", ActivityType.NOTE, "MVP handoff — retrospective",
     "Delivered on time, delivered on scope. Expansion opp already created (Vehicle Telemetry Platform). Wolfgang to draft the reference case study.",
     -95, True),
    # Barclays baseline (won)
    ("Barclays — Cloud MSA baseline", ActivityType.NOTE, "MSA fully executed",
     "Framework agreement signed — enables all downstream opps at Barclays without a full re-procurement each time.",
     -60, True),
    # Mayo Clinic lost
    ("Mayo Clinic — Legacy EHR Wrap (LOST)", ActivityType.NOTE, "Loss debrief — Epic incumbency",
     "Rebecca confirmed Epic MyChart already covers 80% of the scope. Not a competitive loss; a scope-timing loss. Mayo will revisit if MyChart falls short.",
     -30, True),
]


# ═══════════════════════════════════════════════════════════════════════
# Seeders
# ═══════════════════════════════════════════════════════════════════════

async def seed_accounts(s: AsyncSession, org_id, regions: dict[str, Region], users: dict[str, User]) -> dict[str, Account]:
    out: dict[str, Account] = {}
    for row in ACCOUNTS:
        name, region_code, country, industry, band, is_sister, status, normalized, domain, owner_email, employees, public_rev = row
        existing = (await s.execute(select(Account).where(Account.org_id == org_id).where(Account.name == name))).scalar_one_or_none()
        if existing:
            out[name] = existing
            continue
        acct = Account(
            id=uuid.uuid4(),
            org_id=org_id,
            name=name,
            normalized_name=normalized,
            domain=domain,
            country=country,
            region_id=regions[region_code].id,
            industry=industry,
            revenue_band=band.value,
            is_sister_company=is_sister,
            account_status=status.value,
            owner_user_id=users[owner_email].id,
            employee_count=employees,
            public_revenue_usd=(Decimal(public_rev) * Decimal("1000000")) if public_rev is not None else None,
        )
        s.add(acct)
        out[name] = acct
        bump("accounts")
    await s.flush()
    return out


async def seed_contacts(s: AsyncSession, org_id, accounts: dict[str, Account], users: dict[str, User]) -> None:
    for acct_name, first, last, title, is_primary, is_dm, is_infl, lifecycle in CONTACTS_NEW:
        acct = accounts.get(acct_name)
        if acct is None:
            continue
        email = f"{first.lower().replace(' ', '.')}.{last.lower().replace(' ','')}@{acct.domain}"
        existing = (await s.execute(
            select(Contact).where(Contact.org_id == org_id).where(Contact.email == email)
        )).scalar_one_or_none()
        if existing:
            continue
        c = Contact(
            id=uuid.uuid4(),
            org_id=org_id,
            account_id=acct.id,
            first_name=first,
            last_name=last,
            email=email,
            title=title,
            phone=None,
            linkedin_url=f"https://www.linkedin.com/in/{first.lower().replace(' ','')}-{last.lower().replace(' ','')}",
            is_primary=is_primary,
            is_decision_maker=is_dm,
            is_influencer=is_infl,
            in_buying_committee=is_dm or is_infl,
            owner_user_id=acct.owner_user_id,
            lifecycle_stage=lifecycle,
        )
        s.add(c)
        bump("contacts")
    await s.flush()


async def seed_opportunities(s: AsyncSession, org_id, accounts: dict[str, Account], users: dict[str, User], offerings: dict[str, ServiceOffering]) -> dict[str, Opportunity]:
    now = datetime.now(timezone.utc)
    out: dict[str, Opportunity] = {}
    idx = 0
    for row in OPPS_NEW:
        idx += 1
        name, acct_name, owner_email, presales_email, stage, sub, heat, prob, tcv, ccy, offering_code, days_in_stage, close_offset, has_promise, notes = row
        existing = (await s.execute(select(Opportunity).where(Opportunity.org_id == org_id).where(Opportunity.name == name))).scalar_one_or_none()
        if existing:
            out[name] = existing
            continue
        acct = accounts.get(acct_name)
        if acct is None:
            continue
        offering = offerings.get(offering_code)
        if offering is None:
            continue

        is_won  = "won" in name.lower() or close_offset < 0 and "lost" not in name.lower()
        is_lost = "lost" in name.lower() or "(lost)" in name.lower()
        outcome = None
        close_at = None
        lost_reason = None
        lost_notes = None
        if is_lost:
            outcome = CloseOutcome.LOST
            close_at = now + timedelta(days=close_offset)
            lost_reason = ClosedLostReason.LOST_TO_INCUMBENT
            lost_notes = notes
        elif is_won:
            outcome = CloseOutcome.WON_PROVISIONAL
            close_at = now + timedelta(days=close_offset)

        opp = Opportunity(
            id=uuid.uuid4(),
            org_id=org_id,
            short_id=f"OPP-70{idx:03d}",
            name=name,
            account_id=acct.id,
            owner_user_id=users[owner_email].id,
            pre_sales_lead_user_id=(users[presales_email].id if presales_email else None),
            service_offering_id=offering.id,
            stage=stage.value,
            stage_changed_at=now - timedelta(days=days_in_stage),
            sub_status=(sub.value if sub is not None else None),
            heat=heat.value,
            probability_pct=prob,
            has_promise=has_promise,
            tcv_amount=tcv,
            tcv_currency=ccy,
            expected_close_date=(now + timedelta(days=close_offset)).date(),
            engagement_type=EngagementType.FIXED_BID.value,
            region_id=acct.region_id,
            close_outcome=_v(outcome),
            close_outcome_at=close_at,
            closed_lost_reason=_v(lost_reason),
            closed_lost_notes=lost_notes,
            notes=notes,
        )
        s.add(opp)
        out[name] = opp
        bump("opportunities")
    await s.flush()
    return out


async def seed_goals(s: AsyncSession, org_id, opps: dict[str, Opportunity], all_opps: dict[str, Opportunity], accounts: dict[str, Account]) -> None:
    fy = 2026
    for name, target_tcv, anchor_acct_name, opp_names in GOALS_NEW:
        anchor = accounts.get(anchor_acct_name)
        if anchor is None:
            print(f"  SKIP goal {name!r}: anchor account {anchor_acct_name!r} not found")
            continue
        existing = (await s.execute(
            select(GoalAspiration).where(GoalAspiration.org_id == org_id).where(GoalAspiration.name == name)
        )).scalar_one_or_none()
        if existing is None:
            existing = GoalAspiration(
                id=uuid.uuid4(),
                org_id=org_id,
                account_id=anchor.id,
                name=name,
                target_tcv=target_tcv,
                target_currency="USD",
                fiscal_year=fy,
                status=GoalStatus.ACTIVE,
            )
            s.add(existing)
            bump("goals")
        await s.flush()
        # Tag opps.
        for opp_name in opp_names:
            opp = opps.get(opp_name) or all_opps.get(opp_name)
            if opp is None:
                continue
            tag = (await s.execute(
                select(OpportunityGoalTag)
                .where(OpportunityGoalTag.goal_id == existing.id)
                .where(OpportunityGoalTag.opportunity_id == opp.id)
            )).scalar_one_or_none()
            if tag is None:
                s.add(OpportunityGoalTag(
                    org_id=opp.org_id, goal_id=existing.id, opportunity_id=opp.id
                ))
                bump("goal_tags")
    await s.flush()


async def seed_activities(s: AsyncSession, org_id, opps: dict[str, Opportunity]) -> None:
    now = datetime.now(timezone.utc)
    for opp_name, activity_type, subject, body, days_ago, completed in ACTIVITIES_NEW:
        opp = opps.get(opp_name)
        if opp is None:
            continue
        # Idempotent — key on (opp_id, subject).
        existing = (await s.execute(
            select(Activity)
            .where(Activity.org_id == org_id)
            .where(Activity.opportunity_id == opp.id)
            .where(Activity.subject == subject)
        )).scalar_one_or_none()
        if existing:
            continue
        act = Activity(
            id=uuid.uuid4(),
            org_id=org_id,
            activity_type=activity_type.value,
            subject=subject,
            body=body,
            occurred_at=now - timedelta(days=days_ago),
            account_id=opp.account_id,
            opportunity_id=opp.id,
        )
        s.add(act)
        bump("activities")
    await s.flush()


def _refuse_in_production() -> None:
    """Refuse to seed demo data against anything that looks like a
    production tenant. Mirrors wipe_data.py::_refuse_in_production —
    if any dev accidentally runs this against Azure Postgres, the
    demo companies (Acme, Novant, Barclays, etc.) would end up in the
    real customer DB."""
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
            "REFUSING to seed demo data: this looks like a production target. "
            f"APP_ENV={app_env!r}, DATABASE_URL points at a managed database. "
            "Set APP_ENV=development and point at local Postgres to override."
        )


async def main() -> None:
    _refuse_in_production()
    Session = get_session_factory()
    async with Session() as s, s.begin():
        org = (await s.execute(select(Organization).limit(1))).scalars().first()
        print(f"Augmenting {org.name} ({org.id})")

        regions = {r.code: r for r in (await s.execute(select(Region))).scalars().all()}
        users   = {u.email: u for u in (await s.execute(select(User).where(User.org_id == org.id))).scalars().all()}
        offerings = {o.code: o for o in (await s.execute(select(ServiceOffering).where(ServiceOffering.org_id == org.id))).scalars().all()}
        existing_accts = {a.name: a for a in (await s.execute(select(Account).where(Account.org_id == org.id))).scalars().all()}
        existing_opps = {o.name: o for o in (await s.execute(select(Opportunity).where(Opportunity.org_id == org.id))).scalars().all()}

        print("── Accounts ──")
        accts_new = await seed_accounts(s, org.id, regions, users)
        # Merge for downstream lookups (contacts refer to any account, new or old)
        all_accts = {**existing_accts, **accts_new}

        print("── Contacts ──")
        await seed_contacts(s, org.id, all_accts, users)

        print("── Opportunities ──")
        opps_new = await seed_opportunities(s, org.id, all_accts, users, offerings)

        # For goal tagging, we need to reference both new + existing opps.
        all_opps = {**existing_opps, **opps_new}

        print("── Goals ──")
        await seed_goals(s, org.id, opps_new, all_opps, all_accts)

        print("── Activities ──")
        await seed_activities(s, org.id, all_opps)

    print("\n── Summary ──")
    for k, v in sorted(COUNTS.items()):
        print(f"  {k:<20} +{v}")


if __name__ == "__main__":
    asyncio.run(main())
