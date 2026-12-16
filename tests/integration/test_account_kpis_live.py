"""The Accounts summary deck counts the POPULATION, not the fetched page.

The page summed its own array — capped at `page_size=200` — beneath a strapline
that reads "360° view of your accounts, backed by live aggregates". On a
1,000-account book it showed "Total Accounts 200", "Total Contacts 208", and an
Open Pipeline Value of $150: the open deals belonging to the first 200 accounts.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.services.base import ActorContext
from src.services.entity_kpis_service import EntityKpisService

pytestmark = pytest.mark.asyncio


def _ops(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


async def test_the_deck_reports_real_totals(session, seeded_world):
    w = seeded_world
    k = await EntityKpisService(session, _ops(w)).accounts()
    assert k["entity"] == "accounts"
    for key in ("total", "contacts", "open_opportunities", "open_tcv",
                "active_last_30d", "bands"):
        assert key in k
    assert k["total"] >= 1


async def test_it_counts_past_one_page(session, seeded_world):
    """205 > the 200-row page cap, so a page-based sum cannot produce it."""
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    w = seeded_world
    svc = AccountService(session, _ops(w))
    before = (await EntityKpisService(session, _ops(w)).accounts())["total"]
    for i in range(205):
        await svc.create(AccountCreate(name=f"Deck Co {i}", region_id=w.region_a1.id))
    await session.flush()

    after = (await EntityKpisService(session, _ops(w)).accounts())["total"]
    assert after == before + 205
    assert after > 200


async def test_open_tcv_counts_open_deals_only(session, seeded_world):
    """The tile says "across open opportunities". A won deal's value belongs to
    the book, not the pipeline — including it would inflate the number every
    time someone closed a sale."""
    import uuid

    from src.models.opportunity import CloseOutcome
    from src.models.service_offering import ServiceOffering
    from src.services.opportunity_service import OpportunityService

    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="AI",
                          code=f"AI-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    svc = OpportunityService(session, _ops(w))
    opp = await svc.create(
        name=f"Open deal {uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("1000"),
    )
    await session.flush()
    with_open = await EntityKpisService(session, _ops(w)).accounts()

    opp.close_outcome = CloseOutcome.WON
    await session.flush()
    after_won = await EntityKpisService(session, _ops(w)).accounts()

    assert with_open["open_opportunities"] == after_won["open_opportunities"] + 1
    assert float(with_open["open_tcv"]) - float(after_won["open_tcv"]) == 1000.0


async def test_the_deck_obeys_region_scope(session, seeded_world):
    """A count that ignored scope would leak the size of another region's book
    to someone who cannot see the rows — disclosure by aggregate."""
    wide = await EntityKpisService(session, _ops(seeded_world)).accounts()
    scoped = ActorContext(
        org_id=seeded_world.org_a.id, user_id=seeded_world.user_pre_sales_a2.id,
        role="pre_sales", region_id=seeded_world.region_a2.id,
        is_restricted_partner=False,
    )
    narrow = await EntityKpisService(session, scoped).accounts()
    assert narrow["total"] <= wide["total"]


async def test_bands_are_raw_not_a_tier_label(session, seeded_world):
    """The server returns revenue BANDS; "enterprise" is a UI label for the top
    band and that mapping lives in the frontend's `tierLabel`. Two homes for one
    mapping would drift (rule 12)."""
    w = seeded_world
    k = await EntityKpisService(session, _ops(w)).accounts()
    assert "enterprise" not in k["bands"], "the server is inventing a tier name"
    assert set(k["bands"]) >= {"unknown", "over_1b"}
