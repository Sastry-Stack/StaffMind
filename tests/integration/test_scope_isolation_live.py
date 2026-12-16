"""Live-Postgres integration tests for Iron Rule 4 scope helpers.

Closes Phase-1.5 limit §E.1 ("no live DB integration tests").

AMENDED 2026-08-12: the org removed `sales_rep` and `sales_manager` from
REGION_SCOPED_ROLES, so those roles are CROSS-REGION now. Every test below that
used a rep to demonstrate the region layer now uses `pre_sales`, which is still
scoped — the guarantee being proved is unchanged, only the actor that can prove
it. The rep's new cross-region reach is asserted explicitly rather than left
implied, so a regression in EITHER direction fails.

These tests build a real two-org / multi-region world and prove that:
  * a region-scoped role (pre_sales) in region A1 sees only region-A1 records.
  * sales_rep / sales_manager see every region in their org (2026-08-12).
  * exec sees all regions in their org but never the other org.
  * restricted_partner with allow_list=[A1] sees only A1's data.
  * restricted_partner with empty allow_list sees nothing.
  * Cross-tenant access returns NotFound (404 in HTTP terms).

Run locally:
    export INTEGRATION_DB_URL="postgresql+asyncpg://pinacca:dev_change_me@localhost:5432/staffmind_test"
    pytest tests/integration/

In CI: the postgres service in ci.yml provides the URL automatically.
"""

from __future__ import annotations

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.models.opportunity import OppHeat
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_region_scoped_role_sees_only_own_region(session, seeded_world, actor_for):
    """A REGION-SCOPED role in A1 must NOT see accounts from A2."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_pre_sales_a1))
    items, total = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id not in ids, (
        "Region scoping leaked: pre_sales in A1 saw account_a2 (A2)."
    )
    # And of course nothing from org_b
    assert w.account_b1.id not in ids


@pytest.mark.asyncio
async def test_sales_rep_now_sees_every_region_in_the_org(
    session, seeded_world, actor_for
):
    """The 2026-08-12 amendment, asserted in the positive.

    A rep reads ORG-WIDE. Tenancy is the layer that still holds: org_b stays
    invisible, and that half of the assertion is the reason this test exists
    rather than simply deleting the old one.
    """
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))   # region A1
    items, _ = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id in ids, "amendment not in effect: rep still region-locked"
    assert w.account_b1.id not in ids, "ORG isolation must never relax"


@pytest.mark.asyncio
async def test_cross_region_get_returns_404(session, seeded_world, actor_for):
    """A REGION-SCOPED role in A1 fetching account_a2's id gets NotFound, not
    the row (avoids existence leak — spec §05.18 AC)."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_pre_sales_a1))
    with pytest.raises(NotFound):
        await svc.get(w.account_a2.id)


@pytest.mark.asyncio
async def test_cross_tenant_get_returns_404(session, seeded_world, actor_for):
    """A sales_rep in org_a fetching account_b1 must get NotFound."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    with pytest.raises(NotFound):
        await svc.get(w.account_b1.id)


@pytest.mark.asyncio
async def test_exec_sees_all_regions_in_own_org(session, seeded_world, actor_for):
    """Leadership roles bypass region scope within their org."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_exec_a))
    items, _ = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id in ids  # exec sees A2 too
    assert w.account_b1.id not in ids  # but never cross-tenant


@pytest.mark.asyncio
async def test_restricted_partner_sees_only_allowlist(session, seeded_world, actor_for):
    """RP with allow_list=[account_a1] must see exactly that account."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    items, total = await svc.list()
    ids = {a.id for a in items}
    assert w.account_a1.id in ids
    assert w.account_a2.id not in ids  # not on allow-list
    assert w.account_b1.id not in ids  # cross-tenant
    assert total == 1


@pytest.mark.asyncio
async def test_restricted_partner_empty_allowlist_sees_nothing(
    session, seeded_world, actor_for
):
    """RP whose RestrictedPartner row has no allowed_account_ids sees zero."""
    w = seeded_world

    # Clear the allow-list (simulate the App-Stack class with no overrides)
    rp_row = w.rp
    rp_row.allowed_account_ids = []
    await session.flush()

    svc = AccountService(session, actor_for(w.user_rp))
    items, total = await svc.list()
    assert total == 0
    assert items == []


@pytest.mark.asyncio
async def test_restricted_partner_get_outside_allowlist_returns_404(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    with pytest.raises(NotFound):
        await svc.get(w.account_a2.id)  # a2 is in same org but not allow-list


@pytest.mark.asyncio
async def test_restricted_partner_cannot_create_account(
    session, seeded_world, actor_for
):
    """Write-side: RP actors must not create accounts at all."""
    from src.schemas.account import AccountCreate
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rp))
    payload = AccountCreate(name="Sneaky Inc", region_id=w.region_a1.id)
    with pytest.raises(PermissionDenied):
        await svc.create(payload)


@pytest.mark.asyncio
async def test_sales_rep_can_now_create_an_account_in_another_region(
    session, seeded_world, actor_for
):
    """Write-side of the amendment — and the half that makes it USABLE.

    Creating cross-region while reads stayed scoped would have been the worst of
    both: a rep files a record and it vanishes. So this asserts the write AND
    that the rep can still read it back.
    """
    from src.schemas.account import AccountCreate
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))   # region A1
    created = await svc.create(AccountCreate(name="Cross Inc", region_id=w.region_a2.id))
    assert created.region_id == w.region_a2.id
    # It must not disappear the moment it is written.
    assert (await svc.get(created.id)).id == created.id


@pytest.mark.asyncio
async def test_lead_scope_isolates_across_region(session, seeded_world, actor_for):
    """Same shape as account: region-scoped read isolation for Leads."""
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource
    w = seeded_world
    # Source channels are catalog-validated per org (fail-closed, FR-L) —
    # seed the code this test uses, exactly as org onboarding would.
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    # Create leads in both regions as exec
    exec_svc = LeadService(session, actor_for(w.user_exec_a))
    lead_a1 = await exec_svc.create(
        subject="A1 Lead", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    lead_a2 = await exec_svc.create(
        subject="A2 Lead", source_channel=channel,
        region_id=w.region_a2.id, account_id=w.account_a2.id,
    )

    # A still-region-scoped reader proves the layer; a rep would see both now.
    scoped_svc = LeadService(session, actor_for(w.user_pre_sales_a1))
    items, total = await scoped_svc.list()
    ids = {x.id for x in items}
    assert lead_a1.id in ids
    assert lead_a2.id not in ids


@pytest.mark.asyncio
async def test_opportunity_scope_isolates_across_region(
    session, seeded_world, actor_for
):
    """Same shape for Opportunity: scope isolates region + restricted-partner."""
    from src.models.service_offering import ServiceOffering
    w = seeded_world
    # Need a service offering
    so = ServiceOffering(org_id=w.org_a.id, name="Integration", code="INT")
    session.add(so)
    await session.flush()

    # Exec creates opps in both regions
    exec_svc = OpportunityService(session, actor_for(w.user_exec_a))
    opp_a1 = await exec_svc.create(
        name="A1 Deal", account_id=w.account_a1.id,
        service_offering_id=so.id, region_id=w.region_a1.id,
        tcv_currency="USD", heat=OppHeat.WARM,
    )
    opp_a2 = await exec_svc.create(
        name="A2 Deal", account_id=w.account_a2.id,
        service_offering_id=so.id, region_id=w.region_a2.id,
        tcv_currency="USD", heat=OppHeat.WARM,
    )

    # A region-scoped A1 reader sees only A1.
    scoped_svc = OpportunityService(session, actor_for(w.user_pre_sales_a1))
    items, _ = await scoped_svc.list()
    ids = {o.id for o in items}
    assert opp_a1.id in ids
    assert opp_a2.id not in ids

    # ...while a rep in A1 now sees both (the amendment, on opportunities).
    rep_items, _ = await OpportunityService(
        session, actor_for(w.user_rep_a1)).list()
    rep_ids = {o.id for o in rep_items}
    assert {opp_a1.id, opp_a2.id} <= rep_ids

    # Restricted-partner (allow_list=[account_a1]) sees only opp_a1
    rp_svc = OpportunityService(session, actor_for(w.user_rp))
    rp_items, _ = await rp_svc.list()
    rp_ids = {o.id for o in rp_items}
    assert opp_a1.id in rp_ids
    assert opp_a2.id not in rp_ids
