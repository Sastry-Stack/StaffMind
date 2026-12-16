#!/usr/bin/env python3
"""Seed a realistic "day-at-Pinacca" dataset for E2E browser tests.

This script mimics a real day at Pinacca Inc: people you'd recognize from
the V&R doc (Kannan, Satya, Hema, Srikanth, Mohan, ...) are the users;
accounts cover all four regions (US, AUS, IN, ME); opportunities sit at
varied stages with realistic heat / probability / days-in-stage; and
activities read like log entries from real meetings.

Note (F-04): this script deliberately does NOT seed AgentDecision rows.
Agent decisions must come from real agent runs — fabricating them (fake
confidence, fake llm_provider) violates the "No fake AI. Ever." rule.

Pattern: layered on top of `seed_dev_data.py` (foundation: org + regions +
service offerings). Every insert is `get_or_create` keyed on a natural
key so the script is fully idempotent — re-run it as many times as you
like and the totals stay flat.

Run:
    # foundation must exist first:
    python scripts/seed_dev_data.py
    python scripts/seed_realistic.py

Or via the Makefile target:
    make seed-realistic           # host
    make seed-realistic-docker    # inside the api container

The known-quirk note from `seed_demo_data.py` (always pass `.value` for
enums) still applies and is observed below.

Why this script exists in addition to seed_demo_data.py:
    - seed_demo_data.py uses generic placeholder names (Alex Admin, Sara
      Stevens, Casey Customer, Acme Corporation). Great for smoke tests.
    - seed_realistic.py uses the actual Pinacca persona names from the
      V&R doc and accounts that map to real-feeling logos. This is what
      the Chrome E2E agent should walk through to verify "does this look
      like a salesperson's real day?".
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_session_factory

# Foundation
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering

# People
from src.models.user import User, UserRole

# Pipeline
from src.models.account import Account, AccountStatus, RevenueBand
from src.models.industry_type import IndustryType
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus, MqlStatus, SourceChannel, SqlStatus
from src.models.opportunity import (
    CloseOutcome,
    ClosedLostReason,
    EngagementType,
    Opportunity,
    OppHeat,
    OppStage,
    OppSubStatus,
)

# Goals / Targets / BoB
from src.models.goal import GoalAspiration, GoalStatus, OpportunityGoalTag
from src.models.sales_pairing import SalesPairing
from src.models.target_bob_forecast import BobSnapshot, GtmTarget

# Activities / Action items
from src.models.activity_transcript import (
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
)

# Agents
from src.models.agent_setting import AgentSetting, AgentGateState


# ──────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────

def _v(e):
    """Enum → its .value (or None)."""
    return e.value if e is not None else None


def _short_id(prefix: str, idx: int) -> str:
    return f"{prefix}-{idx:05d}"


COUNTS: dict[str, int] = {}


def _bump(table: str, delta: int = 1) -> None:
    COUNTS[table] = COUNTS.get(table, 0) + delta


# ──────────────────────────────────────────────────────────────────────────
# Specs — these are the natural-key tables. Editing this block is the
# canonical way to extend the seed.
# ──────────────────────────────────────────────────────────────────────────

# Regions we expect (created by seed_dev_data.py — we only verify presence)
REQUIRED_REGION_CODES = ("US", "AU", "IN-AS", "ME")

# Service offerings — INT/ART/CLD come from seed_dev_data; we add DATA + AI
# to cover the full V&R Table 8 taxonomy (5 offerings).
EXTRA_OFFERINGS = [
    ("Data Engineering", "DATA"),
    ("AI/ML Solutions", "AI"),
]

# Users — Pinacca persona names per V&R § 5.1 and Table 1.
# (email, role_enum, region_code, first, last, why)
USERS_SPEC: list[tuple[str, UserRole, str, str, str, str]] = [
    ("admin@pinacca.com",         UserRole.ORG_ADMIN,      "US",    "Local",     "Admin",
     "dev-login fallback admin"),
    ("nnarasimhaiah@pinacca.com", UserRole.ORG_ADMIN,      "US",    "Narahari",  "Narasimhaiah",
     "Dr NN — V&R author, runs the platform"),
    ("kannan@pinacca.com",        UserRole.SALES_MANAGER,  "US",    "Kannan",    "Virdhagiri",
     "Sales Vision Owner per V&R Table 1 + § 5.1"),
    ("satya@pinacca.com",         UserRole.EXEC,           "US",    "Satya P",   "Govindu",
     "Executive Sponsor per V&R Table 1"),
    ("hema@pinacca.com",          UserRole.SALES_REP,      "US",    "Hema",      "Attibele",
     "Primary US sales rep — most demo flows route here"),
    ("srikanth@pinacca.com",      UserRole.SALES_REP,      "IN-AS", "Srikanth",  "Chitipotu",
     "India region sales rep — Tata Capital, Mitsubishi"),
    ("mohan@pinacca.com",         UserRole.PRE_SALES,      "IN-AS", "Mohanraj",  "Polur Balu",
     "Pre-sales lead paired with Srikanth (V&R § 5.1)"),
    ("nithin@pinacca.com",        UserRole.PRE_SALES,      "US",    "Nithin",    "Gangula",
     "Pre-sales paired with Hema for US deals"),
    ("raghu@pinacca.com",         UserRole.PRE_SALES,      "IN-AS", "Raghunadh", "Vaddadi",
     "Pre-sales — India region overflow"),
    ("shishir@pinacca.com",       UserRole.MARKETING_LEAD, "US",    "Shishir",   "Vahia",
     "Marketing lead — owns MQL-approval queue"),
    ("aditya@pinacca.com",        UserRole.DELIVERY_PMO_SYSTEM, "US", "Aditya",  "Kumar",
     "Delivery PMO BoB publisher (Iron Rule 3)"),
    ("sagar@pinacca.com",         UserRole.SALES_REP,      "ME",    "Sagar",     "Reddy",
     "ME region rep — sister-company / Mortgage Connect liaison"),
    ("bala@pinacca.com",          UserRole.SALES_OPS,      "IN-AS", "Bala",      "Krishnan",
     "Sales ops / data steward"),
    # Three placeholders to bring the headcount to 16 — rename in this file to
    # the real teammates' names when known. Roles span the remaining gaps in
    # the taxonomy: a 2nd marketing/MQL reviewer, an AU regional rep, and a
    # dev-mode org_admin distinct from the local-login fallback above.
    ("org.admin.dev@pinacca.com", UserRole.ORG_ADMIN,      "US",    "Dev",       "Admin",
     "Dedicated org_admin for dev workflows — distinct from local-login fallback"),
    ("priya@pinacca.com",         UserRole.SALES_REP,      "AU",    "Priya",     "Nair",
     "Australia region sales rep — placeholder, rename when assigned"),
    ("vikram@pinacca.com",        UserRole.MARKETING_LEAD, "US",    "Vikram",    "Rao",
     "Second marketing reviewer / demand-gen — placeholder, rename when assigned"),
]


# Accounts. (name, region_code, country, industry, revenue_band, is_sister, account_status,
#            normalized_name, domain, owner_email)
ACCOUNTS_SPEC = [
    ("Acme Healthcare US",       "US",    "US", "Healthcare",          RevenueBand.FROM_50M_TO_250M, False, AccountStatus.PROSPECT,
     "acme healthcare", "acmehealth.com",  "hema@pinacca.com"),
    ("TechCorp",                 "US",    "US", "Technology",          RevenueBand.FROM_250M_TO_1B, False, AccountStatus.PROSPECT,
     "techcorp",        "techcorp.com",    "hema@pinacca.com"),
    ("BankFirst Sydney",         "AU",    "AU", "Financial Services",  RevenueBand.OVER_1B,         False, AccountStatus.PROSPECT,
     "bankfirst",       "bankfirst.com.au", "hema@pinacca.com"),
    ("Mitsubishi Materials India", "IN-AS", "IN", "Manufacturing",     RevenueBand.OVER_1B,         False, AccountStatus.PROSPECT,
     "mitsubishi materials", "mmcindia.com", "srikanth@pinacca.com"),
    ("Etisalat UAE",             "ME",    "AE", "Telecom",             RevenueBand.OVER_1B,         False, AccountStatus.PROSPECT,
     "etisalat",        "etisalat.ae",     "sagar@pinacca.com"),
    ("WGU Salt Lake City",       "US",    "US", "EduTech",             RevenueBand.FROM_250M_TO_1B, False, AccountStatus.ACTIVE_CUSTOMER,
     "wgu",             "wgu.edu",         "hema@pinacca.com"),
    ("Mortgage Connect",         "US",    "US", "Financial Services",  RevenueBand.FROM_50M_TO_250M, True,  AccountStatus.ACTIVE_CUSTOMER,
     "mortgage connect", "mortgageconnect.com", "sagar@pinacca.com"),
    ("Tata Capital",             "IN-AS", "IN", "Financial Services",  RevenueBand.OVER_1B,         False, AccountStatus.PROSPECT,
     "tata capital",    "tatacapital.com", "srikanth@pinacca.com"),
]


# Contacts — 2-3 per account. (account_name, first, last, title, is_primary, is_dm)
CONTACTS_SPEC = [
    ("Acme Healthcare US",     "Caroline", "Yates",     "VP Engineering",                True,  True),
    ("Acme Healthcare US",     "Daniel",   "Kim",       "Director, Digital Transformation", False, False),
    ("TechCorp",               "Marcus",   "Bell",      "CTO",                           True,  True),
    ("TechCorp",               "Priya",    "Raman",     "Head of Platform",              False, False),
    ("BankFirst Sydney",       "Oliver",   "Whitfield", "Chief Digital Officer",         True,  True),
    ("BankFirst Sydney",       "Sophie",   "Carter",    "Head of IT Procurement",        False, False),
    ("Mitsubishi Materials India", "Ravi", "Iyengar",   "Head of IT",                    True,  True),
    ("Mitsubishi Materials India", "Anita", "Sharma",   "Digital Programs Lead",         False, False),
    ("Etisalat UAE",           "Khalid",   "Al Maktoum","VP Engineering",                True,  True),
    ("Etisalat UAE",           "Layla",    "Hassan",    "Director, Data Platforms",      False, False),
    ("WGU Salt Lake City",     "Jordan",   "McAllister","SVP Technology",                True,  True),
    ("WGU Salt Lake City",     "Brenda",   "Pike",      "Director, Learning Engineering", False, False),
    ("Mortgage Connect",       "Frank",    "Romero",    "CIO",                           True,  True),
    ("Tata Capital",           "Vikram",   "Bhat",      "Head of Digital Banking",       True,  True),
    ("Tata Capital",           "Neha",     "Pillai",    "Lead Architect",                False, False),
]


# Leads — mix of states. (subject, owner_email, account_name, region_code,
#                          channel, sub_channel, status, mql_status, sql_status, has_promise,
#                          close_reason_or_none)
LEADS_SPEC = [
    # 5 NEW
    ("Acme — RFI for integration platform refresh",      "hema@pinacca.com",     "Acme Healthcare US", "US",
     SourceChannel.RFP_RFI_INBOUND,        "rfp-portal",       LeadStatus.NEW, MqlStatus.PENDING, SqlStatus.PENDING, False, None),
    ("TechCorp — booth lead from AWS re:Invent",         "hema@pinacca.com",     "TechCorp",           "US",
     SourceChannel.OUTBOUND_MARKETING,     "tradeshow",        LeadStatus.NEW, MqlStatus.PENDING, SqlStatus.PENDING, False, None),
    ("Tata Capital — banking modernization inquiry",     "srikanth@pinacca.com", "Tata Capital",       "IN-AS",
     SourceChannel.INBOUND_MARKETING,      "website-form",     LeadStatus.NEW, MqlStatus.PENDING, SqlStatus.PENDING, False, None),
    ("Etisalat — exec intro via Khalid's LinkedIn DM",   "sagar@pinacca.com",    "Etisalat UAE",       "ME",
     SourceChannel.SALESPERSON_CONTACTS,   "linkedin",         LeadStatus.NEW, MqlStatus.PENDING, SqlStatus.PENDING, False, None),
    ("Mitsubishi — RFP for MES platform consolidation",  "srikanth@pinacca.com", "Mitsubishi Materials India", "IN-AS",
     SourceChannel.RFP_RFI_INBOUND,        "rfp-portal",       LeadStatus.NEW, MqlStatus.PENDING, SqlStatus.PENDING, False, None),

    # 4 MQL-approved
    ("BankFirst — webinar follow-up (KYC automation)",   "hema@pinacca.com",     "BankFirst Sydney",   "AU",
     SourceChannel.INBOUND_MARKETING,      "webinar",          LeadStatus.ATTEMPTING_CONTACT, MqlStatus.APPROVED, SqlStatus.PENDING, True, None),
    ("WGU — NGLX learning-engineering follow-up",        "hema@pinacca.com",     "WGU Salt Lake City", "US",
     SourceChannel.ACCOUNT_FARMING,        "existing-customer", LeadStatus.ENGAGED,            MqlStatus.APPROVED, SqlStatus.PENDING, True, None),
    ("Acme — analytics platform — second touch",         "hema@pinacca.com",     "Acme Healthcare US", "US",
     SourceChannel.OUTBOUND_MARKETING,     "email-campaign",   LeadStatus.ATTEMPTING_CONTACT, MqlStatus.APPROVED, SqlStatus.PENDING, False, None),
    ("Tata Capital — Mudila demo request",               "srikanth@pinacca.com", "Tata Capital",       "IN-AS",
     SourceChannel.PARTNER_REFERRAL,       "microsoft-bizapps", LeadStatus.ENGAGED,            MqlStatus.APPROVED, SqlStatus.PENDING, True, None),

    # 3 SQL-approved (ready to convert)
    ("TechCorp — AI ops POC scope agreed",               "hema@pinacca.com",     "TechCorp",           "US",
     SourceChannel.OUTBOUND_MARKETING,     "outbound-rep",     LeadStatus.QUALIFIED, MqlStatus.APPROVED, SqlStatus.APPROVED, True, None),
    ("Etisalat — Artchestra demo agreed for next week",  "sagar@pinacca.com",    "Etisalat UAE",       "ME",
     SourceChannel.PARTNER_REFERRAL,       "microsoft",        LeadStatus.QUALIFIED, MqlStatus.APPROVED, SqlStatus.APPROVED, True, None),
    ("Mitsubishi — data platform scoping done",          "srikanth@pinacca.com", "Mitsubishi Materials India", "IN-AS",
     SourceChannel.RFP_RFI_INBOUND,        "rfp-portal",       LeadStatus.QUALIFIED, MqlStatus.APPROVED, SqlStatus.APPROVED, True, None),

    # 2 closed-without-conversion (modelled as DISQUALIFIED — see notes)
    ("RandomCorp — junk inbound (no budget)",            "hema@pinacca.com",     "Acme Healthcare US", "US",
     SourceChannel.INBOUND_MARKETING,      "website-form",     LeadStatus.DISQUALIFIED, MqlStatus.REJECTED, SqlStatus.REJECTED, False,
     "Disqualified by Shishir — no budget per follow-up email"),
    ("Spammy Outbound Reply — duplicate of existing acct", "hema@pinacca.com",   "TechCorp",           "US",
     SourceChannel.OUTBOUND_MARKETING,     "email-campaign",   LeadStatus.DISQUALIFIED, MqlStatus.REJECTED, SqlStatus.PENDING, False,
     "Duplicate of existing TechCorp account — merged by Bala"),

    # 1 already converted — we'll set converted_opportunity_id post-hoc
    ("BankFirst — KYC refresh project (CONVERTED)",      "hema@pinacca.com",     "BankFirst Sydney",   "AU",
     SourceChannel.INBOUND_MARKETING,      "webinar",          LeadStatus.CONVERTED, MqlStatus.APPROVED, SqlStatus.APPROVED, True, None),
]


# Opportunities — covers all 4 stages + closed-won + closed-lost.
# (name, account_name, owner_email, presales_email_or_none, stage, sub_status, heat,
#  prob_pct, tcv_amount, tcv_currency, offering_code, days_in_stage, has_promise,
#  outcome, lost_reason, lost_competitor, lost_notes, expected_close_offset_days,
#  proposal_url, engagement_type)
OPPS_SPEC = [
    # 2 Qualifying
    ("Acme Integration Platform Phase 1",  "Acme Healthcare US",   "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.QUALIFYING, None, OppHeat.WARM, 15, Decimal("180000.00"), "USD", "INT", 3, False,
     None, None, None, None, 120, None, EngagementType.FIXED_BID),
    ("Tata Capital AI Ops Pilot",          "Tata Capital",         "srikanth@pinacca.com", "mohan@pinacca.com",
     OppStage.QUALIFYING, None, OppHeat.HOT,  25, Decimal("9000000.00"), "INR", "AI",  5, True,
     None, None, None, None, 150, None, EngagementType.T_AND_M),

    # 3 Developing
    ("TechCorp Cloud Foundations",         "TechCorp",             "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.DEVELOPING, None, OppHeat.HOT,      40, Decimal("520000.00"), "USD", "CLD",  14, True,
     None, None, None, None, 90, None, EngagementType.T_AND_M),
    ("BankFirst Data Lakehouse",           "BankFirst Sydney",     "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.DEVELOPING, None, OppHeat.SIZZLING, 55, Decimal("1450000.00"), "AUD", "DATA", 12, True,
     None, None, None, None, 75, None, EngagementType.FIXED_BID),
    ("Etisalat Integration Backbone",      "Etisalat UAE",         "sagar@pinacca.com",    None,
     OppStage.DEVELOPING, None, OppHeat.WARM,     40, Decimal("2400000.00"), "AED", "INT", 28, True,
     None, None, None, None, 100, None, EngagementType.MIXED),

    # 2 Proposing
    ("WGU NGLX Learning Engine",           "WGU Salt Lake City",   "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.PROPOSING, None, OppHeat.HOT,      70, Decimal("980000.00"), "USD", "AI", 18, True,
     None, None, None, None, 60,
     "https://claim.pinacca.com/proposals/WGU-NGLX-v3.pdf", EngagementType.FIXED_BID),
    ("Mitsubishi MES Modernisation",       "Mitsubishi Materials India", "srikanth@pinacca.com", "raghu@pinacca.com",
     OppStage.PROPOSING, None, OppHeat.HOT,      55, Decimal("65000000.00"), "INR", "INT", 22, True,
     None, None, None, None, 55, None, EngagementType.FIXED_BID),

    # 1 Closing (BAFO)
    ("Acme Analytics Platform",            "Acme Healthcare US",   "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.CLOSING, OppSubStatus.BAFO, OppHeat.SIZZLING, 85, Decimal("740000.00"), "USD", "DATA", 9, True,
     None, None, None, None, 21,
     "https://claim.pinacca.com/proposals/Acme-Analytics-BAFO.pdf", EngagementType.FIXED_BID),

    # 1 Closed-Won (last month)
    ("Mortgage Connect Integration Rollout", "Mortgage Connect",   "sagar@pinacca.com",    "nithin@pinacca.com",
     OppStage.CLOSING, None, OppHeat.HOT,         100, Decimal("1200000.00"), "USD", "INT", 0, False,
     CloseOutcome.WON, None, None, None, -7,
     "https://claim.pinacca.com/sows/MC-INT-2026.pdf", EngagementType.FIXED_BID),

    # 1 Closed-Lost — V&R Closure §3.2 SC #8: enum now carries
    # LOST_TO_INCUMBENT natively (alembic 0006), so we no longer downgrade
    # this loss into the generic COMPETITION bucket.
    ("TechCorp Legacy Replatform",         "TechCorp",             "hema@pinacca.com",     "nithin@pinacca.com",
     OppStage.CLOSING, None, OppHeat.COLD,        0,   Decimal("850000.00"), "USD", "CLD", 0, False,
     CloseOutcome.LOST, ClosedLostReason.LOST_TO_INCUMBENT, "Accenture",
     "Lost to incumbent (Accenture had existing MSA + RAMP credits we couldn't match)", -14,
     None, EngagementType.T_AND_M),
]


# Activities — realistic log entries. (opp_name, activity_type, subject, body, days_ago, status_completed)
ACTIVITIES_SPEC = [
    # Acme Integration Platform Phase 1 (Qualifying)
    ("Acme Integration Platform Phase 1", ActivityType.CALL, "Discovery call with Acme CTO",
     "30-min call with Caroline Yates. Confirmed budget Q3, three integration touch-points (Epic, Salesforce, custom claims). Next: send capability deck v2.", 2, True),
    ("Acme Integration Platform Phase 1", ActivityType.EMAIL, "Sent capability deck v2 to Caroline",
     "Emailed Acme-Capabilities-v2.pdf. Included 2 reference logos in healthcare integration.", 1, True),
    ("Acme Integration Platform Phase 1", ActivityType.NOTE, "Caroline flagged compliance review will add 4 weeks",
     "HIPAA + state attestation. Looping Nithin in for pre-sales response on Friday.", 0, True),

    # Tata Capital AI Ops Pilot (Qualifying)
    ("Tata Capital AI Ops Pilot", ActivityType.MEETING, "Initial discovery with Vikram Bhat",
     "60-min Teams call. Pain: 4hr SLA on alert triage. Want to start with a 6-week POC on their payment-ops alerts.", 4, True),
    ("Tata Capital AI Ops Pilot", ActivityType.TASK, "Schedule Mohan + Raghu for deep-dive",
     "Pre-sales architecture session needed before we shape the POC.", 1, False),

    # TechCorp Cloud Foundations (Developing)
    ("TechCorp Cloud Foundations", ActivityType.MEETING, "Architecture deep-dive with TechCorp platform team",
     "Walked through AWS landing-zone reference. Marcus signed off on Account Factory pattern. Next: pricing model discussion.", 11, True),
    ("TechCorp Cloud Foundations", ActivityType.CALL, "Pricing discussion — TechCorp procurement",
     "Hit ceiling at $600k. Need to come back with rate-card adjustments + ramp.", 7, True),
    ("TechCorp Cloud Foundations", ActivityType.NOTE, "Marcus indicated he wants Pinacca to also bid on the AI workload",
     "Possible expansion play. Loop Hema's team to scope.", 3, True),
    ("TechCorp Cloud Foundations", ActivityType.TASK, "Update SOW draft with negotiated rates",
     "Due Friday — Nithin owns.", 0, False),

    # BankFirst Data Lakehouse (Developing)
    ("BankFirst Data Lakehouse", ActivityType.MEETING, "BankFirst exec readout — Oliver + CFO",
     "90-min readout. CFO asked for AUD-only quote and 3-year TCO. Sentiment high.", 10, True),
    ("BankFirst Data Lakehouse", ActivityType.EMAIL, "Sent SOW v3 to BankFirst legal",
     "Final scope locked, awaiting redlines from their counsel.", 5, True),
    ("BankFirst Data Lakehouse", ActivityType.NOTE, "Sophie flagged procurement freeze risk for June",
     "Need to push for signature before June 15.", 2, True),

    # Etisalat Integration Backbone (Developing)
    ("Etisalat Integration Backbone", ActivityType.MEETING, "Etisalat technical workshop",
     "Full-day with Khalid's team. Mapped 14 legacy integration touch-points. Concerns around localization (Arabic).", 25, True),
    ("Etisalat Integration Backbone", ActivityType.CALL, "Follow-up — Khalid asked about delivery model",
     "Wants onshore presence in Dubai. Sagar exploring with delivery PMO.", 18, True),
    ("Etisalat Integration Backbone", ActivityType.NOTE, "Stage aging: 28 days in Developing — flagged by agent",
     "Heat dropped from HOT to WARM. Sagar to push for proposing-stage transition by EoW.", 0, False),

    # WGU NGLX (Proposing)
    ("WGU NGLX Learning Engine", ActivityType.MEETING, "WGU NGLX proposal review with Jordan + Brenda",
     "Walked through proposal v3. Jordan loves the AI tutoring component. Brenda needs more on FERPA compliance.", 7, True),
    ("WGU NGLX Learning Engine", ActivityType.EMAIL, "Sent proposal v3 link to Jordan",
     "claim.pinacca.com/proposals/WGU-NGLX-v3.pdf — exec summary + 18-mo roadmap.", 6, True),
    ("WGU NGLX Learning Engine", ActivityType.NOTE, "Tagged to WGU – NGLX goal",
     "Per Hema — this is one of two opps under the NGLX aspiration.", 5, True),

    # Mitsubishi MES (Proposing)
    ("Mitsubishi MES Modernisation", ActivityType.MEETING, "Mitsubishi technical evaluation — day 2",
     "Plant-floor scenario walkthrough at Bangalore. Ravi happy with response times.", 14, True),
    ("Mitsubishi MES Modernisation", ActivityType.CALL, "Demo prep call with Mohan + Raghu",
     "Aligned on demo script for next Tuesday's exec readout.", 4, True),

    # Acme Analytics Platform (Closing — BAFO)
    ("Acme Analytics Platform", ActivityType.MEETING, "Acme BAFO negotiation — round 2",
     "Procurement wants 8% discount. Counter-offered with 5% discount + added training credits. Caroline supportive.", 3, True),
    ("Acme Analytics Platform", ActivityType.EMAIL, "BAFO response sent to Acme procurement",
     "Final pricing structure attached. Awaiting Caroline's internal sign-off.", 1, True),
    ("Acme Analytics Platform", ActivityType.NOTE, "Caroline indicated signature target is end of week",
     "Sagar to monitor — handoff to delivery PMO standing by.", 0, True),

    # Mortgage Connect (Closed-Won)
    ("Mortgage Connect Integration Rollout", ActivityType.MEETING, "Mortgage Connect kickoff",
     "Project kicked off with Frank Romero and delivery team. Phase 1 milestones agreed.", 5, True),
    ("Mortgage Connect Integration Rollout", ActivityType.NOTE, "Closed-won — sister-company referral",
     "Per V&R § 7.2 sister-company variation. Auto-attribution to Sagar.", 7, True),

    # TechCorp Legacy Replatform (Closed-Lost)
    ("TechCorp Legacy Replatform", ActivityType.CALL, "TechCorp loss debrief with Marcus",
     "Marcus confirmed Accenture won on existing MSA + ramp credits. Asked to re-engage on the AI workload Q3.", 14, True),
    ("TechCorp Legacy Replatform", ActivityType.NOTE, "Win/loss recorded — competitor=Accenture, reason=competition",
     "Captured for the win/loss dashboard. Lesson: track incumbent MSA leverage earlier in qualifying.", 10, True),
]


# Action items — tied to opportunities. (opp_name, owner_email, description, days_until_due, status)
ACTION_ITEMS_SPEC = [
    ("Acme Integration Platform Phase 1", "nithin@pinacca.com", "Respond to Caroline's HIPAA questionnaire", 3, ActionItemStatus.OPEN),
    ("Tata Capital AI Ops Pilot",         "mohan@pinacca.com",  "Draft POC scope doc for Vikram", 5, ActionItemStatus.OPEN),
    ("TechCorp Cloud Foundations",        "nithin@pinacca.com", "Finalize SOW with negotiated rates", 2, ActionItemStatus.OPEN),
    ("TechCorp Cloud Foundations",        "hema@pinacca.com",   "Send updated capability deck", -2, ActionItemStatus.COMPLETED),
    ("BankFirst Data Lakehouse",          "hema@pinacca.com",   "Push BankFirst legal on redlines (June 15 risk)", 1, ActionItemStatus.OPEN),
    ("Etisalat Integration Backbone",     "sagar@pinacca.com",  "Confirm onshore delivery option with PMO", 4, ActionItemStatus.OPEN),
    ("WGU NGLX Learning Engine",          "nithin@pinacca.com", "Add FERPA appendix to proposal v3", 2, ActionItemStatus.OPEN),
    ("Acme Analytics Platform",           "hema@pinacca.com",   "Get Caroline's signature on BAFO", 3, ActionItemStatus.OPEN),
]


# Agents to enable. (agent_id, gate_state)
AGENTS_TO_ENABLE = [
    ("AGT-01", AgentGateState.GA),    # Enrichment
    ("AGT-04", AgentGateState.GA),    # Call-prep
    ("AGT-10", AgentGateState.GA),    # Mudila NL agent
    ("AGT-13", AgentGateState.BETA),  # Sentiment scoring
    ("AGT-14", AgentGateState.BETA),  # Shortfall briefing
]


# ──────────────────────────────────────────────────────────────────────────
# Per-table seed helpers
# ──────────────────────────────────────────────────────────────────────────

async def seed_organization(session: AsyncSession) -> Organization:
    """Org must exist; we also patch its settings to the V&R-defined values."""
    org = (await session.execute(
        select(Organization).where(Organization.slug == "pinacca")
    )).scalar_one_or_none()
    if org is None:
        raise SystemExit(
            "Run `python scripts/seed_dev_data.py` first — "
            "the Pinacca organization must exist before this script runs."
        )
    # Patch settings + ai_budget (idempotent).
    org.ai_budget_usd = Decimal("5000.00")
    settings = dict(org.settings or {})
    settings.update({
        "fiscal_year_start_month": 1,
        "dedup_suggest_threshold": 0.85,
        "dedup_auto_merge_threshold": 0.95,
    })
    org.settings = settings
    _bump("organizations", 1)
    return org


async def seed_extra_offerings(session: AsyncSession, org_id) -> None:
    """Add DATA + AI to round out the V&R Table 8 taxonomy."""
    for name, code in EXTRA_OFFERINGS:
        existing = (await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == org_id)
            .where(ServiceOffering.code == code)
        )).scalar_one_or_none()
        if existing is None:
            session.add(ServiceOffering(
                id=uuid.uuid4(), org_id=org_id, name=name, code=code, is_active=True,
            ))


async def seed_users(
    session: AsyncSession, *, org_id, regions: dict[str, Region]
) -> dict[str, User]:
    users: dict[str, User] = {}
    for email, role, region_code, first, last, _why in USERS_SPEC:
        existing = (await session.execute(
            select(User).where(User.org_id == org_id).where(User.email == email)
        )).scalar_one_or_none()
        if existing:
            users[email] = existing
            continue
        u = User(
            id=uuid.uuid4(),
            org_id=org_id,
            email=email,
            entra_object_id=f"local-{email}",
            first_name=first,
            last_name=last,
            role=role.value,
            region_id=regions[region_code].id,
            is_active=True,
            is_locked=False,
            is_restricted_partner=False,
        )
        session.add(u)
        users[email] = u
    await session.flush()
    _bump("users", len(users))
    return users


async def seed_accounts(
    session: AsyncSession, *, org_id, regions: dict[str, Region],
    users: dict[str, User],
) -> dict[str, Account]:
    accounts: dict[str, Account] = {}
    # Industry is a catalog (industry_types) the account points at by id, not
    # a free-text column — find-or-create each name once.
    industries: dict[str, IndustryType] = {}

    async def _industry(label: str) -> IndustryType:
        if label not in industries:
            row = (await session.execute(
                select(IndustryType).where(IndustryType.name == label)
            )).scalar_one_or_none()
            if row is None:
                row = IndustryType(name=label)
                session.add(row)
                await session.flush()
            industries[label] = row
        return industries[label]

    for (name, region_code, country, industry, band, is_sister, status,
         normalized, domain, owner_email) in ACCOUNTS_SPEC:
        existing = (await session.execute(
            select(Account).where(Account.org_id == org_id).where(Account.name == name)
        )).scalar_one_or_none()
        if existing:
            accounts[name] = existing
            continue
        a = Account(
            id=uuid.uuid4(),
            org_id=org_id,
            name=name,
            normalized_name=normalized,
            domain=domain,
            revenue_band=band.value,
            country=country,
            region_id=regions[region_code].id,
            industry_type_id=(await _industry(industry)).id if industry else None,
            is_sister_company=is_sister,
            account_status=status.value,
            owner_user_id=users[owner_email].id,
        )
        session.add(a)
        accounts[name] = a
    await session.flush()
    _bump("accounts", len(accounts))
    return accounts


async def seed_contacts(
    session: AsyncSession, *, org_id, accounts: dict[str, Account],
) -> dict[tuple[str, str], Contact]:
    """Keyed on (account_name, email). Email is deterministic from name + domain."""
    contacts: dict[tuple[str, str], Contact] = {}
    for acct_name, first, last, title, is_primary, is_dm in CONTACTS_SPEC:
        acct = accounts[acct_name]
        # Build a stable email
        email_local = f"{first.lower()}.{last.lower().replace(' ', '')}"
        domain = (acct.domain or f"{acct.normalized_name.replace(' ', '')}.com")
        email = f"{email_local}@{domain}"
        existing = (await session.execute(
            select(Contact).where(Contact.org_id == org_id).where(Contact.email == email)
        )).scalar_one_or_none()
        if existing:
            contacts[(acct_name, email)] = existing
            continue
        c = Contact(
            id=uuid.uuid4(),
            org_id=org_id,
            account_id=acct.id,
            first_name=first,
            last_name=last,
            email=email,
            title=title,
            is_primary=is_primary,
            is_decision_maker=is_dm,
        )
        session.add(c)
        contacts[(acct_name, email)] = c
    await session.flush()
    _bump("contacts", len(contacts))
    return contacts


async def seed_leads(
    session: AsyncSession, *, org_id, regions: dict[str, Region],
    users: dict[str, User], accounts: dict[str, Account],
) -> dict[str, Lead]:
    """Key: subject (per spec we use subject + owner email; subject is already unique here)."""
    now = datetime.now(timezone.utc)
    leads: dict[str, Lead] = {}
    for (subject, owner_email, account_name, region_code, channel, sub_channel,
         status, mql_status, sql_status, has_promise, close_reason) in LEADS_SPEC:
        existing = (await session.execute(
            select(Lead).where(Lead.org_id == org_id).where(Lead.subject == subject)
        )).scalar_one_or_none()
        if existing:
            leads[subject] = existing
            continue
        first_contact_at = None if status == LeadStatus.NEW else now - timedelta(days=3)
        mql_scored_at = None if mql_status == MqlStatus.PENDING else now - timedelta(days=2)
        L = Lead(
            id=uuid.uuid4(),
            org_id=org_id,
            subject=subject,
            account_id=accounts[account_name].id,
            source_channel=channel.value,
            source_sub_channel=sub_channel,
            status=status.value,
            mql_status=mql_status.value,
            # mql_score is on a 0..100 scale (see src/schemas/lead.py:
            # MqlApproveRequest enforces ge=0, le=100). The prior seed wrote
            # Decimal("0.72") — interpreted by the column as 0.72 out of 100,
            # not 72%. Fixed alongside migration 0012_fix_mql_score_unit.
            mql_score=Decimal("72") if mql_status != MqlStatus.PENDING else None,
            mql_scored_at=mql_scored_at,
            sql_status=sql_status.value,
            has_promise=has_promise,
            first_contact_at=first_contact_at,
            owner_user_id=users[owner_email].id,
            region_id=regions[region_code].id,
            close_without_conversion_reason=close_reason,
        )
        session.add(L)
        leads[subject] = L
    await session.flush()
    _bump("leads", len(leads))
    return leads


async def seed_opportunities(
    session: AsyncSession, *, org_id, regions: dict[str, Region],
    users: dict[str, User], accounts: dict[str, Account],
    offerings: dict[str, ServiceOffering],
    contacts: dict[tuple[str, str], Contact] | None = None,
) -> dict[str, Opportunity]:
    """Key: name. We assign deterministic short_ids OPP-50001..OPP-50010 to avoid
    colliding with seed_demo_data.py (which uses OPP-00001..)."""
    now = datetime.now(timezone.utc)
    # Each account's primary contact becomes the deal's primary contact —
    # the buying committee starts populated, and the Scribe's follow-up
    # draft always has a recipient (deal_ctx.primary_contact_id).
    primary_by_account: dict[str, uuid.UUID] = {}
    for (acct_name, _email), c in (contacts or {}).items():
        if c.is_primary and acct_name not in primary_by_account:
            primary_by_account[acct_name] = c.id
    opps: dict[str, Opportunity] = {}
    for idx, row in enumerate(OPPS_SPEC, start=1):
        (name, acct_name, owner_email, presales_email, stage, sub_status, heat,
         prob, tcv, ccy, off_code, days_in_stage, has_promise,
         outcome, lost_reason, lost_competitor, lost_notes,
         expected_close_offset, proposal_url, engagement_type) = row

        existing = (await session.execute(
            select(Opportunity).where(Opportunity.org_id == org_id).where(Opportunity.name == name)
        )).scalar_one_or_none()
        if existing:
            opps[name] = existing
            continue

        acct = accounts[acct_name]
        is_closed = outcome is not None
        opp = Opportunity(
            id=uuid.uuid4(),
            org_id=org_id,
            short_id=_short_id("OPP", 50000 + idx),
            name=name,
            account_id=acct.id,
            primary_contact_id=primary_by_account.get(acct_name),
            owner_user_id=users[owner_email].id,
            pre_sales_lead_user_id=(users[presales_email].id if presales_email else None),
            service_offering_id=offerings[off_code].id,
            stage=stage.value,
            stage_changed_at=now - timedelta(days=days_in_stage),
            sub_status=(sub_status.value if sub_status is not None else None),
            heat=heat.value,
            probability_pct=prob,
            has_promise=has_promise,
            tcv_amount=tcv,
            tcv_currency=ccy,
            expected_close_date=(now + timedelta(days=expected_close_offset)).date(),
            engagement_type=(engagement_type.value if engagement_type else None),
            region_id=acct.region_id,
            close_outcome=_v(outcome),
            close_outcome_at=now + timedelta(days=expected_close_offset) if is_closed else None,
            closed_lost_reason=_v(lost_reason),
            closed_lost_competitor=lost_competitor,
            closed_lost_notes=lost_notes,
            proposal_url=proposal_url,
            is_pass_through=(acct_name == "Mortgage Connect"),
        )
        session.add(opp)
        opps[name] = opp
    await session.flush()
    _bump("opportunities", len(opps))
    return opps


async def link_converted_lead(
    session: AsyncSession, leads: dict[str, Lead], opps: dict[str, Opportunity]
) -> None:
    """Wire the one CONVERTED lead to its target opportunity."""
    target_lead = leads.get("BankFirst — KYC refresh project (CONVERTED)")
    target_opp = opps.get("BankFirst Data Lakehouse")
    if target_lead and target_opp and target_lead.converted_opportunity_id != target_opp.id:
        target_lead.converted_opportunity_id = target_opp.id
        target_opp.originating_lead_id = target_lead.id


async def seed_goals_and_tags(
    session: AsyncSession, *, org_id, accounts: dict[str, Account],
    opps: dict[str, Opportunity],
) -> None:
    fy = datetime.utcnow().year
    goals_spec = [
        ("WGU – NGLX",
         "WGU Salt Lake City",
         ["WGU NGLX Learning Engine", "Acme Analytics Platform"],  # 2 opps tagged
         Decimal("2500000.00"),
         "USD"),
        ("Mitsubishi – Digital Transformation",
         "Mitsubishi Materials India",
         ["Mitsubishi MES Modernisation", "Tata Capital AI Ops Pilot"],
         Decimal("85000000.00"),
         "INR"),
    ]
    for goal_name, acct_name, opp_names, target_tcv, ccy in goals_spec:
        acct = accounts[acct_name]
        existing = (await session.execute(
            select(GoalAspiration)
            .where(GoalAspiration.org_id == org_id)
            .where(GoalAspiration.account_id == acct.id)
            .where(GoalAspiration.name == goal_name)
        )).scalar_one_or_none()
        if existing is None:
            g = GoalAspiration(
                id=uuid.uuid4(),
                org_id=org_id,
                account_id=acct.id,
                name=goal_name,
                target_tcv=target_tcv,
                target_currency=ccy,
                fiscal_year=fy,
                status=GoalStatus.ACTIVE.value,
            )
            session.add(g)
            await session.flush()
            _bump("goals_aspirations")
        else:
            g = existing

        for opp_name in opp_names:
            opp = opps.get(opp_name)
            if opp is None:
                continue
            link = (await session.execute(
                select(OpportunityGoalTag)
                .where(OpportunityGoalTag.opportunity_id == opp.id)
                .where(OpportunityGoalTag.goal_id == g.id)
            )).scalar_one_or_none()
            if link is None:
                session.add(OpportunityGoalTag(
                    org_id=opp.org_id, opportunity_id=opp.id, goal_id=g.id
                ))
                _bump("opportunity_goal_tags")
    await session.flush()


async def seed_gtm_targets(
    session: AsyncSession, *, org_id, users: dict[str, User],
    offerings: dict[str, ServiceOffering],
) -> None:
    """Per-salesperson per-offering targets (FR-T-01 / FR-T-02).
    Sums roughly to $10M company target per V&R Table 2 example."""
    fy = datetime.utcnow().year
    # (salesperson_email, offering_code, target_amount, currency)
    rows: list[tuple[str, str, Decimal, str]] = [
        # Hema (US) — $1.5M INT + $800k CLD + $700k DATA + $500k AI = $3.5M
        ("hema@pinacca.com",     "INT",  Decimal("1500000.00"), "USD"),
        ("hema@pinacca.com",     "CLD",  Decimal("800000.00"),  "USD"),
        ("hema@pinacca.com",     "DATA", Decimal("700000.00"),  "USD"),
        ("hema@pinacca.com",     "AI",   Decimal("500000.00"),  "USD"),
        # Srikanth (IN) — $400k INT + $700k DATA + $600k AI = $1.7M
        ("srikanth@pinacca.com", "INT",  Decimal("400000.00"),  "USD"),
        ("srikanth@pinacca.com", "DATA", Decimal("700000.00"),  "USD"),
        ("srikanth@pinacca.com", "AI",   Decimal("600000.00"),  "USD"),
        # Sagar (ME) — $800k INT + $500k CLD + $300k ART = $1.6M
        ("sagar@pinacca.com",    "INT",  Decimal("800000.00"),  "USD"),
        ("sagar@pinacca.com",    "CLD",  Decimal("500000.00"),  "USD"),
        ("sagar@pinacca.com",    "ART",  Decimal("300000.00"),  "USD"),
        # Company-wide unassigned slack — modelled as Kannan (sales-leader) owning the rest
        ("kannan@pinacca.com",   "INT",  Decimal("300000.00"),  "USD"),
        ("kannan@pinacca.com",   "ART",  Decimal("1700000.00"), "USD"),
        ("kannan@pinacca.com",   "CLD",  Decimal("1200000.00"), "USD"),
        ("kannan@pinacca.com",   "DATA", Decimal("100000.00"),  "USD"),
        ("kannan@pinacca.com",   "AI",   Decimal("0.01"),       "USD"),
        # Total: 3.5 + 1.7 + 1.6 + 3.3 ≈ $10.1M
    ]
    inserted = 0
    for email, off_code, amount, ccy in rows:
        sp = users[email]
        off = offerings[off_code]
        existing = (await session.execute(
            select(GtmTarget)
            .where(GtmTarget.org_id == org_id)
            .where(GtmTarget.fiscal_year == fy)
            .where(GtmTarget.service_offering_id == off.id)
            .where(GtmTarget.salesperson_user_id == sp.id)
            .where(GtmTarget.version == 1)
        )).scalar_one_or_none()
        if existing:
            continue
        session.add(GtmTarget(
            id=uuid.uuid4(),
            org_id=org_id,
            fiscal_year=fy,
            service_offering_id=off.id,
            salesperson_user_id=sp.id,
            target_amount=amount,
            currency=ccy,
            version=1,
            version_label="initial-gtm-2026",
        ))
        inserted += 1
    _bump("gtm_targets", inserted)
    await session.flush()


async def seed_sales_pairings(
    session: AsyncSession,
    *,
    org_id,
    users: dict[str, User],
    offerings: dict[str, ServiceOffering],
) -> int:
    """V&R Closure #2 — FR-T-03. Idempotent seed of (sales, presales,
    offering) triples. Keyed on the UNIQUE (org_id, sales_user_id,
    service_offering_id) constraint per the model.

    Returns the total active pairing count in the org after insertion (for
    the end-of-seed print line).
    """
    # (sales_email, presales_email, offering_code, why)
    rows: list[tuple[str, str, str, str]] = [
        ("hema@pinacca.com",     "mohan@pinacca.com",  "INT",
         "Hema (US) sells INT — Mohan (IN) covers pre-sales overflow"),
        ("hema@pinacca.com",     "nithin@pinacca.com", "CLD",
         "Hema (US) ↔ Nithin (US) for CLD per V&R § 5.1"),
        ("srikanth@pinacca.com", "raghu@pinacca.com",  "DATA",
         "Srikanth (IN) ↔ Raghu (IN) for Data Engineering"),
        ("sagar@pinacca.com",    "mohan@pinacca.com",  "INT",
         "Sister-co pattern (V&R § 7.2) — Sagar (ME) ↔ Mohan (IN) on INT"),
    ]

    inserted = 0
    for sales_email, presales_email, off_code, _why in rows:
        sales_u = users.get(sales_email)
        pre_u = users.get(presales_email)
        off = offerings.get(off_code)
        if sales_u is None or pre_u is None or off is None:
            # Should never trigger given USERS_SPEC + EXTRA_OFFERINGS, but
            # guard anyway so a partial dev seed doesn't crash here.
            continue
        existing = (await session.execute(
            select(SalesPairing)
            .where(SalesPairing.org_id == org_id)
            .where(SalesPairing.sales_user_id == sales_u.id)
            .where(SalesPairing.service_offering_id == off.id)
        )).scalar_one_or_none()
        if existing is not None:
            # Idempotent — make sure it's pointed at the right pre-sales and
            # marked active. Don't re-insert.
            existing.pre_sales_user_id = pre_u.id
            existing.is_active = True
            continue
        session.add(SalesPairing(
            id=uuid.uuid4(),
            org_id=org_id,
            sales_user_id=sales_u.id,
            pre_sales_user_id=pre_u.id,
            service_offering_id=off.id,
            is_active=True,
        ))
        inserted += 1
    _bump("sales_pairings", inserted)
    await session.flush()

    # Fresh count for the end-of-seed print line.
    from sqlalchemy import func
    total = (await session.execute(
        select(func.count()).select_from(SalesPairing)
        .where(SalesPairing.org_id == org_id)
        .where(SalesPairing.is_active.is_(True))
    )).scalar() or 0
    return int(total)


async def seed_bob_snapshots(
    session: AsyncSession, *, org_id, users: dict[str, User],
    offerings: dict[str, ServiceOffering],
) -> None:
    """Weekly BoB drop from Delivery PMO (FR-T-04). Tagged with source_reference
    so re-runs match on it."""
    fy = datetime.utcnow().year
    now = datetime.now(timezone.utc)
    source_reference = "weekly-2026-W19"
    # (salesperson_email, offering_code, bob_amount_usd)
    rows = [
        ("hema@pinacca.com",     "INT",  Decimal("900000.00")),
        ("hema@pinacca.com",     "CLD",  Decimal("420000.00")),
        ("srikanth@pinacca.com", "DATA", Decimal("310000.00")),
        ("srikanth@pinacca.com", "AI",   Decimal("180000.00")),
        ("sagar@pinacca.com",    "INT",  Decimal("1200000.00")),  # Mortgage Connect won
        ("sagar@pinacca.com",    "CLD",  Decimal("260000.00")),
        ("kannan@pinacca.com",   "ART",  Decimal("450000.00")),
    ]
    inserted = 0
    for email, off_code, amount in rows:
        sp = users[email]
        off = offerings[off_code]
        existing = (await session.execute(
            select(BobSnapshot)
            .where(BobSnapshot.org_id == org_id)
            .where(BobSnapshot.period_start == date(fy, 1, 1))
            .where(BobSnapshot.period_end == date(fy, 12, 31))
            .where(BobSnapshot.salesperson_user_id == sp.id)
            .where(BobSnapshot.service_offering_id == off.id)
            .where(BobSnapshot.source_reference == source_reference)
        )).scalar_one_or_none()
        if existing:
            continue
        session.add(BobSnapshot(
            id=uuid.uuid4(),
            org_id=org_id,
            snapshot_at=now,
            period_start=date(fy, 1, 1),
            period_end=date(fy, 12, 31),
            salesperson_user_id=sp.id,
            service_offering_id=off.id,
            bob_amount=amount,
            currency="USD",
            source_system="delivery_pmo_weekly_export",
            source_reference=source_reference,
        ))
        inserted += 1
    _bump("bob_snapshots", inserted)
    await session.flush()


async def seed_activities_and_action_items(
    session: AsyncSession, *, org_id, opps: dict[str, Opportunity],
    users: dict[str, User], accounts: dict[str, Account],
) -> None:
    """Idempotency: (org_id, opportunity_id, subject) is treated as the natural key."""
    now = datetime.now(timezone.utc)
    inserted_act = 0
    inserted_ai = 0

    # Map opp_name → opp.account_id for FK consistency
    activity_by_opp_subject: dict[tuple[uuid.UUID, str], Activity] = {}

    for opp_name, atype, subject, body, days_ago, completed in ACTIVITIES_SPEC:
        opp = opps.get(opp_name)
        if opp is None:
            continue
        existing = (await session.execute(
            select(Activity)
            .where(Activity.org_id == org_id)
            .where(Activity.opportunity_id == opp.id)
            .where(Activity.subject == subject)
        )).scalar_one_or_none()
        if existing:
            activity_by_opp_subject[(opp.id, subject)] = existing
            continue
        # Owner of the opp is the activity participant on Pinacca side
        owner = next((u for u in users.values() if u.id == opp.owner_user_id), None)
        owner_email = owner.email if owner else None
        a = Activity(
            id=uuid.uuid4(),
            org_id=org_id,
            activity_type=atype.value,
            subject=subject,
            body=body,
            occurred_at=now - timedelta(days=days_ago),
            account_id=opp.account_id,
            opportunity_id=opp.id,
            participants=({"pinacca": [owner_email]} if owner_email else None),
            extracted_by_agent=False,
            hitl_approved_at=(now - timedelta(days=days_ago) if completed else None),
            hitl_approved_by_user_id=(owner.id if (completed and owner) else None),
        )
        session.add(a)
        activity_by_opp_subject[(opp.id, subject)] = a
        inserted_act += 1
    await session.flush()
    _bump("activities", inserted_act)

    # Action items
    for opp_name, owner_email, description, days_until_due, status in ACTION_ITEMS_SPEC:
        opp = opps.get(opp_name)
        if opp is None:
            continue
        existing = (await session.execute(
            select(ActionItem)
            .where(ActionItem.org_id == org_id)
            .where(ActionItem.opportunity_id == opp.id)
            .where(ActionItem.description == description)
        )).scalar_one_or_none()
        if existing:
            continue
        completed_at = now - timedelta(days=1) if status == ActionItemStatus.COMPLETED else None
        session.add(ActionItem(
            id=uuid.uuid4(),
            org_id=org_id,
            opportunity_id=opp.id,
            owner_user_id=users[owner_email].id,
            description=description,
            due_date=(now + timedelta(days=days_until_due)).date(),
            status=status.value,
            completed_at=completed_at,
        ))
        inserted_ai += 1
    _bump("action_items", inserted_ai)
    await session.flush()


async def seed_agent_settings(session: AsyncSession, *, org_id) -> None:
    inserted = 0
    for agent_id, gate_state in AGENTS_TO_ENABLE:
        existing = (await session.execute(
            select(AgentSetting)
            .where(AgentSetting.org_id == org_id)
            .where(AgentSetting.agent_id == agent_id)
        )).scalar_one_or_none()
        if existing:
            continue
        session.add(AgentSetting(
            id=uuid.uuid4(),
            org_id=org_id,
            agent_id=agent_id,
            enabled=True,
            gate_state=gate_state.value,
        ))
        inserted += 1
    _bump("agent_settings", inserted)
    await session.flush()


# ──────────────────────────────────────────────────────────────────────────
# Orchestration
# ──────────────────────────────────────────────────────────────────────────

async def seed_all(session: AsyncSession) -> None:
    org = await seed_organization(session)
    print(f"  Using organization pinacca  {org.id}")

    # Regions — verify presence (created by seed_dev_data.py)
    region_rows = (await session.execute(select(Region))).scalars().all()
    regions = {r.code: r for r in region_rows}
    missing = set(REQUIRED_REGION_CODES) - regions.keys()
    if missing:
        raise SystemExit(
            f"Missing required regions {missing} — run `python scripts/seed_dev_data.py` first."
        )
    _bump("regions", len(REQUIRED_REGION_CODES))

    # Extra offerings (DATA + AI)
    await seed_extra_offerings(session, org.id)
    await session.flush()

    # Offerings lookup
    offerings = {
        so.code: so
        for so in (await session.execute(
            select(ServiceOffering).where(ServiceOffering.org_id == org.id)
        )).scalars()
    }
    required = {"INT", "ART", "CLD", "DATA", "AI"}
    if not required.issubset(offerings.keys()):
        raise SystemExit(f"Missing offerings {required - offerings.keys()}")
    _bump("service_offerings", len(required))

    print("→ Seeding users...")
    users = await seed_users(session, org_id=org.id, regions=regions)

    print("→ Seeding accounts...")
    accounts = await seed_accounts(session, org_id=org.id, regions=regions, users=users)

    print("→ Seeding contacts...")
    contacts = await seed_contacts(session, org_id=org.id, accounts=accounts)

    print("→ Seeding leads...")
    leads = await seed_leads(
        session, org_id=org.id, regions=regions, users=users, accounts=accounts,
    )

    print("→ Seeding opportunities...")
    opps = await seed_opportunities(
        session, org_id=org.id, regions=regions, users=users,
        accounts=accounts, offerings=offerings, contacts=contacts,
    )

    print("→ Linking converted lead → opportunity...")
    await link_converted_lead(session, leads, opps)
    await session.flush()

    print("→ Seeding goals and tags...")
    await seed_goals_and_tags(session, org_id=org.id, accounts=accounts, opps=opps)

    print("→ Seeding GTM targets...")
    await seed_gtm_targets(session, org_id=org.id, users=users, offerings=offerings)

    print("→ Seeding sales pairings...")
    pairing_count = await seed_sales_pairings(
        session, org_id=org.id, users=users, offerings=offerings,
    )
    print(f"  Active SalesPairing rows in org: {pairing_count}")

    print("→ Seeding BoB snapshots...")
    await seed_bob_snapshots(session, org_id=org.id, users=users, offerings=offerings)

    print("→ Seeding activities + action items...")
    await seed_activities_and_action_items(
        session, org_id=org.id, opps=opps, users=users, accounts=accounts,
    )

    print("→ Seeding agent settings...")
    await seed_agent_settings(session, org_id=org.id)


async def print_actual_counts(session: AsyncSession, org_id) -> None:
    """Print per-table totals queried fresh from the DB (post-commit)."""
    from sqlalchemy import func

    queries = [
        ("organizations",          select(func.count()).select_from(Organization).where(Organization.id == org_id)),
        ("regions",                select(func.count()).select_from(Region)),
        ("service_offerings",      select(func.count()).select_from(ServiceOffering).where(ServiceOffering.org_id == org_id)),
        ("users",                  select(func.count()).select_from(User).where(User.org_id == org_id)),
        ("accounts",               select(func.count()).select_from(Account).where(Account.org_id == org_id)),
        ("contacts",               select(func.count()).select_from(Contact).where(Contact.org_id == org_id)),
        ("leads",                  select(func.count()).select_from(Lead).where(Lead.org_id == org_id)),
        ("opportunities",          select(func.count()).select_from(Opportunity).where(Opportunity.org_id == org_id)),
        ("goals_aspirations",      select(func.count()).select_from(GoalAspiration).where(GoalAspiration.org_id == org_id)),
        ("opportunity_goal_tags",  select(func.count()).select_from(OpportunityGoalTag)),
        ("gtm_targets",            select(func.count()).select_from(GtmTarget).where(GtmTarget.org_id == org_id)),
        ("sales_pairings",         select(func.count()).select_from(SalesPairing).where(SalesPairing.org_id == org_id)),
        ("bob_snapshots",          select(func.count()).select_from(BobSnapshot).where(BobSnapshot.org_id == org_id)),
        ("activities",             select(func.count()).select_from(Activity).where(Activity.org_id == org_id)),
        ("action_items",           select(func.count()).select_from(ActionItem).where(ActionItem.org_id == org_id)),
        ("agent_settings",         select(func.count()).select_from(AgentSetting).where(AgentSetting.org_id == org_id)),
    ]
    print("\n── Per-table totals (for org pinacca) ──")
    for name, q in queries:
        n = (await session.execute(q)).scalar()
        print(f"  {name:<24} {n}")


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        try:
            await seed_all(session)
            await session.commit()
        except Exception as exc:
            await session.rollback()
            # The exception itself includes the offending row context from SQLAlchemy.
            print(f"\nERROR — seed failed: {exc!r}")
            raise SystemExit(1)

    # Fresh session for verification counts
    async with factory() as session:
        org = (await session.execute(
            select(Organization).where(Organization.slug == "pinacca")
        )).scalar_one()
        await print_actual_counts(session, org.id)

    print("\nSeed complete.")


if __name__ == "__main__":
    asyncio.run(main())
