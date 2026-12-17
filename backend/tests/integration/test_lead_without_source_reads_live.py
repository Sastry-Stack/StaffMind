
from __future__ import annotations

import uuid

import pytest

from src.models.lead import Lead, LeadStatus, SourceChannel
from src.models.lead_source import LeadSource
from src.routers import exports as exports_router
from src.routers.leads import get_lead, list_leads
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


@pytest.fixture
async def exec_actor(seeded_world, actor_for):
    return actor_for(seeded_world.user_exec_a)


async def _sourceless_lead(session, w, *, subject: str) -> Lead:
    lead = Lead(
        org_id=w.org_a.id,
        subject=subject,
        source_channel=None,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        owner_user_id=w.user_exec_a.id,
        status=LeadStatus.NEW,
        source_system="dynamics",
        source_record_id=f"lead-{uuid.uuid4().hex[:12]}",
    )
    session.add(lead)
    await session.flush()
    return lead


@pytest.mark.asyncio
async def test_the_list_survives_a_lead_with_no_source(
    session, seeded_world, exec_actor,
):
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    await LeadService(session, exec_actor).create(
        subject=f"Sourced {uuid.uuid4().hex[:6]}", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    bare = await _sourceless_lead(session, w, subject=f"Migrated {uuid.uuid4().hex[:6]}")

    page = await list_leads(exec_actor, session, page=1, page_size=200)

    got = {i.subject: i for i in page.items}
    assert bare.subject in got, "the source-less lead is missing from the list"
    assert got[bare.subject].source_channel is None
    assert any(i.source_channel == channel for i in page.items)


@pytest.mark.asyncio
async def test_the_single_record_read_survives_it_too(
    session, seeded_world, exec_actor,
):
    w = seeded_world
    bare = await _sourceless_lead(session, w, subject=f"Detail {uuid.uuid4().hex[:6]}")

    got = await get_lead(exec_actor, session, bare.id)

    assert got.id == bare.id
    assert got.source_channel is None


@pytest.mark.asyncio
async def test_it_exports_as_an_empty_cell_not_the_word_none(
    session, seeded_world, exec_actor,
):
    w = seeded_world
    bare = await _sourceless_lead(session, w, subject=f"Export {uuid.uuid4().hex[:6]}")

    resp = await exports_router.export_leads(exec_actor, session, fmt="csv")
    body = b"".join([resp.body] if hasattr(resp, "body") else []).decode() or ""
    if not body:
        chunks = [c async for c in resp.body_iterator]
        body = b"".join(
            c if isinstance(c, bytes) else c.encode() for c in chunks
        ).decode()

    row = next(line for line in body.splitlines() if bare.subject in line)
    assert "None" not in row
    assert ",," in row or row.rstrip().endswith(",")


@pytest.mark.asyncio
async def test_filtering_by_source_does_not_return_the_source_less_lead(
    session, seeded_world, exec_actor,
):
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    bare = await _sourceless_lead(session, w, subject=f"Filtered {uuid.uuid4().hex[:6]}")

    page = await list_leads(
        exec_actor, session, page=1, page_size=200, source_channel=channel,
    )

    assert bare.subject not in {i.subject for i in page.items}
