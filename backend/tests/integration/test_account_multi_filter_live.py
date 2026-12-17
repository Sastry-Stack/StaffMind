
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.models.service_offering import ServiceOffering
from src.services.account_service import AccountService
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def three_accounts(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    made = []
    for _ in range(3):
        from src.schemas.account import AccountCreate

        made.append(await svc.create(AccountCreate(
            name=f"Multi {uuid.uuid4().hex[:8]}", region_id=w.region_a1.id,
        )))
    await session.flush()
    return made


@pytest.mark.asyncio
async def test_accounts_can_be_narrowed_to_specific_ids(
    session, seeded_world, actor_for, three_accounts
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    a, b, _c = three_accounts

    items, total = await svc.list(account_id=[a.id, b.id], limit=50)
    got = {x.id for x in items}

    assert got == {a.id, b.id}, "exactly the two asked for, and nothing else"
    assert total == 2, "the COUNT must agree with the page, or paging lies"


@pytest.mark.asyncio
async def test_a_single_id_still_works(session, seeded_world, actor_for, three_accounts):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    a = three_accounts[0]

    items, total = await svc.list(account_id=[a.id], limit=50)
    assert [x.id for x in items] == [a.id]
    assert total == 1


@pytest.mark.asyncio
async def test_accounts_can_be_narrowed_by_industry(
    session, seeded_world, actor_for
):
    from src.models.industry_type import IndustryType
    from src.schemas.account import AccountCreate

    w = seeded_world
    ind = IndustryType(name=f"Ind {uuid.uuid4().hex[:6]}")
    session.add(ind)
    await session.flush()

    svc = AccountService(session, actor_for(w.user_rep_a1))
    tagged = await svc.create(AccountCreate(
        name=f"Industried {uuid.uuid4().hex[:8]}", region_id=w.region_a1.id,
        industry_type_id=ind.id,
    ))
    await svc.create(AccountCreate(
        name=f"Untagged {uuid.uuid4().hex[:8]}", region_id=w.region_a1.id,
    ))
    await session.flush()

    items, _ = await svc.list(industry_type_id=[ind.id], limit=50)
    assert [x.id for x in items] == [tagged.id]


@pytest.mark.asyncio
async def test_leads_can_be_narrowed_to_several_accounts(
    session, seeded_world, actor_for, three_accounts
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    a, b, c = three_accounts

    made = {}
    for acct in (a, b, c):
        lead = await svc.create(
            subject=f"Multi lead {uuid.uuid4().hex[:8]}",
            account_id=acct.id, region_id=w.region_a1.id,
        )
        made[acct.id] = lead.id
    await session.flush()

    items, total = await svc.list(account_id=[a.id, b.id], limit=50)
    got = {x.id for x in items}

    assert made[a.id] in got and made[b.id] in got
    assert made[c.id] not in got, "the account NOT asked for must not appear"
    assert total == len(items)


@pytest.mark.asyncio
async def test_a_net_new_company_lead_cannot_match_an_account_filter(
    session, seeded_world, actor_for, three_accounts
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    a = three_accounts[0]
    company = f"Netnew {uuid.uuid4().hex[:8]}"

    net_new = await svc.create(
        subject=f"Net new lead {uuid.uuid4().hex[:8]}",
        company_name=company, region_id=w.region_a1.id,
    )
    await session.flush()

    by_id, _ = await svc.list(account_id=[a.id], limit=50)
    assert net_new.id not in {x.id for x in by_id}

    by_text, _ = await svc.list(account_contains=company, limit=50)
    assert net_new.id in {x.id for x in by_text}, (
        "the text filter is what reaches a net-new lead, and must keep doing so"
    )


@pytest.mark.asyncio
async def test_opportunities_already_took_a_list_and_still_do(
    session, seeded_world, actor_for, three_accounts
):
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    a, b, c = three_accounts
    off = ServiceOffering(org_id=w.org_a.id, name="MF", code=f"MF-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    made = {}
    for acct in (a, b, c):
        opp = await svc.create(
            name=f"Multi deal {uuid.uuid4().hex[:8]}", account_id=acct.id,
            service_offering_id=off.id, region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
            probability_pct=10, has_promise=False,
        )
        made[acct.id] = opp.id
    await session.flush()

    items, _ = await svc.list(account_id=[a.id, c.id], limit=50)
    got = {x.id for x in items}
    assert made[a.id] in got and made[c.id] in got
    assert made[b.id] not in got


@pytest.mark.asyncio
async def test_contacts_already_took_a_list_and_still_do(
    session, seeded_world, actor_for, three_accounts
):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    a, b, c = three_accounts

    made = {}
    for acct in (a, b, c):
        contact = await svc.create(
            account_id=acct.id, first_name="Multi",
            last_name=f"C{uuid.uuid4().hex[:6]}",
        )
        made[acct.id] = contact.id
    await session.flush()

    items, _ = await svc.list(account_id=[a.id, b.id], limit=50)
    got = {str(x["id"]) for x in items}
    assert str(made[a.id]) in got and str(made[b.id]) in got
    assert str(made[c.id]) not in got
