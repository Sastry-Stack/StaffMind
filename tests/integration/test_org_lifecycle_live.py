"""A tenant can be stopped — and stopping it actually stops it.

Before Phase 3 there was no way to suspend an organization, because there was
nothing to suspend. `organizations` had no status, and `get_current_actor` took
`org_id` straight off the JWT without ever loading the row, so there was no
point in the request path where a suspended tenant could have been refused.

That is survivable with one tenant, whose only suspension is switching the
deployment off. With two it is not.

These tests are behavioural on purpose. It would be easy to assert that the
column exists and that `suspend()` sets it — and to ship a suspension that
looks right in the database while every live session carries on working for
another fifteen minutes, which is precisely the bug. So what is pinned here is
the OUTCOME: after suspension, the actor is refused.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core import tenant_state
from src.core.exceptions import NotFound, Unauthorized, Validation
from src.models.audit_log import AuditLog
from src.models.organization import Organization
from src.services import org_lifecycle_service as lifecycle

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clear_state_cache():
    """The state cache is process-local with a 10s TTL. Tests move an org's
    status far faster than that, so a stale entry would make a passing test
    lie about the mechanism it is checking."""
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


# --------------------------------------------------------------- transitions


@pytest.mark.asyncio
async def test_suspend_then_reinstate_round_trips(session, seeded_world):
    org = seeded_world.org_a

    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    assert org.status == "suspended"
    assert org.status_reason == "non-payment"
    assert org.status_changed_at is not None
    assert org.admits_users is False

    await lifecycle.reinstate(
        session, org_id=org.id, reason="invoice settled", actor_user_id=None
    )
    assert org.status == "active"
    assert org.admits_users is True


@pytest.mark.asyncio
async def test_a_reason_is_required(session, seeded_world):
    """A tenant locked out with no recorded reason cannot be explained to the
    customer six months later (ADM-07)."""
    with pytest.raises(Validation):
        await lifecycle.suspend(
            session, org_id=seeded_world.org_a.id, reason="   ", actor_user_id=None
        )


@pytest.mark.asyncio
async def test_illegal_transitions_are_refused(session, seeded_world):
    """`provisioning` is a birth state, not somewhere a live tenant is sent.

    Moving an active tenant back to `provisioning` would make it look as though
    it had never been live, erasing the distinction between "being built" and
    "was running and we stopped it".
    """
    with pytest.raises(Validation):
        await lifecycle.set_status(
            session,
            org_id=seeded_world.org_a.id,
            new_status="provisioning",
            reason="re-seed",
            actor_user_id=None,
        )


@pytest.mark.asyncio
async def test_unknown_org_is_not_found(session):
    with pytest.raises(NotFound):
        await lifecycle.suspend(
            session, org_id=uuid.uuid4(), reason="x", actor_user_id=None
        )


# -------------------------------------------------------------------- audit


@pytest.mark.asyncio
async def test_every_transition_is_audited_against_the_subject_org(
    session, seeded_world
):
    """LIF-13, and OBS-03's actor-tenant vs target-tenant distinction.

    The row is written against the SUBJECT org so the trail lives with the
    tenant it concerns, and it records the ACTING org separately — without
    that, a platform action on a customer is indistinguishable from that
    customer doing it to themselves.
    """
    org = seeded_world.org_a
    actor_user = seeded_world.user_exec_a

    await lifecycle.suspend(
        session,
        org_id=org.id,
        reason="security incident 4471",
        actor_user_id=actor_user.id,
        actor_org_id=seeded_world.org_b.id,
    )

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == org.id)
            .where(AuditLog.action == "org.suspended")
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
    ).scalar_one()

    assert row.entity_type == "organizations"
    assert row.entity_id == org.id
    assert row.user_id == actor_user.id
    assert row.context["previous_status"] == "active"
    assert row.context["reason"] == "security incident 4471"
    assert row.context["actor_org_id"] == str(seeded_world.org_b.id)


# ------------------------------------------------- the part that must be real


@pytest.mark.asyncio
async def test_a_suspended_org_is_refused_at_the_trust_boundary(
    session, seeded_world, actor_for
):
    """THE test. Everything else is bookkeeping if this does not hold.

    `get_current_actor` is the single place an actor is built from a token, and
    54 of 59 routers depend on it — so a refusal here is a refusal on every
    authenticated route at once. This drives that function directly with a real
    token rather than asserting the column moved.
    """
    from fastapi import Request

    from src.core.deps import get_current_actor
    from src.core.security import encode_access_token

    org = seeded_world.org_a
    user = seeded_world.user_exec_a
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=False,
    )

    def _request() -> Request:
        return Request({"type": "http", "headers": [], "method": "GET", "path": "/"})

    # Active: the actor resolves.
    tenant_state.clear_cache()
    await tenant_state.clear_org_state(org.id)
    actor = await get_current_actor(_request(), session, authorization=f"Bearer {token}")
    assert actor.org_id == org.id

    # Suspended: the SAME, still-unexpired token is refused.
    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    tenant_state.clear_cache()
    with pytest.raises(Unauthorized):
        await get_current_actor(_request(), session, authorization=f"Bearer {token}")

    # Reinstated: it works again, without the user signing in anew.
    await lifecycle.reinstate(
        session, org_id=org.id, reason="settled", actor_user_id=None
    )
    tenant_state.clear_cache()
    actor = await get_current_actor(_request(), session, authorization=f"Bearer {token}")
    assert actor.org_id == org.id


@pytest.mark.asyncio
async def test_the_refusal_does_not_say_which_tenant_or_why(
    session, seeded_world
):
    """IAM-14: the message must not distinguish "tenant suspended" from
    "account disabled". Telling those apart hands an unauthenticated caller a
    way to enumerate which organizations exist and in what state. The reason
    goes to the log; the caller gets one sentence."""
    from fastapi import Request

    from src.core.deps import get_current_actor
    from src.core.security import encode_access_token

    org = seeded_world.org_a
    user = seeded_world.user_exec_a
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=False,
    )
    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    tenant_state.clear_cache()

    with pytest.raises(Unauthorized) as exc:
        await get_current_actor(
            Request({"type": "http", "headers": [], "method": "GET", "path": "/"}),
            session,
            authorization=f"Bearer {token}",
        )
    message = str(exc.value).lower()
    for leak in ("suspend", "archiv", "org", "tenant", "disabled", "non-payment"):
        assert leak not in message, f"the refusal leaks {leak!r}: {message}"


@pytest.mark.asyncio
async def test_a_suspended_org_is_dropped_from_the_job_fleet(session, seeded_world):
    """LIF-05 applies to background work, not only to the login screen.

    A suspended tenant that still gets nightly snapshots, digests and AI
    reviews is not suspended; it is merely logged out.
    """
    from src.services.system_actor import active_org_ids, suspended_org_count

    org = seeded_world.org_a
    assert org.id in await active_org_ids(session)

    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    await session.flush()

    assert org.id not in await active_org_ids(session)
    assert await suspended_org_count(session) >= 1


@pytest.mark.asyncio
async def test_the_platform_org_is_dropped_from_the_job_fleet(session, seeded_world):
    """The vendor's own org is not a tenant to be swept.

    It holds no business data by design, and it can never have a system actor:
    its users are `platform_admin`, deliberately NOT `super_admin` so nobody
    can promote their way into the control plane (IAM-04), while
    `system_actor_for_org` looks for delivery_pmo_system / org_admin /
    super_admin.

    So before this, all fifteen fleet loops found it, failed to build a
    principal, and called `report_missing_actor` — an ERROR line AND an audit
    row, every pass, roughly 2,880 rows a day in dev, describing a condition
    that is correct and cannot be fixed. The next genuine worker error would
    have been lost in it. An unactionable alarm repeated forever is not
    monitoring; it is the reason people stop reading the log.
    """
    from sqlalchemy import select

    from src.models.organization import Organization
    from src.services.system_actor import active_org_ids

    platform_ids = list(
        (
            await session.execute(
                select(Organization.id).where(Organization.is_platform.is_(True))
            )
        ).scalars().all()
    )
    if not platform_ids:
        pytest.skip("no platform org in this database")

    swept = await active_org_ids(session)
    for pid in platform_ids:
        assert pid not in swept, "the fleet is still sweeping the platform org"

    # The guard that stops this passing vacuously: ordinary tenants are still
    # swept, so a filter that dropped everybody would fail here.
    assert seeded_world.org_a.id in swept


@pytest.mark.asyncio
async def test_a_suspended_org_refuses_inbound_webhooks(session, seeded_world):
    """The widest door, and the one most easily forgotten.

    Webhook routes are unauthenticated, run under a system actor with
    leadership scope, and create leads, record revenue actuals and close deals.
    Enforcing status only on the login screen would leave every one of them
    open on a suspended tenant. The refusal is shaped exactly like an unknown
    slug so a caller cannot probe which tenants exist.
    """
    from src.routers.webhooks import _system_actor_for_org_slug

    org = seeded_world.org_a
    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    await session.flush()

    with pytest.raises(NotFound) as exc:
        await _system_actor_for_org_slug(session, org.slug)
    assert "unknown org_slug" in str(exc.value).lower()


# ------------------------------------------------------------ store-enforced


@pytest.mark.asyncio
async def test_only_one_org_can_hold_platform_authority(session, seeded_world):
    """`is_platform` is what separates the vendor from its customers.

    If two orgs could hold it, a customer's own `super_admin` would reach the
    platform control plane (IAM-04) — so this is enforced by a unique index,
    not by review.
    """
    import sqlalchemy.exc

    # A platform org already exists — migration 0079 backfilled the flag onto
    # the vendor's own org. That is the realistic state, and it makes this the
    # honest test: a SECOND org claiming platform authority must be refused by
    # the store, not merely discouraged by review.
    holder = (
        await session.execute(
            select(Organization.slug).where(Organization.is_platform.is_(True))
        )
    ).scalar_one_or_none()
    assert holder is not None, "no platform org exists — migration 0079 did not backfill"

    # Inside a SAVEPOINT: the flush must fail, and the failure must not tear
    # down the fixture's outer transaction (which the test session runs in).
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            seeded_world.org_a.is_platform = True
            await session.flush()


@pytest.mark.asyncio
async def test_the_store_rejects_an_invalid_status(session, seeded_world):
    """A typo'd status that reached the database would lock a tenant out
    silently, because every gate tests for exactly "active"."""
    import sqlalchemy.exc

    org = (
        await session.execute(
            select(Organization).where(Organization.id == seeded_world.org_a.id)
        )
    ).scalar_one()
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            org.status = "deleted"
            await session.flush()
