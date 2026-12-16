"""Primary-contact FK integrity — a contact FK must point at the entity's
OWN account, not merely the same org.

A primary contact from the wrong account corrupts the buying committee,
relationship intelligence, and send-recipient logic downstream. The shared
guard (`assert_contact_on_account`, services/base.py) keeps F-06 semantics:
cross-org → 404-shaped NotFound (existence never confirmed); in-org but
wrong-account → Validation.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.schemas.account import AccountCreate, AccountUpdate
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="FK", code=f"FK-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _contact_on(session, org_id, account_id):
    c = Contact(
        org_id=org_id, account_id=account_id, first_name="Wrong",
        last_name="Account", email=f"wa-{uuid.uuid4().hex[:6]}@x.test",
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_opportunity_create_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    # In-org contact, but on account_a2 — not the deal's account_a1.
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)

    with pytest.raises(Validation):
        await OpportunityService(session, actor_for(w.user_exec_a)).create(
            name="Wrong-Contact",
            account_id=w.account_a1.id,
            primary_contact_id=stray.id,
            service_offering_id=offering.id,
            region_id=w.region_a1.id,
            tcv_currency="USD",
        )


@pytest.mark.asyncio
async def test_opportunity_update_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"FK-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
    )
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)
    with pytest.raises(Validation):
        await OpportunityService(session, actor_for(w.user_rep_a1)).update_details(
            opp.id, primary_contact_id=stray.id, primary_contact_id_set=True
        )

    # A contact on the deal's own account is accepted.
    ok = await _contact_on(session, w.org_a.id, w.account_a1.id)
    updated = await OpportunityService(session, actor_for(w.user_rep_a1)).update_details(
        opp.id, primary_contact_id=ok.id, primary_contact_id_set=True
    )
    assert updated.primary_contact_id == ok.id


@pytest.mark.asyncio
async def test_account_update_rejects_contact_of_other_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(name=f"FK-Acct {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    stray = await _contact_on(session, w.org_a.id, w.account_a1.id)
    with pytest.raises(Validation):
        await svc.update(acct.id, AccountUpdate(primary_contact_id=stray.id))


@pytest.mark.asyncio
async def test_account_create_rejects_primary_contact(session, seeded_world, actor_for):
    """A brand-new account cannot have a primary contact — no contact can
    belong to an account that doesn't exist yet."""
    w = seeded_world
    stray = await _contact_on(session, w.org_a.id, w.account_a1.id)
    with pytest.raises(Validation):
        await AccountService(session, actor_for(w.user_rep_a1)).create(
            AccountCreate(
                name=f"New {uuid.uuid4().hex[:6]}",
                region_id=w.region_a1.id,
                primary_contact_id=stray.id,
            )
        )


@pytest.mark.asyncio
async def test_lead_contact_guards(session, seeded_world, actor_for):
    """Leads get the contact guard: an existing-account lead takes only
    contacts of THAT account.

    The second half of this test used to assert that a no-account lead takes no
    contact AT ALL. The org overruled that on 2026-09-09 ("in leads, if a lead
    has a primary contact also, allow it with a blank account") — a Dynamics
    lead may name a Parent Contact and no Parent Account, and refusing it threw
    away the field that says who to call. So a company-less lead may now carry
    a contact, and what is still checked there is tenancy.

    The half that matters is untouched and asserted first: WITH an account, a
    contact from a different one is refused. Its own tombstone lives in
    `test_lead_contact_without_account_live.py`.
    """
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource

    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_rep_a1))
    stray = await _contact_on(session, w.org_a.id, w.account_a2.id)
    ok = await _contact_on(session, w.org_a.id, w.account_a1.id)

    # Existing-account lead + contact of another account → refused.
    with pytest.raises(Validation):
        await svc.create(
            subject="Bad contact",
            source_channel=channel,
            region_id=w.region_a1.id,
            account_id=w.account_a1.id,
            primary_contact_id=stray.id,
        )

    # Net-new-company lead (no account) + a contact → ALLOWED since
    # 2026-09-09. There is no account to check the contact against, so the
    # guard narrows to what can still be verified: the contact is in this org.
    company_less = await svc.create(
        subject="No account",
        source_channel=channel,
        region_id=w.region_a1.id,
        company_name="Fresh Co",
        primary_contact_id=ok.id,
    )
    assert company_less.account_id is None
    assert company_less.primary_contact_id == ok.id

    # Happy path: existing-account lead with its own account's contact.
    lead = await svc.create(
        subject="Good contact",
        source_channel=channel,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        primary_contact_id=ok.id,
    )
    assert lead.primary_contact_id == ok.id

    # Update path — same guard.
    with pytest.raises(Validation):
        await svc.update(lead.id, primary_contact_id=stray.id)
