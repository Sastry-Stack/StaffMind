"""The Leads grid can be filtered by the person on the lead.

Asked for 2026-12-09: "we need to have that column in leads as well with the
same kind of filters similar to Opps."

Why there are TWO filters rather than one, which is the whole design here: a
lead's person has two legitimate shapes (rule 11, exclusive branches) —

  * LINKED   — `primary_contact_id` points at a real Contact row. This is the
               existing-account branch, and the only shape an id-based filter
               can express. It is the exact twin of the Opportunities filter.
  * TYPED    — `contact_first_name`/`contact_last_name`/`contact_email` were
               captured on the lead itself. This is the net-new-company branch
               and what the Dynamics import produces. There is no id to filter
               on, so only a text match can reach these rows.

On the data this was built against, 87 of 89 leads carried ONLY the typed
shape. A filter that served only the linked branch would therefore have been
correct, parity-compliant, and useless — the half-surface rule 11 forbids.

Both filters also ride the SAME condition builder as `summarize()` and the
CSV/Excel export, so a breakdown, a page and a file cannot disagree.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


@pytest.fixture
async def world(session, seeded_world, actor_for):
    """One LINKED lead, one TYPED lead, one lead with NO person.

    The third is the control that keeps every "absent" assertion honest: if a
    filter accidentally matched everything, this row would show up too.
    """
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    tag = uuid.uuid4().hex[:6]

    contact = await ContactService(session, actor).create(
        account_id=w.account_a1.id,
        first_name=f"Rosa{tag}",
        last_name=f"Iqbal{tag}",
        email=f"rosa.{tag}@example.com",
        title="VP Technology",
    )
    svc = LeadService(session, actor)
    linked = await svc.create(
        subject=f"Linked {tag}", source_channel=ch,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
        primary_contact_id=contact.id,
    )
    typed = await svc.create(
        subject=f"Typed {tag}", source_channel=ch,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
        contact_first_name=f"Priya{tag}", contact_last_name=f"Nakamura{tag}",
        contact_email=f"priya.{tag}@example.com",
    )
    nobody = await svc.create(
        subject=f"Nobody {tag}", source_channel=ch,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    await session.flush()

    class W:
        pass

    W.tag, W.svc, W.contact = tag, svc, contact
    W.linked, W.typed, W.nobody = linked, typed, nobody
    return W


async def _ids(world, **filters):
    rows, _ = await world.svc.list(limit=200, **filters)
    return {r.id for r in rows}


# ── contact_contains — the column's funnel, reaches BOTH shapes ────────────

@pytest.mark.asyncio
async def test_contact_contains_finds_the_typed_person(world):
    ids = await _ids(world, contact_contains=f"Priya{world.tag} Nakamura{world.tag}")
    assert world.typed.id in ids
    assert world.linked.id not in ids
    assert world.nobody.id not in ids


@pytest.mark.asyncio
async def test_contact_contains_finds_the_linked_contact(world):
    ids = await _ids(world, contact_contains=f"Rosa{world.tag} Iqbal{world.tag}")
    assert world.linked.id in ids
    assert world.typed.id not in ids
    assert world.nobody.id not in ids


@pytest.mark.asyncio
async def test_contact_contains_matches_either_email(world):
    typed_ids = await _ids(world, contact_contains=f"priya.{world.tag}@example.com")
    assert world.typed.id in typed_ids
    linked_ids = await _ids(world, contact_contains=f"rosa.{world.tag}@example.com")
    assert world.linked.id in linked_ids


@pytest.mark.asyncio
async def test_contact_contains_accepts_a_reversed_name(world):
    """Rides the shared `person_name_predicate`, so it inherits every spelling
    that rule already handles — including the "Last, First" export shape."""
    ids = await _ids(world, contact_contains=f"Nakamura{world.tag}, Priya{world.tag}")
    assert world.typed.id in ids


@pytest.mark.asyncio
async def test_a_lead_with_no_person_matches_no_contact_filter(world):
    """Stated rather than hidden: no person means no match, which is what the
    dash in the column already says."""
    for term in (f"Priya{world.tag}", f"Rosa{world.tag}", "anybody"):
        assert world.nobody.id not in await _ids(world, contact_contains=term)


@pytest.mark.asyncio
async def test_a_name_nobody_has_matches_nothing(world):
    """Negative control — the filter must not pass by matching too much."""
    ids = await _ids(world, contact_contains=f"Priya{world.tag} Iqbal{world.tag}")
    assert world.typed.id not in ids
    assert world.linked.id not in ids


# ── primary_contact_id — the Opportunities-style id filter ────────────────

@pytest.mark.asyncio
async def test_primary_contact_id_matches_only_the_linked_lead(world):
    ids = await _ids(world, primary_contact_id=world.contact.id)
    assert world.linked.id in ids
    assert world.typed.id not in ids, (
        "a typed person has no contact id and must not be matched by one"
    )
    assert world.nobody.id not in ids


@pytest.mark.asyncio
async def test_primary_contact_id_accepts_a_list(world):
    ids = await _ids(world, primary_contact_id=[world.contact.id])
    assert world.linked.id in ids


# ── the filters ride the shared builder ───────────────────────────────────

@pytest.mark.asyncio
async def test_the_total_agrees_with_the_page(world):
    """Both filters are Lead-only conditions, so they land on the COUNT query
    unchanged — a page that shows one row must not report a total of three."""
    rows, total = await world.svc.list(
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}", limit=200,
    )
    assert total == len(rows) == 1


@pytest.mark.asyncio
async def test_summarize_filters_identically_to_the_list(world):
    """A breakdown and the list a user drills into from it must never be able
    to disagree about which leads they describe."""
    rows, _ = await world.svc.list(
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}", limit=200,
    )
    summary = await world.svc.summarize(
        group_by="status",
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}",
    )
    assert summary["totals"]["count"] == len(rows)
