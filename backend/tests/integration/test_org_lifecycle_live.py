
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
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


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
    with pytest.raises(Validation):
        await lifecycle.suspend(
            session, org_id=seeded_world.org_a.id, reason="   ", actor_user_id=None
        )


@pytest.mark.asyncio
async def test_illegal_transitions_are_refused(session, seeded_world):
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


@pytest.mark.asyncio
async def test_every_transition_is_audited_against_the_subject_org(
    session, seeded_world
):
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


@pytest.mark.asyncio
async def test_a_suspended_org_is_refused_at_the_trust_boundary(
    session, seeded_world, actor_for
):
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

    tenant_state.clear_cache()
    await tenant_state.clear_org_state(org.id)
    actor = await get_current_actor(_request(), session, authorization=f"Bearer {token}")
    assert actor.org_id == org.id

    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    tenant_state.clear_cache()
    with pytest.raises(Unauthorized):
        await get_current_actor(_request(), session, authorization=f"Bearer {token}")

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

    assert seeded_world.org_a.id in swept


@pytest.mark.asyncio
async def test_a_suspended_org_refuses_inbound_webhooks(session, seeded_world):
    from src.routers.webhooks import _system_actor_for_org_slug

    org = seeded_world.org_a
    await lifecycle.suspend(
        session, org_id=org.id, reason="non-payment", actor_user_id=None
    )
    await session.flush()

    with pytest.raises(NotFound) as exc:
        await _system_actor_for_org_slug(session, org.slug)
    assert "unknown org_slug" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_only_one_org_can_hold_platform_authority(session, seeded_world):
    import sqlalchemy.exc

    holder = (
        await session.execute(
            select(Organization.slug).where(Organization.is_platform.is_(True))
        )
    ).scalar_one_or_none()
    assert holder is not None, "no platform org exists — migration 0079 did not backfill"

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            seeded_world.org_a.is_platform = True
            await session.flush()


@pytest.mark.asyncio
async def test_the_store_rejects_an_invalid_status(session, seeded_world):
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
