"""The share-target lookup — the narrowest thing that lets anyone share a view.

The org decided on 2026-11-18 that ALL roles may share saved views. That ran
into a real constraint: the user directory is `sales_manager`+, so a rep had
nothing to pick from.

Opening the directory was the wrong answer — it carries email, role and active
state, and the gate exists for a reason. This endpoint is the narrow
alternative: search-only, two-character minimum, id and display name, capped.
You can confirm a colleague you already know about; you cannot enumerate the
company.

It IS still a disclosure that did not exist before, which is why the shape is
pinned here rather than left to a reviewer to notice drifting.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.user import User, UserRole
from src.routers.users import list_share_targets
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


def _as(user, role="sales_rep") -> ActorContext:
    return ActorContext(
        org_id=user.org_id, user_id=user.id, role=role,
        region_id=user.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def findable(session, seeded_world):
    """Someone with a distinctive name to search for."""
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    u = User(
        org_id=w.org_a.id, email=f"zan-{tag}@example.com",
        first_name=f"Zanthe{tag}", last_name="Quillfeather",
        role=UserRole.SALES_REP, region_id=w.region_a1.id, is_active=True,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_a_rep_can_find_a_colleague(session, seeded_world, findable):
    """THE point: before this, a sales_rep could not learn a colleague exists
    from any endpoint, so "all roles can share" was unreachable."""
    w = seeded_world
    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session,
        q=findable.first_name[:6], limit=15,
    )
    assert findable.id in {r.id for r in rows}


@pytest.mark.asyncio
async def test_it_returns_a_name_and_NOTHING_else(session, seeded_world, findable):
    """A share needs a recipient, not a profile. No email, no role, no active
    flag — reusing the richer directory shape here would hand every rep the
    roster its gate exists to protect."""
    w = seeded_world
    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session,
        q=findable.first_name[:6], limit=15,
    )
    assert rows, "precondition: the fixture must be findable"
    assert set(rows[0].model_dump()) == {"id", "name"}


@pytest.mark.asyncio
async def test_you_cannot_browse_the_roster(session, seeded_world):
    """Two-character minimum, enforced by the signature. There is deliberately
    no list-everyone call — that is the difference between confirming a name
    and enumerating a company."""
    import inspect

    sig = inspect.signature(list_share_targets)
    q = sig.parameters["q"]
    assert q.default is inspect.Parameter.empty, "q must be REQUIRED"

    # The module uses `from __future__ import annotations`, so the annotation
    # is the SOURCE STRING rather than the evaluated object - asserting on the
    # text is what is actually available here, and it is the same declaration
    # FastAPI reads.
    declared = str(q.annotation)
    assert "min_length=2" in declared, (
        f"q needs a two-character minimum or this becomes a roster dump; "
        f"declared as {declared!r}"
    )


@pytest.mark.asyncio
async def test_it_excludes_yourself_an_external_partner_and_the_inactive(
    session, seeded_world
):
    """Three exclusions, each for its own reason: sharing with yourself is a
    no-op the UI should not offer; `restricted_partner` is an external,
    account-scoped actor and not a destination for the org's internal views
    (the same carve-out the importer makes); an inactive user cannot use what
    you share with them."""
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    surname = f"Shareable{tag}"

    gone = User(
        org_id=w.org_a.id, email=f"gone-{tag}@example.com",
        first_name="Inactive", last_name=surname, role=UserRole.SALES_REP,
        region_id=w.region_a1.id, is_active=False,
    )
    partner = User(
        org_id=w.org_a.id, email=f"ext-{tag}@example.com",
        first_name="External", last_name=surname,
        role=UserRole.RESTRICTED_PARTNER, region_id=w.region_a1.id,
        is_active=True, is_restricted_partner=True,
    )
    ok = User(
        org_id=w.org_a.id, email=f"ok-{tag}@example.com",
        first_name="Ordinary", last_name=surname, role=UserRole.SALES_REP,
        region_id=w.region_a1.id, is_active=True,
    )
    session.add_all([gone, partner, ok])
    await session.flush()

    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session, q=surname[:10], limit=25,
    )
    found = {r.id for r in rows}

    assert ok.id in found
    assert gone.id not in found, "an inactive user cannot use a shared view"
    assert partner.id not in found, "an external partner is not a target"
    assert w.user_rep_a1.id not in found, "sharing with yourself is a no-op"


@pytest.mark.asyncio
async def test_it_never_crosses_the_org_boundary(session, seeded_world):
    """Iron Rule 4. A lookup that leaked another tenant's names would be a
    worse disclosure than the directory this exists to avoid opening."""
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    other = User(
        org_id=w.org_b.id, email=f"b-{tag}@example.com",
        first_name=f"Bravo{tag}", last_name="Tenant", role=UserRole.SALES_REP,
        region_id=w.region_b1.id, is_active=True,
    )
    session.add(other)
    await session.flush()

    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session, q=f"Bravo{tag}"[:8], limit=25,
    )
    assert other.id not in {r.id for r in rows}
