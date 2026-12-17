
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource

_DEFAULTS: list[tuple[SourceChannel, str, str]] = [
    (SourceChannel.INBOUND_MARKETING, "Inbound Marketing", ""),
    (SourceChannel.OUTBOUND_MARKETING, "Outbound Marketing", ""),
    (SourceChannel.RFP_RFI_INBOUND, "RFP / RFI Inbound", ""),
    (SourceChannel.PARTNER_REFERRAL, "Partner Referral", ""),
    (SourceChannel.SISTER_COMPANY_REFERRAL, "Sister Company Referral", ""),
    (SourceChannel.INTERNAL_REFERRAL, "Internal Referral", ""),
    (SourceChannel.SALESPERSON_CONTACTS, "Salesperson Contacts", ""),
    (SourceChannel.ACCOUNT_FARMING, "Account Farming", ""),
]
DEFAULT_LEAD_SOURCES: list[dict[str, object]] = [
    {"code": ch.value, "label": label, "icon": icon, "sort_order": i}
    for i, (ch, label, icon) in enumerate(_DEFAULTS, start=1)
]


async def ensure_default_lead_sources(session: AsyncSession, org_id: uuid.UUID) -> int:
    existing = (
        await session.execute(
            select(func.count())
            .select_from(LeadSource)
            .where(LeadSource.org_id == org_id)
        )
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(LeadSource)
        .values([
            {
                "org_id": org_id,
                "code": d["code"],
                "label": d["label"],
                "icon": d["icon"],
                "sort_order": d["sort_order"],
                "is_active": True,
                "is_system": True,
            }
            for d in DEFAULT_LEAD_SOURCES
        ])
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_LEAD_SOURCES)
