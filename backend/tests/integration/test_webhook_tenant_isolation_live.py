
from __future__ import annotations

import uuid

import pytest

from src.models.organization import Organization
from src.services import webhook_endpoint_service as wh

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_one_tenants_secret_cannot_authenticate_as_another(session, seeded_world):
    a_row, a_secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="clm"
    )
    b_row, b_secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_b.id, kind="clm"
    )
    await session.flush()

    assert (await wh.resolve_org_from_credential(
        session, public_token=a_row.public_token,
        presented_secret=a_secret, kind="clm",
    )).id == seeded_world.org_a.id

    assert await wh.resolve_org_from_credential(
        session, public_token=b_row.public_token,
        presented_secret=a_secret, kind="clm",
    ) is None

    assert await wh.resolve_org_from_credential(
        session, public_token=a_row.public_token,
        presented_secret=b_secret, kind="clm",
    ) is None


@pytest.mark.asyncio
async def test_a_secret_is_scoped_to_its_KIND_as_well_as_its_org(session, seeded_world):
    clm_row, clm_secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="clm"
    )
    pmo_row, _ = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="pmo_actuals"
    )
    await session.flush()

    assert await wh.resolve_org_from_credential(
        session, public_token=pmo_row.public_token,
        presented_secret=clm_secret, kind="pmo_actuals",
    ) is None


@pytest.mark.asyncio
async def test_a_wrong_token_and_a_wrong_secret_are_indistinguishable(
    session, seeded_world
):
    row, secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="lead_capture"
    )
    await session.flush()

    assert await wh.resolve_org_from_credential(
        session, public_token="not-a-real-token",
        presented_secret=secret, kind="lead_capture",
    ) is None
    assert await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret="wrong", kind="lead_capture",
    ) is None


@pytest.mark.asyncio
async def test_rotation_keeps_the_previous_secret_working(session, seeded_world):
    row, original = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="teams_message"
    )
    await session.flush()

    row, rotated = await wh.rotate_secret(
        session, org_id=seeded_world.org_a.id, kind="teams_message"
    )
    await session.flush()

    assert rotated != original
    assert (await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret=rotated, kind="teams_message",
    )) is not None
    assert (await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret=original, kind="teams_message",
    )) is not None


@pytest.mark.asyncio
async def test_the_previous_secret_stops_working_once_it_expires(
    session, seeded_world
):
    from datetime import UTC, datetime, timedelta

    row, original = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="teams_meeting"
    )
    await session.flush()
    row, _ = await wh.rotate_secret(
        session, org_id=seeded_world.org_a.id, kind="teams_meeting"
    )
    row.prev_secret_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()

    assert await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret=original, kind="teams_meeting",
    ) is None


@pytest.mark.asyncio
async def test_a_suspended_tenant_refuses_inbound_writes(session, seeded_world):
    row, secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="clm"
    )
    await session.flush()
    assert await wh.resolve_org_from_credential(
        session, public_token=row.public_token, presented_secret=secret, kind="clm",
    ) is not None

    seeded_world.org_a.status = "suspended"
    await session.flush()

    assert await wh.resolve_org_from_credential(
        session, public_token=row.public_token, presented_secret=secret, kind="clm",
    ) is None


@pytest.mark.asyncio
async def test_the_plaintext_secret_is_returned_exactly_once(session, seeded_world):
    _, first = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_b.id, kind="lead_capture"
    )
    await session.flush()
    assert first

    row, second = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_b.id, kind="lead_capture"
    )
    assert second is None
    assert row.secret_encrypted
    assert first not in row.secret_encrypted


@pytest.mark.asyncio
async def test_tokens_are_unguessable_and_unique(session, seeded_world):
    rows = []
    for kind in ("clm", "pmo_actuals", "lead_capture"):
        row, _ = await wh.ensure_endpoint(
            session, org_id=seeded_world.org_a.id, kind=kind
        )
        rows.append(row)
    await session.flush()

    tokens = [r.public_token for r in rows]
    assert len(set(tokens)) == len(tokens)
    for t in tokens:
        assert len(t) >= 32, "a guessable token is the whole credential"
