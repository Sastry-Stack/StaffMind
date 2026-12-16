"""Claiming and releasing an organization's email domains.

REPORTED FROM PRODUCTION, 2026-11-17: a real employee was created with a
`@pinacca.in` address and could not sign in. The account was perfect. The
address's domain was not in `org_email_domains`, and that table is the only
signal a local login has — `resolve_org_by_email_domain` turns an address into
a tenant through it and nothing else — so the lookup failed before anything
ever read the user row. The message said "Invalid email or password", which is
deliberate (IAM-14: distinguishing the cases would let a stranger enumerate
which companies are customers) and, here, perfectly misleading.

There was no way to fix it. `provision_org_with_admin` claims one domain when a
tenant is created, and nothing could add a second or correct a typo afterwards.
`PATCH /platform/orgs/{id}` accepted a `domain` field that wrote
`Organization.domain` — a column no sign-in path has read since Phase 6 — so it
saved, echoed back in the summary, and changed nothing. That field is gone.

WHY THE PLATFORM AND NOT TENANT SETTINGS. The domain is globally unique, so
claiming one is a cross-tenant act: it removes that domain from every other
organization, and whoever holds it receives every self-registration from it.
That is the vendor's decision, not a customer's, which is the line
`platform_orgs.py` already draws between /org and /platform.

The first test is the one that matters — it proves the claim reaches the thing
login actually reads, rather than asserting a row landed in a table.
"""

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
    """THE reported case, end to end.

    A user on an unclaimed domain cannot be resolved AT ALL — not "wrong
    password", not found. After the claim, the same address resolves to the
    same org and the same user row. Asserted through `resolve_user_for_local_login`,
    the function the login route actually calls, so this cannot pass against a
    row that landed somewhere login does not look.
    """
    w = seeded_world
    domain = _dom()
    email = f"karthik.{uuid.uuid4().hex[:6]}@{domain}"

    # A real, approved, active member of the org — nothing wrong with them.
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
    """Moving a domain would redirect somebody else's sign-ins, so a collision
    is a refusal. Saying nothing would be worse: provisioning may silently skip
    the claim because it runs unattended, but a human asking is owed an answer.
    """
    w = seeded_world
    domain = _dom()
    await _claim(session, platform_actor, w.org_a.id, domain)

    with pytest.raises(Conflict):
        await _claim(session, platform_actor, w.org_b.id, domain)

    # And it still belongs to the first org.
    org = await resolve_org_by_email_domain(session, f"someone@{domain}")
    assert org is not None and org.id == w.org_a.id


@pytest.mark.asyncio
async def test_the_last_domain_cannot_be_released(
    session, seeded_world, platform_actor
):
    """The guard that matters most. An org with no domain resolves from
    nothing: every local login fails AND so does the password reset that might
    have fixed it. There is no way back in from the other side.
    """
    w = seeded_world
    # Clear whatever the fixture world holds, then leave exactly one.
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

    # A SECOND domain makes the first releasable — the rule is "never zero",
    # not "never remove".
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
    """The org id in the path is a scope, not decoration. Without this check a
    platform admin could delete any domain by guessing its id against an org
    they happened to be looking at.
    """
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
    """Rule 8, and the gap this work closes: the PATCH field it replaces wrote
    no audit row at all, so a change to who can sign in left no trace of who
    made it. The release row is written BEFORE the delete, so the trail
    survives the thing it describes.
    """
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
    """Case and a leading `@` are operator shorthand and are fixed silently.
    Anything else is refused: claiming the WRONG domain affects other people's
    sign-ins, so a typo must not be guessed at.
    """
    assert _normalise_domain("  @Pinacca.IN ") == "pinacca.in"

    for bad in ("", "pinacca", "no spaces.in here", "@"):
        with pytest.raises(Validation):
            _normalise_domain(bad)


@pytest.mark.asyncio
async def test_the_list_shows_what_login_will_accept(
    session, seeded_world, platform_actor
):
    """The read side. An operator diagnosing a sign-in needs to see the same
    set the resolver consults, or they are back to guessing."""
    w = seeded_world
    a, b = _dom(), _dom()
    await _claim(session, platform_actor, w.org_a.id, a, primary=True)
    await _claim(session, platform_actor, w.org_a.id, b)

    listed = await list_org_domains(
        actor=platform_actor, session=session, org_id=w.org_a.id
    )
    names = {d.domain for d in listed.items}
    assert {a, b} <= names
    # Primary first, so the address an operator should quote leads.
    assert listed.items[0].is_primary is True
