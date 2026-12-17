
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text

from src.models.org_email_domain import OrgEmailDomain
from src.models.organization import Organization
from src.models.user import ApprovalStatus, User, UserRole
from src.services import tenant_resolution as tr

pytestmark = pytest.mark.integration


async def _claim(session, org, domain: str) -> OrgEmailDomain:
    row = OrgEmailDomain(org_id=org.id, domain=domain.lower(), is_verified=True)
    session.add(row)
    await session.flush()
    return row


async def _user(session, org, email: str, **over) -> User:
    from tests.integration.conftest import ensure_region

    region_id = over.pop("region_id", None) or await ensure_region(
        session, org.id, code="IDS", name="Identity Scoping"
    )
    u = User(
        org_id=org.id, email=email.lower(), first_name="T", last_name="User",
        role=over.pop("role", UserRole.SALES_REP), region_id=region_id,
        is_active=over.pop("is_active", True), is_locked=False,
        is_restricted_partner=False,
        approval_status=over.pop("approval_status", ApprovalStatus.APPROVED.value),
        **over,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_a_domain_resolves_to_its_own_org(session, seeded_world):
    await _claim(session, seeded_world.org_a, "acme-a.test")
    await _claim(session, seeded_world.org_b, "globex-b.test")

    a = await tr.resolve_org_by_email_domain(session, "someone@acme-a.test")
    b = await tr.resolve_org_by_email_domain(session, "someone@globex-b.test")

    assert a is not None and a.id == seeded_world.org_a.id
    assert b is not None and b.id == seeded_world.org_b.id


@pytest.mark.asyncio
async def test_an_unclaimed_domain_resolves_to_nothing(session):
    assert await tr.resolve_org_by_email_domain(session, "nobody@unclaimed.test") is None


@pytest.mark.asyncio
async def test_a_suspended_tenant_resolves_to_nothing(session, seeded_world):
    await _claim(session, seeded_world.org_a, "paused.test")
    seeded_world.org_a.status = "suspended"
    await session.flush()

    assert await tr.resolve_org_by_email_domain(session, "x@paused.test") is None


@pytest.mark.asyncio
async def test_a_domain_cannot_belong_to_two_orgs(session, seeded_world):
    import sqlalchemy.exc

    await _claim(session, seeded_world.org_a, "contested.test")
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            await _claim(session, seeded_world.org_b, "contested.test")


@pytest.mark.asyncio
async def test_one_address_in_two_orgs_resolves_by_domain_not_sort_order(
    session, seeded_world
):
    await _claim(session, seeded_world.org_a, "first-co.test")
    await _claim(session, seeded_world.org_b, "second-co.test")
    ua = await _user(session, seeded_world.org_a, "chris@first-co.test")
    ub = await _user(session, seeded_world.org_b, "chris@second-co.test")

    org_a, found_a = await tr.resolve_user_for_local_login(session, "chris@first-co.test")
    org_b, found_b = await tr.resolve_user_for_local_login(session, "chris@second-co.test")

    assert found_a is not None and found_a.id == ua.id
    assert found_b is not None and found_b.id == ub.id
    assert org_a.id != org_b.id


@pytest.mark.asyncio
async def test_a_user_is_never_found_outside_their_org(session, seeded_world):
    await _claim(session, seeded_world.org_a, "only-a.test")
    await _user(session, seeded_world.org_a, "solo@only-a.test")

    assert await tr.resolve_user_in_org(
        session, org_id=seeded_world.org_b.id, email="solo@only-a.test"
    ) is None
    assert await tr.resolve_user_in_org(
        session, org_id=seeded_world.org_a.id, email="solo@only-a.test"
    ) is not None


@pytest.mark.asyncio
async def test_a_username_is_only_taken_within_its_own_org(session, seeded_world):
    await _user(session, seeded_world.org_a, "u1@only-a2.test", username="chrisp")

    assert await tr.username_taken_in_org(
        session, org_id=seeded_world.org_a.id, username="chrisp"
    ) is True
    assert await tr.username_taken_in_org(
        session, org_id=seeded_world.org_b.id, username="chrisp"
    ) is False


@pytest.mark.asyncio
async def test_the_same_entra_identity_may_exist_in_two_orgs(session, seeded_world):
    oid = f"oid-{uuid.uuid4().hex[:12]}"
    await _user(session, seeded_world.org_a, "dual-a@x.test", entra_object_id=oid)
    await _user(session, seeded_world.org_b, "dual-b@x.test", entra_object_id=oid)

    rows = (
        await session.execute(select(User).where(User.entra_object_id == oid))
    ).scalars().all()
    assert len(rows) == 2
    assert {r.org_id for r in rows} == {seeded_world.org_a.id, seeded_world.org_b.id}


@pytest.mark.asyncio
async def test_one_entra_identity_twice_in_the_SAME_org_is_refused(
    session, seeded_world
):
    import sqlalchemy.exc

    oid = f"oid-{uuid.uuid4().hex[:12]}"
    await _user(session, seeded_world.org_a, "one@same.test", entra_object_id=oid)
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            await _user(session, seeded_world.org_a, "two@same.test", entra_object_id=oid)


@pytest.mark.asyncio
async def test_the_global_unique_index_is_actually_gone(session):
    names = set(
        (
            await session.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE tablename='users' AND indexdef ILIKE '%entra_object_id%'"
                )
            )
        ).scalars().all()
    )
    assert "uq_users_org_entra_object_id" in names, "the composite index is missing"
    for stale in ("uq_users_entra_object_id", "users_entra_object_id_key"):
        assert stale not in names, (
            f"{stale} still exists — a GLOBAL unique index on entra_object_id "
            "means a person cannot exist in two tenants (C-7 is not closed)"
        )


def test_the_pinacca_domain_allow_list_is_gone() -> None:
    import src.schemas.users as schemas

    assert not hasattr(schemas, "_ALLOWED_EMAIL_DOMAINS")
    assert not hasattr(schemas, "_validate_pinacca_domain")
    assert hasattr(schemas, "_normalize_email"), "normalisation was dropped too"

    assert schemas._normalize_email("  Someone@AppsTekCorp.com ") == "someone@appstekcorp.com"
    for bad in ("nope", "no-at-sign.test", "a@b"):
        with pytest.raises(ValueError):
            schemas._normalize_email(bad)
