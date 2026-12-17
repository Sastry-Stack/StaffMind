#!/usr/bin/env python3

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_session_factory

from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering

from src.models.user import User, UserRole

from src.models.account import Account, AccountStatus, RevenueBand
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus, MqlStatus, SourceChannel, SqlStatus
from src.models.opportunity import (
    CloseOutcome,
    ClosedLostReason,
    EngagementType,
    Opportunity,
    OppHeat,
    OppStage,
)

from src.models.goal import GoalAspiration, GoalStatus, OpportunityGoalTag
from src.models.target_bob_forecast import BobSnapshot, GtmTarget
from src.models.sow_claim import (
    ClaimArtefactStatus,
    ClaimRedlineState,
    ClaimStatusSurface,
)

from src.models.activity_transcript import (
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
    MeetingTranscript,
    RecordingProvider,
    TranscriptProcessed,
    TranscriptTag,
    TagApprovalStatus,
    TagType,
)


USERS_SPEC = [
    ("admin@pinacca.com",         UserRole.ORG_ADMIN,          "US",    "Alex",    "Admin"),
    ("sales.leader.us@pinacca.com", UserRole.SALES_MANAGER,    "US",    "Sara",    "Stevens"),
    ("rep.us@pinacca.com",        UserRole.SALES_REP,          "US",    "Ravi",    "Patel"),
    ("rep.au@pinacca.com",        UserRole.SALES_REP,          "AU",    "Asha",    "Wong"),
    ("rep.in@pinacca.com",        UserRole.SALES_REP,          "IN-AS", "Indrani", "Iyer"),
    ("rep.me@pinacca.com",        UserRole.SALES_REP,          "ME",    "Marwan",  "Khalil"),
    ("presales.us@pinacca.com",   UserRole.PRE_SALES,          "US",    "Priya",   "Sharma"),
    ("marketing@pinacca.com",     UserRole.MARKETING_LEAD,     "US",    "Maya",    "Marsh"),
    ("ops@pinacca.com",           UserRole.SALES_OPS,          "US",    "Olivia",  "Ortiz"),
    ("partner.acme@external.com",   UserRole.RESTRICTED_PARTNER, "US",    "Pat",     "Partner"),
]


ACCOUNTS_SPEC = [
    ("Acme Corporation",    "US",    "Manufacturing",  RevenueBand.OVER_1B,           "US"),
    ("Northwind Trading",   "US",    "Retail",         RevenueBand.FROM_250M_TO_1B,   "US"),
    ("Globex Industries",   "US",    "Energy",         RevenueBand.OVER_1B,           "US"),
    ("Initech Software",    "US",    "Technology",     RevenueBand.FROM_50M_TO_250M,  "US"),
    ("Outback Logistics",   "AU",    "Logistics",      RevenueBand.FROM_50M_TO_250M,  "AU"),
    ("Sydney FinCo",        "AU",    "Financial Svcs", RevenueBand.FROM_250M_TO_1B,   "AU"),
    ("Bengaluru Health",    "IN-AS", "Healthcare",     RevenueBand.FROM_50M_TO_250M,  "IN"),
    ("Hyderabad Robotics",  "IN-AS", "Manufacturing",  RevenueBand.UNDER_50M,         "IN"),
    ("Dubai Hospitality",   "ME",    "Hospitality",    RevenueBand.FROM_250M_TO_1B,   "AE"),
    ("Riyadh Energy",       "ME",    "Energy",         RevenueBand.OVER_1B,           "SA"),
]


OPPS_SPEC = [
    ("Acme Data Platform Phase 1",   "Acme Corporation",  "rep.us@pinacca.com",  OppStage.QUALIFYING,  OppHeat.WARM,      120000, "USD", 3,             "INT",    None,                None),
    ("Northwind ERP Modernisation",  "Northwind Trading", "rep.us@pinacca.com",  OppStage.QUALIFYING,  OppHeat.HOT,       450000, "USD", 5,             "INT",    None,                None),
    ("Globex Cloud Migration",       "Globex Industries", "rep.us@pinacca.com",  OppStage.DEVELOPING,  OppHeat.HOT,       780000, "USD", 12,            "CLD",    None,                None),
    ("Initech AI Discovery",         "Initech Software",  "rep.us@pinacca.com",  OppStage.DEVELOPING,  OppHeat.SIZZLING,  95000,  "USD", 4,             "ART",    None,                None),
    ("Outback Last-Mile Routing",    "Outback Logistics", "rep.au@pinacca.com",  OppStage.PROPOSING,   OppHeat.HOT,       320000, "AUD", 18,            "INT",    None,                None),
    ("Sydney FinCo KYC Refresh",     "Sydney FinCo",      "rep.au@pinacca.com",  OppStage.PROPOSING,   OppHeat.WARM,      540000, "AUD", 25,            "INT",    None,                None),
    ("Bengaluru Health PACS",        "Bengaluru Health",  "rep.in@pinacca.com",  OppStage.CLOSING,     OppHeat.HOT,       210000, "USD", 9,             "INT",    None,                None),
    ("Dubai Hospitality CDP",        "Dubai Hospitality", "rep.me@pinacca.com",  OppStage.CLOSING,     OppHeat.SIZZLING,  680000, "USD", 6,             "ART",    None,                None),
    ("Globex Data-Lake Phase 0",     "Globex Industries", "rep.us@pinacca.com",  OppStage.CLOSING,     OppHeat.HOT,       145000, "USD", 0,             "CLD",    CloseOutcome.WON,    None),
    ("Riyadh Energy Asset Hub",      "Riyadh Energy",     "rep.me@pinacca.com",  OppStage.CLOSING,     OppHeat.HOT,       890000, "USD", 0,             "INT",    CloseOutcome.WON,    None),
    ("Hyderabad Robotics MES",       "Hyderabad Robotics", "rep.in@pinacca.com", OppStage.CLOSING,     OppHeat.COLD,      280000, "USD", 0,             "INT",    CloseOutcome.LOST,   ClosedLostReason.COMPETITION),
]


def _v(e):
    return e.value if e is not None else None


async def _get_or_create_user(
    session, *, org_id, region_id, email, role: UserRole, first, last
) -> User:
    existing = (await session.execute(
        select(User).where(User.org_id == org_id).where(User.email == email)
    )).scalar_one_or_none()
    if existing:
        print(f". User {email} already present")
        return existing
    u = User(
        id=uuid.uuid4(), org_id=org_id, email=email,
        role=role.value,
        first_name=first, last_name=last, region_id=region_id,
        is_active=True, is_locked=False,
        is_restricted_partner=(role == UserRole.RESTRICTED_PARTNER),
        entra_object_id=f"demo-{email.split('@')[0]}",
    )
    session.add(u)
    print(f"+ User {email}  role={role.value}")
    return u


async def _get_or_create_account(
    session, *, org_id, region_id, name, industry, band, country, owner_user_id
) -> Account:
    existing = (await session.execute(
        select(Account).where(Account.org_id == org_id).where(Account.name == name)
    )).scalar_one_or_none()
    if existing:
        print(f". Account {name} already present")
        return existing
    is_customer = "Globex" in name or "Riyadh" in name
    a = Account(
        id=uuid.uuid4(), org_id=org_id, name=name,
        normalized_name=name.lower().replace(" inc", "").replace(" corporation", "").strip(),
        region_id=region_id, industry=industry,
        revenue_band=band.value,
        country=country,
        account_status=(AccountStatus.ACTIVE_CUSTOMER.value if is_customer else AccountStatus.PROSPECT.value),
        owner_user_id=owner_user_id,
    )
    session.add(a)
    print(f"+ Account {name}")
    return a


def _short_id(idx: int) -> str:
    return f"OPP-{idx:05d}"


async def seed_demo(session: AsyncSession) -> None:
    org = (await session.execute(
        select(Organization).where(Organization.slug == "pinacca")
    )).scalar_one_or_none()
    if org is None:
        raise SystemExit(
            "❌ Run `make seed-docker` (foundation seed) before this demo seed — "
            "the Pinacca organization must exist first."
        )
    print(f"  Using organization {org.slug}  {org.id}")

    regions = {r.code: r for r in (await session.execute(select(Region))).scalars()}
    if not {"US", "AU", "IN-AS", "ME"}.issubset(regions.keys()):
        raise SystemExit("❌ Regions missing — run `make seed-docker` first.")
    offerings = {
        so.code: so
        for so in (await session.execute(
            select(ServiceOffering).where(ServiceOffering.org_id == org.id)
        )).scalars()
    }
    if not {"INT", "ART", "CLD"}.issubset(offerings.keys()):
        raise SystemExit("❌ Service offerings missing — run `make seed-docker` first.")

    users: dict[str, User] = {}
    for email, role, region_code, first, last in USERS_SPEC:
        users[email] = await _get_or_create_user(
            session, org_id=org.id, region_id=regions[region_code].id,
            email=email, role=role, first=first, last=last,
        )
    await session.flush()

    accounts: dict[str, Account] = {}
    region_to_owner = {
        "US": "rep.us@pinacca.com",
        "AU": "rep.au@pinacca.com",
        "IN-AS": "rep.in@pinacca.com",
        "ME": "rep.me@pinacca.com",
    }
    for name, region_code, industry, band, country in ACCOUNTS_SPEC:
        accounts[name] = await _get_or_create_account(
            session,
            org_id=org.id, region_id=regions[region_code].id,
            name=name, industry=industry, band=band, country=country,
            owner_user_id=users[region_to_owner[region_code]].id,
        )
    await session.flush()

    for name, acct in accounts.items():
        existing = (await session.execute(
            select(Contact).where(Contact.account_id == acct.id).where(Contact.is_primary)
        )).scalar_one_or_none()
        if existing:
            continue
        c = Contact(
            id=uuid.uuid4(), org_id=org.id, account_id=acct.id,
            first_name="Casey", last_name="Customer",
            email=f"casey@{name.lower().replace(' ', '')}.com",
            title="VP Technology", is_primary=True, is_decision_maker=True,
        )
        session.add(c)
        print(f"+ Contact for {name}")
    await session.flush()

    leads_to_seed = [
        ("Acme — interested in data platform RFI",   "US",    "rep.us@pinacca.com", SourceChannel.RFP_RFI_INBOUND,        LeadStatus.NEW),
        ("Northwind — booth lead at NRF",            "US",    "rep.us@pinacca.com", SourceChannel.OUTBOUND_MARKETING,     LeadStatus.ATTEMPTING_CONTACT),
        ("Outback — referral from sister company",   "AU",    "rep.au@pinacca.com", SourceChannel.SISTER_COMPANY_REFERRAL, LeadStatus.ENGAGED),
        ("Bengaluru — webinar follow-up",            "IN-AS", "rep.in@pinacca.com", SourceChannel.INBOUND_MARKETING,      LeadStatus.QUALIFIED),
        ("Dubai — partner intro",                    "ME",    "rep.me@pinacca.com", SourceChannel.PARTNER_REFERRAL,       LeadStatus.QUALIFIED),
    ]
    for subject, region_code, owner_email, channel, status_ in leads_to_seed:
        existing = (await session.execute(
            select(Lead).where(Lead.org_id == org.id).where(Lead.subject == subject)
        )).scalar_one_or_none()
        if existing:
            print(f". Lead {subject[:40]}... already present")
            continue
        is_high = status_ in (LeadStatus.QUALIFIED, LeadStatus.ENGAGED)
        L = Lead(
            id=uuid.uuid4(), org_id=org.id,
            subject=subject,
            source_channel=channel.value,
            status=status_.value,
            mql_status=(MqlStatus.APPROVED.value if is_high else MqlStatus.PENDING.value),
            sql_status=(SqlStatus.APPROVED.value if status_ == LeadStatus.QUALIFIED else SqlStatus.PENDING.value),
            has_promise=False,
            owner_user_id=users[owner_email].id,
            region_id=regions[region_code].id,
            first_contact_at=datetime.now(timezone.utc) - timedelta(days=2),
        )
        session.add(L)
        print(f"+ Lead {subject[:40]}...")
    await session.flush()

    now = datetime.now(timezone.utc)
    fy = now.year
    opp_rows: list[Opportunity] = []
    PROB_BY_STAGE = {
        OppStage.QUALIFYING: 15, OppStage.DEVELOPING: 35,
        OppStage.PROPOSING: 60, OppStage.CLOSING: 85,
    }
    for idx, (name, acct_name, owner_email, stage, heat, tcv, ccy, days,
              off_code, outcome, lost_reason) in enumerate(OPPS_SPEC, start=1):
        existing = (await session.execute(
            select(Opportunity).where(Opportunity.org_id == org.id).where(Opportunity.name == name)
        )).scalar_one_or_none()
        if existing:
            print(f". Opportunity {name[:40]}... already present")
            opp_rows.append(existing)
            continue
        owner = users[owner_email]
        acct = accounts[acct_name]
        is_closed = outcome is not None
        opp = Opportunity(
            id=uuid.uuid4(), org_id=org.id,
            short_id=_short_id(idx),
            name=name,
            account_id=acct.id,
            owner_user_id=owner.id,
            pre_sales_lead_user_id=(users["presales.us@pinacca.com"].id
                                    if owner_email.startswith("rep.us") else None),
            service_offering_id=offerings[off_code].id,
            stage=stage.value,
            stage_changed_at=now - timedelta(days=days),
            heat=heat.value,
            probability_pct=(100 if outcome and outcome != CloseOutcome.LOST
                             else 0 if outcome == CloseOutcome.LOST
                             else PROB_BY_STAGE[stage]),
            has_promise=(stage in (OppStage.PROPOSING, OppStage.CLOSING) and not is_closed),
            tcv_amount=Decimal(str(tcv)),
            tcv_currency=ccy,
            expected_close_date=(now + timedelta(days=30)).date() if not is_closed else now.date(),
            engagement_type=(EngagementType.T_AND_M.value if off_code != "INT"
                             else EngagementType.FIXED_BID.value),
            region_id=acct.region_id,
            close_outcome=_v(outcome),
            close_outcome_at=now if is_closed else None,
            closed_lost_reason=_v(lost_reason),
            closed_lost_competitor=("BigConsultCo" if lost_reason else None),
            closed_lost_notes=("Customer cited bundled discount we couldn't match." if lost_reason else None),
        )
        session.add(opp)
        opp_rows.append(opp)
        print(f"+ Opportunity {opp.short_id} {name[:40]}... stage={stage.value} heat={heat.value}")
    await session.flush()

    for acct in accounts.values():
        existing = (await session.execute(
            select(GoalAspiration).where(GoalAspiration.account_id == acct.id)
        )).scalar_one_or_none()
        if existing:
            continue
        g = GoalAspiration(
            id=uuid.uuid4(), org_id=org.id, account_id=acct.id,
            name=f"FY{fy} TCV target — {acct.name[:40]}",
            target_tcv=Decimal("500000.00"), target_currency="USD",
            fiscal_year=fy, status=GoalStatus.ACTIVE.value,
        )
        session.add(g)
        await session.flush()
        for opp in opp_rows:
            if opp.account_id == acct.id and opp.close_outcome is None:
                session.add(OpportunityGoalTag(
                    org_id=opp.org_id, opportunity_id=opp.id, goal_id=g.id
                ))
    print("+ Goals + opp tags seeded")
    await session.flush()

    for off_code in ("INT", "ART", "CLD"):
        for owner_email in ("rep.us@pinacca.com", "rep.au@pinacca.com",
                            "rep.in@pinacca.com", "rep.me@pinacca.com"):
            existing = (await session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == org.id)
                .where(GtmTarget.fiscal_year == fy)
                .where(GtmTarget.service_offering_id == offerings[off_code].id)
                .where(GtmTarget.salesperson_user_id == users[owner_email].id)
                .where(GtmTarget.version == 1)
            )).scalar_one_or_none()
            if existing:
                continue
            session.add(GtmTarget(
                id=uuid.uuid4(), org_id=org.id,
                fiscal_year=fy,
                service_offering_id=offerings[off_code].id,
                salesperson_user_id=users[owner_email].id,
                target_amount=Decimal("750000.00"),
                currency="USD", version=1, version_label="initial",
            ))
    print("+ GTM targets seeded")
    await session.flush()

    rep_us = users["rep.us@pinacca.com"]
    for opp in opp_rows[:4]:
        existing = (await session.execute(
            select(Activity).where(Activity.opportunity_id == opp.id)
        )).scalar_one_or_none()
        if existing:
            continue
        acct_name = next(n for n, a in accounts.items() if a.id == opp.account_id)
        a = Activity(
            id=uuid.uuid4(), org_id=org.id,
            activity_type=ActivityType.MEETING.value,
            subject=f"Discovery call — {opp.name[:40]}",
            body="Discussed scope, success criteria, decision timeline.",
            occurred_at=now - timedelta(days=3),
            opportunity_id=opp.id, account_id=opp.account_id,
            participants={"pinacca": [rep_us.email],
                          "customer": [f"casey@{acct_name.lower().replace(' ', '')}.com"]},
            extracted_by_agent=False,
        )
        session.add(a)
        await session.flush()
        for desc, due_offset in [("Send capability deck v2", 3),
                                 ("Schedule architecture deep-dive with pre-sales", 7)]:
            session.add(ActionItem(
                id=uuid.uuid4(), org_id=org.id,
                source_activity_id=a.id, opportunity_id=opp.id,
                owner_user_id=rep_us.id,
                description=desc,
                due_date=(now + timedelta(days=due_offset)).date(),
                status=ActionItemStatus.OPEN.value,
            ))
    print("+ Activities + action items seeded")
    await session.flush()

    target_opp = opp_rows[2]
    existing_t = (await session.execute(
        select(MeetingTranscript).where(MeetingTranscript.org_id == org.id)
    )).scalar_one_or_none()
    if existing_t is None:
        mt = MeetingTranscript(
            id=uuid.uuid4(), org_id=org.id,
            meeting_id="DEMO-MTG-001",
            provider=RecordingProvider.MANUAL_UPLOAD.value,
            recorded_at=now - timedelta(days=1),
            participants={"pinacca": [rep_us.email, users["presales.us@pinacca.com"].email],
                          "customer": ["casey@globexindustries.com",
                                       "alex.cto@globexindustries.com"]},
            transcript_text=(
                "Sara: We've reviewed your RFP and we believe a phased migration is the right play.\n"
                "Casey: Agreed. Our board wants the data-platform piece live by Q2.\n"
                "Alex (CTO): I'm concerned about Snowflake licensing — can you take that on?\n"
                "Priya: Yes, we'll bundle it into the SOW. Also flagging that the Q2 timeline is aggressive.\n"
                "Casey: Let's commit to Q2 anyway. We'll line up internal resources.\n"
                "Sara: We'll get a draft SOW to you by Friday.\n"
            ),
            consent_captured=True,
            consent_evidence_ref="signed_consent_form_2026_05.pdf",
            processed_status=TranscriptProcessed.PROCESSED.value,
        )
        session.add(mt)
        await session.flush()
        for tag_type, content, conf in [
            (TagType.DECISION,    "Phased migration; data-platform piece live by Q2", 0.92),
            (TagType.ACTION_ITEM, "Send draft SOW by Friday", 0.95),
            (TagType.LESSON,      "Customer flagged Snowflake licensing; bundle into SOW going forward", 0.88),
        ]:
            session.add(TranscriptTag(
                id=uuid.uuid4(), org_id=org.id,
                transcript_id=mt.id,
                entity_type="opportunity", entity_id=target_opp.id,
                tag_type=tag_type.value, tag_content=content,
                confidence=Decimal(str(conf)),
                approval_status=TagApprovalStatus.PENDING.value,
            ))
        print(f"+ MeetingTranscript DEMO-MTG-001 + 3 HITL tags on {target_opp.short_id}")
    else:
        print(". MeetingTranscript already present")

    existing_bob = (await session.execute(
        select(BobSnapshot).where(BobSnapshot.org_id == org.id)
    )).scalar_one_or_none()
    if existing_bob is None:
        for rep_email in ("rep.us@pinacca.com", "rep.au@pinacca.com",
                          "rep.in@pinacca.com", "rep.me@pinacca.com"):
            session.add(BobSnapshot(
                id=uuid.uuid4(), org_id=org.id,
                snapshot_at=now,
                period_start=date(fy, 1, 1), period_end=date(fy, 12, 31),
                salesperson_user_id=users[rep_email].id,
                service_offering_id=offerings["INT"].id,
                bob_amount=Decimal("325000.00"),
                currency="USD",
                source_system="delivery_pmo_mis",
                source_reference=f"DEMO-BoB-FY{fy}",
            ))
        print("+ BoB snapshots seeded")
    else:
        print(". BoB snapshot already present")

    for opp in opp_rows:
        if opp.stage != OppStage.CLOSING.value or opp.close_outcome is not None:
            continue
        existing_claim = (await session.execute(
            select(ClaimStatusSurface).where(ClaimStatusSurface.opportunity_id == opp.id)
        )).scalar_one_or_none()
        if existing_claim:
            continue
        session.add(ClaimStatusSurface(
            id=uuid.uuid4(), org_id=org.id,
            opportunity_id=opp.id,
            nda_status=ClaimArtefactStatus.COUNTERSIGNED.value,
            msa_status=ClaimArtefactStatus.IN_DRAFT.value,
            sow_status=ClaimArtefactStatus.IN_REDLINE.value,
            redline_state=ClaimRedlineState.WITH_CUSTOMER.value,
            last_synced_at=now,
            claim_object_ids={"nda_id": "NDA-" + opp.short_id,
                              "msa_id": "MSA-" + opp.short_id},
        ))
        print(f"+ Claim status for {opp.short_id}")
    await session.flush()


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        try:
            await seed_demo(session)
            await session.commit()
            print("\n✅ Demo seed complete.")
            print("Log in via mock SSO at http://localhost:8701 — the dev user is")
            print("dev@pinacca.com (auto-provisioned). All seeded rows are visible.")
        except Exception:
            await session.rollback()
            raise


if __name__ == "__main__":
    asyncio.run(main())
