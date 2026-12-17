
from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.lead_source_service import ensure_default_lead_sources

pytestmark = pytest.mark.integration


async def _codes(session, org_id) -> set[str]:
    rows = (
        await session.execute(
            select(LeadSource).where(LeadSource.org_id == org_id)
        )
    ).scalars().all()
    return {r.code for r in rows}


@pytest.mark.asyncio
async def test_seeds_all_eight_system_sources(session, seeded_world):
    org = seeded_world.org_a
    assert await _codes(session, org.id) == set()

    await ensure_default_lead_sources(session, org.id)
    await session.flush()

    rows = (
        await session.execute(
            select(LeadSource).where(LeadSource.org_id == org.id)
        )
    ).scalars().all()
    assert {r.code for r in rows} == {c.value for c in SourceChannel}
    assert len(rows) == len(SourceChannel)
    assert all(r.is_system for r in rows)
    assert all(r.is_active for r in rows)
    assert all(r.label for r in rows)


@pytest.mark.asyncio
async def test_idempotent_no_duplicates(session, seeded_world):
    org = seeded_world.org_a
    await ensure_default_lead_sources(session, org.id)
    await session.flush()
    await ensure_default_lead_sources(session, org.id)
    await session.flush()
    assert await _codes(session, org.id) == {c.value for c in SourceChannel}


@pytest.mark.asyncio
async def test_does_not_clobber_manual_sources(session, seeded_world):
    org = seeded_world.org_a
    session.add(LeadSource(
        org_id=org.id, code=SourceChannel.INBOUND_MARKETING.value,
        label="Custom Inbound", icon="⭐", sort_order=1,
        is_active=True, is_system=False,
    ))
    await session.flush()

    await ensure_default_lead_sources(session, org.id)
    await session.flush()

    rows = (
        await session.execute(
            select(LeadSource).where(LeadSource.org_id == org.id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].label == "Custom Inbound"
    assert rows[0].is_system is False
