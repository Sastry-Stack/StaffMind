
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, NotFound, Validation
from src.models.audit_log import AuditLog
from src.models.org_email_domain import OrgEmailDomain
from src.models.user import ApprovalStatus, User
from src.routers.platform_orgs import (
    _normalise_domain,
    claim_org_domain,
    list_org_domains,
    release_org_domain,
)
from src.schemas.platform_orgs import PlatformOrgDomainCreate
from src.services.base import ActorContext
from src.services.tenant_resolution import (
    resolve_org_by_email_domain,
    resolve_user_for_local_login,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def platform_actor(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="super_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


def _dom() -> str:
    return f"uat{uuid.uuid4().hex[:10]}.example"


async def _claim(session, actor, org_id, domain, *, primary=False):
    return await claim_org_domain(
        actor=actor, session=session, org_id=org_id,
        body=PlatformOrgDomainCreate(domain=domain, is_primary=primary),
    )


@pytest.mark.asyncio
async def test_claiming_a_domain_lets_its_people_sign_in(
    session, seeded_world, platform_actor
):
    w = seeded_world
    domain = _dom()
    email = f"karthik.{uuid.uuid4().hex[:6]}@{domain}"

    session.add(User(
        org_id=w.org_a.id, email=email, username=email.split("@")[0],
        first_name="Karthik", last_name="K", role="sales_rep",
        region_id=w.region_a1.id, is_active=True,
        approval_status=ApprovalStatus.APPROVED.value,
    ))
    await session.flush()

    org_before, user_before = await resolve_user_for_local_login(session, email)
    assert org_before is None and user_before is None, (
        "precondition: an unclaimed domain must resolve to nothing"
    )

    await _claim(session, platform_actor, w.org_a.id, domain)

    org_after, user_after = await resolve_user_for_local_login(session, email)
    assert org_after is not None and org_after.id == w.org_a.id
    assert user_after is not None and user_after.email == email


@pytest.mark.asyncio
async def test_a_domain_another_org_holds_is_refused_not_moved(
    session, seeded_world, platform_actor
):
    w = seeded_world
    domain = _dom()
    await _claim(session, platform_actor, w.org_a.id, domain)

    with pytest.raises(Conflict):
        await _claim(session, platform_actor, w.org_b.id, domain)

    org = await resolve_org_by_email_domain(session, f"someone@{domain}")
    assert org is not None and org.id == w.org_a.id


@pytest.mark.asyncio
async def test_the_last_domain_cannot_be_released(
    session, seeded_world, platform_actor
):
    w = seeded_world
    for row in (await session.execute(
        select(OrgEmailDomain).where(OrgEmailDomain.org_id == w.org_a.id)
    )).scalars().all():
        await session.delete(row)
    await session.flush()

    only = await _claim(session, platform_actor, w.org_a.id, _dom(), primary=True)

    with pytest.raises(Conflict):
        await release_org_domain(
            actor=platform_actor, session=session,
            org_id=w.org_a.id, domain_id=only.id,
        )

    second = await _claim(session, platform_actor, w.org_a.id, _dom())
    await release_org_domain(
        actor=platform_actor, session=session,
        org_id=w.org_a.id, domain_id=only.id,
    )
    left = (await session.execute(
        select(OrgEmailDomain.id).where(OrgEmailDomain.org_id == w.org_a.id)
    )).scalars().all()
    assert left == [second.id]


@pytest.mark.asyncio
async def test_a_release_cannot_reach_another_orgs_domain(
    session, seeded_world, platform_actor
):
    w = seeded_world
    theirs = await _claim(session, platform_actor, w.org_b.id, _dom(), primary=True)
    await _claim(session, platform_actor, w.org_b.id, _dom())

    with pytest.raises(NotFound):
        await release_org_domain(
            actor=platform_actor, session=session,
            org_id=w.org_a.id, domain_id=theirs.id,
        )


@pytest.mark.asyncio
async def test_both_verbs_write_an_audit_row(session, seeded_world, platform_actor):
    w = seeded_world
    domain = _dom()
    await _claim(session, platform_actor, w.org_a.id, domain)
    extra = await _claim(session, platform_actor, w.org_a.id, _dom())
    await release_org_domain(
        actor=platform_actor, session=session,
        org_id=w.org_a.id, domain_id=extra.id,
    )
    await session.flush()

    actions = (await session.execute(
        select(AuditLog.action)
        .where(AuditLog.org_id == w.org_a.id)
        .where(AuditLog.entity_type == "org_email_domains")
    )).scalars().all()
    assert "org.domain_claimed" in actions
    assert "org.domain_released" in actions


@pytest.mark.asyncio
async def test_the_domain_is_normalised_or_refused_never_quietly_repaired(
    session, seeded_world, platform_actor
):
    assert _normalise_domain("  @Pinacca.IN ") == "pinacca.in"

    for bad in ("", "pinacca", "no spaces.in here", "@"):
        with pytest.raises(Validation):
            _normalise_domain(bad)


@pytest.mark.asyncio
async def test_the_list_shows_what_login_will_accept(
    session, seeded_world, platform_actor
):
    w = seeded_world
    a, b = _dom(), _dom()
    await _claim(session, platform_actor, w.org_a.id, a, primary=True)
    await _claim(session, platform_actor, w.org_a.id, b)

    listed = await list_org_domains(
        actor=platform_actor, session=session, org_id=w.org_a.id
    )
    names = {d.domain for d in listed.items}
    assert {a, b} <= names
    assert listed.items[0].is_primary is True
