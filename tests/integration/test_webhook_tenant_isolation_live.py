"""A webhook credential names its tenant. Finding C-1, the cross-tenant WRITE.

THE DEFECT
----------
`_verify_shared_secret` compared a presented secret against a deployment-wide
environment variable. The ORGANIZATION came from an `org_slug` field in the
request BODY. Those two facts were unrelated, and that was the whole bug: the
secret proved "you are an integration", never "you are THIS tenant's
integration".

Concretely — every system integrated with the first tenant (their CLM, their
PMO feed, their lead-capture form) held a credential that would write leads,
revenue actuals and contract statuses into ANY tenant, under a system actor
with leadership scope, by changing one string in a payload.

These are unauthenticated routes. There is no JWT to fall back on, so the
credential is the only thing standing between a caller and a tenant's data.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.organization import Organization
from src.services import webhook_endpoint_service as wh

pytestmark = pytest.mark.integration


# ------------------------------------------------- the credential names the org


@pytest.mark.asyncio
async def test_one_tenants_secret_cannot_authenticate_as_another(session, seeded_world):
    """THE test. Everything else in this file is supporting detail.

    Org A's credential, presented against org B's endpoint, must fail — which
    under the old scheme it would not have, because both were checked against
    the same environment variable.
    """
    a_row, a_secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="clm"
    )
    b_row, b_secret = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_b.id, kind="clm"
    )
    await session.flush()

    # Each works against its own endpoint.
    assert (await wh.resolve_org_from_credential(
        session, public_token=a_row.public_token,
        presented_secret=a_secret, kind="clm",
    )).id == seeded_world.org_a.id

    # A's secret against B's endpoint: refused.
    assert await wh.resolve_org_from_credential(
        session, public_token=b_row.public_token,
        presented_secret=a_secret, kind="clm",
    ) is None

    # ...and the reverse.
    assert await wh.resolve_org_from_credential(
        session, public_token=a_row.public_token,
        presented_secret=b_secret, kind="clm",
    ) is None


@pytest.mark.asyncio
async def test_a_secret_is_scoped_to_its_KIND_as_well_as_its_org(session, seeded_world):
    """A CLM credential must not post meeting transcripts.

    Without this, one leaked secret grants every inbound capability the tenant
    has — a lead-capture form's credential would also record revenue actuals.
    """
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
    """Both return None, so a prober cannot enumerate valid endpoint tokens by
    watching which failure they get (IAM-14)."""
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


# ------------------------------------------------------------------ rotation


@pytest.mark.asyncio
async def test_rotation_keeps_the_previous_secret_working(session, seeded_world):
    """Rotation must not be an outage.

    Without an overlap, "rotate the secret" and "break the integration" are the
    same operation — so secrets that cannot be rotated safely simply never get
    rotated, which is a worse outcome than the rotation itself.
    """
    row, original = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_a.id, kind="teams_message"
    )
    await session.flush()

    row, rotated = await wh.rotate_secret(
        session, org_id=seeded_world.org_a.id, kind="teams_message"
    )
    await session.flush()

    assert rotated != original
    # The new one works...
    assert (await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret=rotated, kind="teams_message",
    )) is not None
    # ...and so does the old one, until the window closes.
    assert (await wh.resolve_org_from_credential(
        session, public_token=row.public_token,
        presented_secret=original, kind="teams_message",
    )) is not None


@pytest.mark.asyncio
async def test_the_previous_secret_stops_working_once_it_expires(
    session, seeded_world
):
    """An overlap that never ends is just two live secrets forever."""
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


# ------------------------------------------------------------- tenant status


@pytest.mark.asyncio
async def test_a_suspended_tenant_refuses_inbound_writes(session, seeded_world):
    """The widest door in the product (LIF-05).

    These routes are unauthenticated, run under a leadership-scoped system
    actor, and create leads and record revenue. Enforcing suspension only at
    the login screen would leave every one of them open.
    """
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


# ---------------------------------------------------------------- mechanics


@pytest.mark.asyncio
async def test_the_plaintext_secret_is_returned_exactly_once(session, seeded_world):
    """SEC-04 "write-only" in practice: issued once, never readable again."""
    _, first = await wh.ensure_endpoint(
        session, org_id=seeded_world.org_b.id, kind="lead_capture"
    )
    await session.flush()
    assert first

    # A second call is idempotent and hands back NOTHING — there is no path
    # that re-reads a stored secret.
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
