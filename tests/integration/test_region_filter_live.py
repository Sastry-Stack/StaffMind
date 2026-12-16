"""Region filter on the Leads and Contacts lists (Phase 1, 2026-12-09).

Accounts and Opportunities have had a `region_id` list filter for a while;
Leads and Contacts had none, which is the gap reported from UAT.

The load-bearing assertion in this file is NOT "the filter filters" — it is
that a USER filter composes with Iron-Rule-4 region SCOPE instead of replacing
it. A filter that reached rows the actor may not see would be a privilege
escalation wearing a funnel icon, and it is the one way this change could go
wrong silently: a passing "filter narrows the list" test looks identical
either way when the actor happens to be unrestricted.

So every narrowing test is paired with a scoped actor (`pre_sales` — the role
that is STILL region-scoped after the 2026-08-12 amendment; a `sales_rep`
reads org-wide and can no longer demonstrate the region layer at all).

Contacts are the interesting half: a contact has NO region column
(`models/contact.py`) and inherits its account's, so the filter is an EXISTS
on the owning account. The consequence — an UNPARENTED contact matches no
region filter — is asserted here rather than left to be discovered.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.contact import Contact
from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _lead(session, actor_for, w, channel, *, subject, region, account_id):
    return await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=subject, source_channel=channel,
        region_id=region.id, account_id=account_id,
    )


async def _seed_two_region_leads(session, actor_for, w):
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:8]
    a1 = await _lead(session, actor_for, w, ch, subject=f"R1-{tag}",
                     region=w.region_a1, account_id=w.account_a1.id)
    a2 = await _lead(session, actor_for, w, ch, subject=f"R2-{tag}",
                     region=w.region_a2, account_id=w.account_a2.id)
    return a1, a2


# ── Leads ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_lead_is_returned_for_its_own_region_and_not_another(
    session, seeded_world, actor_for
):
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    in_r1, _ = await svc.list(region_id=w.region_a1.id, limit=200)
    ids_r1 = {x.id for x in in_r1}
    assert a1.id in ids_r1
    assert a2.id not in ids_r1

    in_r2, _ = await svc.list(region_id=w.region_a2.id, limit=200)
    ids_r2 = {x.id for x in in_r2}
    assert a2.id in ids_r2
    assert a1.id not in ids_r2


@pytest.mark.asyncio
async def test_two_regions_return_both(session, seeded_world, actor_for):
    """Multi-select is the point — the funnel is a checklist, not a radio."""
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    both, total = await svc.list(
        region_id=[w.region_a1.id, w.region_a2.id], limit=200
    )
    ids = {x.id for x in both}
    assert {a1.id, a2.id} <= ids
    # The count query must agree with the page, or pagination lies.
    assert total == len(both)


@pytest.mark.asyncio
async def test_an_unrestricted_actor_sees_both_regions_unfiltered(
    session, seeded_world, actor_for
):
    """Guard against the absence assertions passing vacuously.

    If the fixture failed to seed, or `list()` returned nothing for an
    unrelated reason, every "X is not in the result" assertion above would
    pass while proving nothing. This is the positive control for all of them.
    """
    w = seeded_world
    a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(limit=200)
    assert {a1.id, a2.id} <= {x.id for x in rows}


@pytest.mark.asyncio
async def test_the_filter_never_widens_region_scope_on_leads(
    session, seeded_world, actor_for
):
    """A scoped actor asking for a region they cannot see gets NOTHING.

    This is the whole point of the test file. `pre_sales` in region A1 asking
    for A2 must not receive A2's leads — the user filter narrows WITHIN
    `apply_region_scope`, it does not stand in for it.
    """
    w = seeded_world
    _a1, a2 = await _seed_two_region_leads(session, actor_for, w)
    scoped = LeadService(session, actor_for(w.user_pre_sales_a1))

    rows, total = await scoped.list(region_id=w.region_a2.id, limit=200)
    assert [x.id for x in rows] == []
    assert total == 0
    # ...and the row genuinely exists for someone who may see it.
    unscoped, _ = await LeadService(
        session, actor_for(w.user_exec_a)
    ).list(region_id=w.region_a2.id, limit=200)
    assert a2.id in {x.id for x in unscoped}


@pytest.mark.asyncio
async def test_the_summary_agrees_with_the_filtered_list(
    session, seeded_world, actor_for
):
    """A breakdown and the list it drills into must describe the same leads.

    `region_id` reaches `summarize()` for free because the filter vocabulary is
    DERIVED from the condition builder's signature. Free is not the same as
    verified, so this pins it.
    """
    w = seeded_world
    a1, _a2 = await _seed_two_region_leads(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(
        region_id=w.region_a1.id, include_terminal=True, limit=200
    )
    summary = await svc.summarize(
        group_by="status", include_terminal=True, region_id=w.region_a1.id
    )
    assert summary["totals"]["count"] == len(rows)
    assert a1.id in {x.id for x in rows}


# ── Contacts ────────────────────────────────────────────────────────────────


async def _contact(session, w, *, account_id, last_name):
    c = Contact(
        org_id=w.org_a.id, account_id=account_id,
        first_name="Test", last_name=last_name,
        email=f"{uuid.uuid4().hex[:10]}@example.com",
        owner_user_id=w.user_rep_a1.id,
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_a_contact_is_filtered_by_its_accounts_region(
    session, seeded_world, actor_for
):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"R1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"R2{tag}")
    svc = ContactService(session, actor_for(w.user_exec_a))

    rows, total = await svc.list(region_id=w.region_a1.id, limit=200)
    ids = {r["id"] for r in rows}
    assert c1.id in ids
    assert c2.id not in ids
    assert total == len(rows)


@pytest.mark.asyncio
async def test_two_regions_return_both_contacts(session, seeded_world, actor_for):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c1 = await _contact(session, w, account_id=w.account_a1.id, last_name=f"M1{tag}")
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"M2{tag}")
    svc = ContactService(session, actor_for(w.user_exec_a))

    rows, _ = await svc.list(
        region_id=[w.region_a1.id, w.region_a2.id], limit=200
    )
    assert {c1.id, c2.id} <= {r["id"] for r in rows}


@pytest.mark.asyncio
async def test_an_unparented_contact_matches_no_region_filter(
    session, seeded_world, actor_for
):
    """Stated rather than discovered.

    A contact with no account has no region to inherit, so it cannot match a
    region filter — the same fail-closed rule region SCOPE already applies to
    it (0065). The positive half matters just as much: it is still visible
    UNFILTERED, so this is an absence from one filtered view, not a contact
    that has gone missing from the product.
    """
    w = seeded_world
    orphan = await _contact(
        session, w, account_id=None, last_name=f"Orphan{uuid.uuid4().hex[:8]}"
    )
    svc = ContactService(session, actor_for(w.user_exec_a))

    unfiltered, _ = await svc.list(limit=200)
    assert orphan.id in {r["id"] for r in unfiltered}

    filtered, _ = await svc.list(region_id=w.region_a1.id, limit=200)
    assert orphan.id not in {r["id"] for r in filtered}


@pytest.mark.asyncio
async def test_the_filter_never_widens_region_scope_on_contacts(
    session, seeded_world, actor_for
):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    c2 = await _contact(session, w, account_id=w.account_a2.id, last_name=f"S{tag}")
    scoped = ContactService(session, actor_for(w.user_pre_sales_a1))

    rows, total = await scoped.list(region_id=w.region_a2.id, limit=200)
    assert [r["id"] for r in rows] == []
    assert total == 0

    unscoped, _ = await ContactService(
        session, actor_for(w.user_exec_a)
    ).list(region_id=w.region_a2.id, limit=200)
    assert c2.id in {r["id"] for r in unscoped}
