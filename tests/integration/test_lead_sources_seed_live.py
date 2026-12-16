"""Live-Postgres tests — lead-source out-of-box defaults.

A fresh org starts with zero lead_sources, which left the Create-Lead
dropdown empty (real onboarding friction). `ensure_default_lead_sources`
lazily seeds the eight system SourceChannel codes so lead creation works
out of the box, self-healing for any org, while admins keep full manual
control (edit/toggle/add via /lead-sources).
"""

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
    # Fresh org — no lead sources yet.
    assert await _codes(session, org.id) == set()

    await ensure_default_lead_sources(session, org.id)
    await session.flush()

    rows = (
        await session.execute(
            select(LeadSource).where(LeadSource.org_id == org.id)
        )
    ).scalars().all()
    # Exactly the eight SourceChannel codes, all system + active, labelled.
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
    await ensure_default_lead_sources(session, org.id)  # second call = no-op
    await session.flush()
    assert await _codes(session, org.id) == {c.value for c in SourceChannel}


@pytest.mark.asyncio
async def test_does_not_clobber_manual_sources(session, seeded_world):
    """If an org has already been managed manually (any rows), the lazy
    seed must NOT run — manual config wins."""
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
    # Untouched: still just the one manual row.
    assert len(rows) == 1
    assert rows[0].label == "Custom Inbound"
    assert rows[0].is_system is False
