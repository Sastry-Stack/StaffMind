"""Lead-source defaults — out-of-box provisioning.

`lead_sources` is a per-org display mirror of the `SourceChannel` enum
(labels/icons/sort for the Create-Lead dropdown). A freshly-provisioned org
has none, which left the dropdown empty and blocked lead capture — real
onboarding friction.

`ensure_default_lead_sources` lazily seeds the eight system codes when (and
only when) an org has no lead sources yet. It is:
  * self-healing — any org gets a working catalog on first read,
  * idempotent + race-safe — ON CONFLICT DO NOTHING on (org_id, code),
  * non-destructive — never runs once an org has any rows, so manual admin
    config (edit/toggle/add via /lead-sources) always wins.

Dual-path by design: the catalog is auto-provisioned (agentic) AND fully
hand-editable by org admins (manual).
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource

# Canonical display config for the eight system SourceChannel codes. Order is
# the default picker order; admins can reorder/relabel/deactivate afterwards.
# Icons intentionally blank — enterprise UI reads by label, not emoji (an admin
# may still opt an icon in via Settings, but the defaults ship icon-less).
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
    """Seed the eight system lead sources for `org_id` iff it has none.

    Returns the number of rows inserted (0 when the org already had sources).
    Safe to call on every /lead-sources read.
    """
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
        # Race-safe: a concurrent first-read on the same empty org can't
        # create duplicates (unique on org_id+code).
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_LEAD_SOURCES)
