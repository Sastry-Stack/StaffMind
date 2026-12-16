"""The platform control plane, and the boundary that makes it safe.

The single most important test in this file is
`test_a_customer_super_admin_cannot_reach_the_platform`. Everything else here
is a feature; that one is the reason the feature is not a vulnerability.

`super_admin` is an ordinary value in the `UserRole` enum on an ordinary row in
`users`, inside some organization. An AppsTek `org_admin` promoting an AppsTek
colleague to `super_admin` is a legitimate thing for a customer to do with
their own directory. If these routes checked the role alone, that promotion
would hand a customer the control plane for every other customer.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from src.core import tenant_state
from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.core.platform_deps import require_platform_admin
from src.models.organization import Organization
from src.routers import platform_orgs as api
from src.schemas.platform_orgs import (
    PlatformOrgCreate,
    PlatformOrgStatusChange,
    PlatformOrgUpdate,
)
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clear_state_cache():
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


def _customer_super_admin(seeded_world) -> ActorContext:
    """A super_admin inside a CUSTOMER tenant — the principal this boundary
    exists to refuse.

    This is now refused for TWO independent reasons, and that is the point of
    Phase 5b: the role is wrong (platform authority is `platform_admin`, which
    no tenant path can grant), AND the org is wrong (not the platform org).
    Either alone would do; both means a single mistake cannot open the door."""
    return ActorContext(
        org_id=seeded_world.org_b.id,
        user_id=uuid.uuid4(),
        role="super_admin",
        region_id=seeded_world.region_b1.id,
        is_restricted_partner=False,
    )


def _actor(user, role: str) -> ActorContext:
    return ActorContext(
        org_id=user.org_id,
        user_id=user.id,
        role=role,
        region_id=user.region_id,
        is_restricted_partner=False,
    )


async def _make_platform(session, org) -> None:
    """Move platform authority onto `org`. The unique index allows one holder,
    so the incumbent must be released first."""
    await session.execute(
        update(Organization).where(Organization.is_platform.is_(True)).values(is_platform=False)
    )
    await session.flush()
    org.is_platform = True
    await session.flush()


@pytest.fixture
async def platform_actor(session, seeded_world):
    """A real platform operator: the `platform_admin` role, in the org that
    carries `is_platform`. Both halves are required."""
    await _make_platform(session, seeded_world.org_a)
    return _actor(seeded_world.user_exec_a, "platform_admin")


# ----------------------------------------------------------- THE boundary


@pytest.mark.asyncio
async def test_a_customer_super_admin_cannot_reach_the_platform(
    session, seeded_world, platform_actor
):
    """The test this whole module exists for (IAM-04).

    Org B is a customer. Its own super_admin holds the highest role available
    inside its tenant — and must still be refused, because platform authority
    is the role AND membership of the platform org, not the role alone.
    """
    with pytest.raises(PermissionDenied):
        await require_platform_admin(_customer_super_admin(seeded_world), session)


@pytest.mark.asyncio
async def test_lesser_roles_are_refused_even_inside_the_platform_org(
    session, seeded_world, platform_actor
):
    """Being in the right org is necessary, not sufficient.

    `super_admin` is in this list deliberately. It used to BE the platform
    role; now it is an ordinary tenant role that happens to be the highest one,
    and it must not reach the control plane even from inside the platform org.
    """
    for role in ("super_admin", "org_admin", "exec", "sales_manager", "sales_rep"):
        with pytest.raises(PermissionDenied):
            await require_platform_admin(
                _actor(seeded_world.user_exec_a, role), session
            )


@pytest.mark.asyncio
async def test_the_refusal_does_not_reveal_that_a_platform_org_exists(
    session, seeded_world, platform_actor
):
    """A customer probing these routes learns only that they may not use them.

    If the message named `is_platform`, or said "you are not the platform
    organization", it would confirm the concept exists and hint at what to
    attack. The two refusal paths — wrong role, wrong org — are deliberately
    identical.
    """
    with pytest.raises(PermissionDenied) as wrong_org:
        await require_platform_admin(_customer_super_admin(seeded_world), session)
    with pytest.raises(PermissionDenied) as wrong_role:
        await require_platform_admin(
            _actor(seeded_world.user_exec_a, "sales_rep"), session
        )

    for exc in (wrong_org, wrong_role):
        message = str(exc.value).lower()
        for leak in ("platform", "is_platform", "vendor", "tenant"):
            assert leak not in message, f"refusal leaks {leak!r}: {message}"


@pytest.mark.asyncio
async def test_the_platform_actor_is_admitted(session, seeded_world, platform_actor):
    actor = await require_platform_admin(platform_actor, session)
    assert actor.org_id == seeded_world.org_a.id


# ------------------------------------------------------------- creating orgs


@pytest.mark.asyncio
async def test_create_org_returns_a_live_tenant(session, platform_actor):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    body = PlatformOrgCreate(
        slug=slug, name="Acme Ltd", domain="acme.test",
        admin_email=f"admin@{slug}.test", admin_first_name="Ada",
        admin_last_name="Lovelace",
    )
    summary = await api.create_org(platform_actor, session, body)

    assert summary.slug == slug
    assert summary.status == "active"
    assert summary.is_platform is False
    assert summary.counts.users == 1
    assert summary.counts.accounts == 0


@pytest.mark.asyncio
async def test_create_org_refuses_a_reserved_slug_with_a_usable_message(
    session, platform_actor
):
    """A 500 from a database constraint tells an operator nothing. LIF-03
    failures must say which rule was broken."""
    body = PlatformOrgCreate(
        slug="platform", name="Impostor", admin_email="a@b.test",
    )
    with pytest.raises(Validation) as exc:
        await api.create_org(platform_actor, session, body)
    assert "reserved" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_creating_the_same_slug_twice_is_not_an_error(session, platform_actor):
    """LIF-02. An operator who retries after a timeout must not be punished."""
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    body = PlatformOrgCreate(slug=slug, name="Acme", admin_email=f"a@{slug}.test")

    first = await api.create_org(platform_actor, session, body)
    second = await api.create_org(platform_actor, session, body)
    assert first.id == second.id


# ------------------------------------------------------------- what it shows


@pytest.mark.asyncio
async def test_the_summary_carries_counts_and_no_tenant_content(
    session, seeded_world, platform_actor
):
    """ADM-02, expressed as a shape rather than a promise.

    The summary may say how many accounts a tenant has. It may not say what any
    of them is called. This test reads the serialised payload and asserts no
    business record's NAME appears anywhere in it — so a future "just add the
    top five accounts for context" has to break a test rather than slip past a
    reviewer.
    """
    summary = await api.get_org(platform_actor, session, seeded_world.org_a.id)
    payload = summary.model_dump_json().lower()

    assert summary.counts.accounts >= 0
    assert seeded_world.account_a1.name.lower() not in payload


@pytest.mark.asyncio
async def test_members_shows_who_is_enrolled_and_their_role(
    session, seeded_world, platform_actor
):
    """The question you actually asked: who is in which org, and as what."""
    members = await api.list_org_members(
        platform_actor, session, seeded_world.org_a.id
    )
    assert members.total >= 1
    roles = {m.role for m in members.items}
    assert roles, "no members returned"
    for m in members.items:
        assert m.email
        assert isinstance(m.is_active, bool)


@pytest.mark.asyncio
async def test_listing_is_server_paginated(session, platform_actor):
    """Rule 10 — server pagination always, never a client-side row cap."""
    page = await api.list_orgs(platform_actor, session, limit=1, offset=0)
    assert len(page.items) <= 1
    assert page.limit == 1
    assert page.total >= 1


# ------------------------------------------------------------- transitions


@pytest.mark.asyncio
async def test_suspend_and_reinstate_through_the_api(
    session, seeded_world, platform_actor
):
    target = seeded_world.org_b

    suspended = await api.suspend_org(
        platform_actor, session, target.id,
        PlatformOrgStatusChange(reason="non-payment"),
    )
    assert suspended.status == "suspended"
    assert suspended.status_reason == "non-payment"

    live = await api.reinstate_org(
        platform_actor, session, target.id,
        PlatformOrgStatusChange(reason="settled"),
    )
    assert live.status == "active"


@pytest.mark.asyncio
async def test_the_platform_org_cannot_suspend_itself(
    session, seeded_world, platform_actor
):
    """There is no recovery path from the other side of this.

    Suspending the platform org locks out the only principal able to reinstate
    anything — including itself. A confirmation dialog is not enough; the
    operation has to be impossible.
    """
    with pytest.raises(Conflict) as exc:
        await api.suspend_org(
            platform_actor, session, seeded_world.org_a.id,
            PlatformOrgStatusChange(reason="oops"),
        )
    assert "lock out" in str(exc.value).lower()

    with pytest.raises(Conflict):
        await api.archive_org(
            platform_actor, session, seeded_world.org_a.id,
            PlatformOrgStatusChange(reason="oops"),
        )


@pytest.mark.asyncio
async def test_unknown_org_is_not_found(session, platform_actor):
    with pytest.raises(NotFound):
        await api.get_org(platform_actor, session, uuid.uuid4())


# ------------------------------------------------------------- what it can't


@pytest.mark.asyncio
async def test_the_update_body_cannot_carry_slug_id_or_status(
    session, seeded_world, platform_actor
):
    """TEN-01: the id is immutable and the alias is treated the same way.

    Both are quoted in webhook payloads, support tickets and the customer's own
    integrations — an editable alias breaks things nobody is watching. Pydantic
    ignores unknown keys, so this asserts the FIELD SET rather than trusting
    that a caller will not try.
    """
    fields = set(PlatformOrgUpdate.model_fields)
    for forbidden in ("slug", "id", "status", "is_platform"):
        assert forbidden not in fields, (
            f"{forbidden!r} is settable through the update body — it must not be"
        )

    org = seeded_world.org_b
    before_slug = org.slug
    await api.update_org(
        platform_actor, session, org.id, PlatformOrgUpdate(name="Renamed Ltd")
    )
    assert org.name == "Renamed Ltd"
    assert org.slug == before_slug


@pytest.mark.asyncio
async def test_a_status_change_requires_a_reason(session, seeded_world, platform_actor):
    """ADM-07. Enforced by the schema, so it cannot be omitted by a caller
    that simply does not send the field."""
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        PlatformOrgStatusChange()
    with pytest.raises(pydantic.ValidationError):
        PlatformOrgStatusChange(reason="")


@pytest.mark.asyncio
async def test_every_platform_route_requires_platform_authority() -> None:
    """A structural sweep, because the risk here is a route added later.

    Adding an endpoint to this router and forgetting the dependency would
    expose the control plane to any authenticated caller. This walks the app's
    real route table rather than reading the source.
    """
    from src.main import create_app

    app = create_app()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1/platform/"):
            continue
        names = set()
        stack = [getattr(route, "dependant", None)]
        while stack:
            node = stack.pop()
            if node is None:
                continue
            call = getattr(node, "call", None)
            if call is not None:
                names.add(getattr(call, "__name__", ""))
            stack.extend(getattr(node, "dependencies", []) or [])
        assert "require_platform_admin" in names, (
            f"{path} does not require platform authority; found {sorted(n for n in names if n)}"
        )
