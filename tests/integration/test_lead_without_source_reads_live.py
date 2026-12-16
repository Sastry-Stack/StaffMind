"""A lead with NO source must READ BACK — the half 0073 forgot.

2026-09-09, found by the org on the first real import: the Leads page returned
`500 An unexpected error occurred`, for every lead, because ONE of them had no
source channel.

0073 made `leads.source_channel` nullable so a migrated lead need not carry a
channel Dynamics never recorded. Three contracts were checked — what the column
permits, what `LeadCreate` demands, what the importer writes — and the fourth
was not: `LeadResponse.source_channel` was still `str`, so pydantic refused to
serialise `None`, and a list response is all-or-nothing. One migrated row took
down the page for every other lead on it.

**A nullable column has a READ contract too.** Relaxing a write path without it
is a page-level outage waiting for the first NULL, and it cannot be caught by a
service-level test: `LeadService.list` returns ORM rows and is perfectly happy.
The failure lives in the router's response model, so these tests go through the
ROUTER FUNCTIONS the API actually calls.

Covered here: the list, the single-record read, and the CSV export — the three
ways a source-less lead reaches a human.
"""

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
    """Written the way the importer writes it — directly, with no channel.

    `LeadService.create` would refuse this (and must keep refusing it: a human
    creating a lead names its source), so the row is built as the migration
    path builds it. That is precisely the row the read path has to survive.
    """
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
    # A NORMAL lead beside it, because the bug's real damage was collateral:
    # the source-less row is one item in the page, and its refusal took every
    # other lead's row down with it.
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
    # And the ordinary lead is still there: no collateral damage.
    assert any(i.source_channel == channel for i in page.items)


@pytest.mark.asyncio
async def test_the_single_record_read_survives_it_too(
    session, seeded_world, exec_actor,
):
    """The detail route has its own response model, so it fails independently
    of the list — clicking the row must not 500 either."""
    w = seeded_world
    bare = await _sourceless_lead(session, w, subject=f"Detail {uuid.uuid4().hex[:6]}")

    got = await get_lead(exec_actor, session, bare.id)

    assert got.id == bare.id
    assert got.source_channel is None


@pytest.mark.asyncio
async def test_it_exports_as_an_empty_cell_not_the_word_none(
    session, seeded_world, exec_actor,
):
    """An export is the list route rendered, so it inherits the same hazard —
    and a missing source must leave the cell BLANK. "None" in a spreadsheet
    column reads as a value, and would be indistinguishable from a channel
    somebody actually named that."""
    w = seeded_world
    bare = await _sourceless_lead(session, w, subject=f"Export {uuid.uuid4().hex[:6]}")

    resp = await exports_router.export_leads(exec_actor, session, fmt="csv")
    body = b"".join([resp.body] if hasattr(resp, "body") else []).decode() or ""
    if not body:  # streaming response
        chunks = [c async for c in resp.body_iterator]
        body = b"".join(
            c if isinstance(c, bytes) else c.encode() for c in chunks
        ).decode()

    row = next(line for line in body.splitlines() if bare.subject in line)
    assert "None" not in row
    # The subject is followed by an EMPTY field where the source would be.
    assert ",," in row or row.rstrip().endswith(",")


@pytest.mark.asyncio
async def test_filtering_by_source_does_not_return_the_source_less_lead(
    session, seeded_world, exec_actor,
):
    """Stated in 0073 and worth holding: in SQL a NULL equals nothing, so a
    lead with no channel is absent from every source-based read. That is the
    right answer — it belongs to no source — but it is a real consequence and
    it must not quietly become "returned under some default"."""
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    bare = await _sourceless_lead(session, w, subject=f"Filtered {uuid.uuid4().hex[:6]}")

    page = await list_leads(
        exec_actor, session, page=1, page_size=200, source_channel=channel,
    )

    assert bare.subject not in {i.subject for i in page.items}
