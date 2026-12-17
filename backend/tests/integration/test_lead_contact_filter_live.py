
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
    ids = await _ids(world, contact_contains=f"Nakamura{world.tag}, Priya{world.tag}")
    assert world.typed.id in ids


@pytest.mark.asyncio
async def test_a_lead_with_no_person_matches_no_contact_filter(world):
    for term in (f"Priya{world.tag}", f"Rosa{world.tag}", "anybody"):
        assert world.nobody.id not in await _ids(world, contact_contains=term)


@pytest.mark.asyncio
async def test_a_name_nobody_has_matches_nothing(world):
    ids = await _ids(world, contact_contains=f"Priya{world.tag} Iqbal{world.tag}")
    assert world.typed.id not in ids
    assert world.linked.id not in ids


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


@pytest.mark.asyncio
async def test_the_total_agrees_with_the_page(world):
    rows, total = await world.svc.list(
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}", limit=200,
    )
    assert total == len(rows) == 1


@pytest.mark.asyncio
async def test_summarize_filters_identically_to_the_list(world):
    rows, _ = await world.svc.list(
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}", limit=200,
    )
    summary = await world.svc.summarize(
        group_by="status",
        contact_contains=f"Priya{world.tag} Nakamura{world.tag}",
    )
    assert summary["totals"]["count"] == len(rows)
