"""Recycle bin — the delete dialogs' "recoverable by an admin" promise, kept.

Rule 13 makes every business-record delete a recoverable soft-delete, and every
confirm dialog says so. Before this slice nothing listed a deleted record, so
recovery meant calling the API by hand. These tests pin the properties that make
the promise real, and the scoping that keeps it safe:

  * a deleted record is findable, and restoring it puts it back in normal lists
  * Iron Rule 4 is inherited from each entity's own read — another region's
    deleted record is not listed and cannot be restored
  * a rep can neither browse nor restore
  * restore is idempotent-safe: a second attempt 404s rather than silently
    reporting success
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.user import User, UserRole
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.recycle_bin_service import (
    ADMIN_ONLY_ENTITIES,
    ENTITIES,
    RecycleBinService,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Mgr",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


@pytest.fixture
async def admin_a1(session, seeded_world):
    """Purge is admin-only, narrower than the manager who may soft-delete."""
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Adm",
        role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def manager_a2(session, seeded_world):
    """A manager in the OTHER region — the scope probe."""
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"rb-mgr2-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Rb", last_name="Mgr2",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a2.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _deleted_account(session, seeded_world, actor_for, manager):
    """An account created then soft-deleted, i.e. exactly what a user just did."""
    acct = await AccountService(session, actor_for(seeded_world.user_rep_a1)).create(
        AccountCreate(name=f"RB {uuid.uuid4().hex[:6]}", region_id=seeded_world.region_a1.id)
    )
    await AccountService(session, actor_for(manager)).soft_delete(acct.id)
    await session.flush()
    return acct


# ── The promise ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_deleted_record_is_findable_and_restorable(
    session, seeded_world, actor_for, manager_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))

    page = await rb.list_deleted(entity="accounts")
    ids = [i["id"] for i in page["items"]]
    assert str(acct.id) in ids, "a just-deleted account must appear in the recycle bin"
    row = next(i for i in page["items"] if i["id"] == str(acct.id))
    # An id alone is useless for deciding whether to restore — the admin needs
    # to recognise the record, and to know when it went.
    assert row["label"] == acct.name
    assert row["deleted_at"] is not None

    await rb.restore(entity="accounts", record_id=acct.id)

    # Back in the NORMAL list — the restore is only real if the everyday read
    # sees it again.
    rows, _ = await AccountService(session, actor_for(manager_a1)).list()
    assert acct.id in [r.id for r in rows]
    # ...and gone from the bin.
    after = await rb.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in after["items"]]


@pytest.mark.asyncio
async def test_restoring_twice_reports_nothing_to_restore(
    session, seeded_world, actor_for, manager_a1
):
    """The second call must NOT report success: silently doing nothing is how an
    admin ends up believing a record came back when it did not."""
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))
    await rb.restore(entity="accounts", record_id=acct.id)
    with pytest.raises(NotFound):
        await rb.restore(entity="accounts", record_id=acct.id)


@pytest.mark.asyncio
async def test_counts_cover_every_governed_entity(
    session, seeded_world, actor_for, manager_a1, admin_a1
):
    """An admin gets a badge for every tab; a manager gets one per tab they
    can actually open.

    Documents joined the bin on 2026-12-09 and are admin-only (a document has
    no scope of its own to inherit — see `ADMIN_ONLY_ENTITIES`). A count a
    manager cannot act on would be worse than no count: it would advertise
    deleted records behind a tab that refuses them.
    """
    admin_counts = await RecycleBinService(session, actor_for(admin_a1)).counts()
    assert set(admin_counts) == set(ENTITIES), "every rule-13 record type needs a bin"
    assert all(isinstance(v, int) for v in admin_counts.values())

    mgr_counts = await RecycleBinService(session, actor_for(manager_a1)).counts()
    assert set(mgr_counts) == set(ENTITIES) - ADMIN_ONLY_ENTITIES


# ── Iron Rule 4: the bin inherits scope, it does not widen it ───────────────


@pytest.mark.asyncio
async def test_another_regions_deleted_record_is_now_listed(
    session, seeded_world, actor_for, manager_a1, manager_a2
):
    """AMENDED 2026-08-12 — this asserted the opposite, and the premise is gone.

    The recycle bin is manager+ only (DELETE_ROLES), and EVERY role in that set
    is now cross-region, so no permitted actor can demonstrate region isolation
    here any more. Rather than leave a test that quietly proves nothing, this
    states the consequence the org accepted: a manager's recycle bin is ORG-WIDE.

    The layer that still holds is asserted below, in the cross-ORG test.
    """
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    other = RecycleBinService(session, actor_for(manager_a2))
    page = await other.list_deleted(entity="accounts")
    assert str(acct.id) in [i["id"] for i in page["items"]]


@pytest.mark.asyncio
async def test_another_regions_deleted_record_can_now_be_restored(
    session, seeded_world, actor_for, manager_a1, manager_a2
):
    """The write half of the same amendment: a manager in another region can now
    RESTORE the record, not merely see it. Asserted explicitly because
    "can list" and "can restore" are separate gates and could drift apart."""
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    other = RecycleBinService(session, actor_for(manager_a2))
    # `restore` returns None and signals failure by raising NotFound, so the
    # proof is the EFFECT: no raise, and the row is live again.
    await other.restore(entity="accounts", record_id=acct.id)
    await session.refresh(acct)
    assert acct.is_deleted is False
    page = await other.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]


@pytest.fixture
def manager_org_b(session, seeded_world):
    """A manager in the OTHER ORG — the boundary that still holds after the
    2026-08-12 region amendment, and the only one left on the recycle bin."""
    mgr = User(
        org_id=seeded_world.org_b.id,
        email=f"rb-mgr-b-{uuid.uuid4().hex[:6]}@b.test",
        first_name="Rb", last_name="MgrB",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_b1.id,
    )
    session.add(mgr)
    return mgr


@pytest.mark.asyncio
async def test_another_orgs_deleted_record_is_never_listed_or_restorable(
    session, seeded_world, actor_for, manager_a1, manager_org_b
):
    """ORG isolation on the recycle bin — untested until now.

    Region isolation used to be what stopped a manager reaching another
    manager's deleted rows. The org removed that layer for managers on
    2026-08-12, which leaves TENANCY as the only boundary here, so it needs its
    own test rather than being implied by the region one that used to exist.

    Both halves are asserted: not listing a row is cosmetic if its id still
    restores.
    """
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    outsider = RecycleBinService(session, actor_for(manager_org_b))

    page = await outsider.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]

    with pytest.raises(NotFound):
        await outsider.restore(entity="accounts", record_id=acct.id)


# ── Gating ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_rep_can_neither_browse_nor_restore(
    session, seeded_world, actor_for, manager_a1
):
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rep = RecycleBinService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.list_deleted(entity="accounts")
    with pytest.raises(PermissionDenied):
        await rep.restore(entity="accounts", record_id=acct.id)
    with pytest.raises(PermissionDenied):
        await rep.counts()


@pytest.mark.asyncio
async def test_a_converted_lead_is_history_not_a_deletion(
    session, seeded_world, actor_for, manager_a1
):
    """convert_lead and close_without_conversion both soft-delete the lead as a
    side effect of a business outcome. Those rows must NOT appear in a recycle
    bin: restoring a converted lead would resurrect one that already became an
    opportunity. Only is_deleted WITHOUT a terminal status is a real delete —
    the law `_visibility_predicate` already states."""
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    # The source channel must exist in the org's catalogue (the service refuses
    # an unknown code) — same setup the other lead integration tests do.
    channel = f"rb-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    await session.flush()

    svc = LeadService(session, actor_for(seeded_world.user_rep_a1))
    lead = await svc.create(
        subject=f"RB closed {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
        company_name="RB Co",
    )
    await svc.close_without_conversion(lead.id, "duplicate of an existing lead")
    await session.flush()

    page = await RecycleBinService(session, actor_for(manager_a1)).list_deleted(entity="leads")
    assert str(lead.id) not in [i["id"] for i in page["items"]], (
        "a lead closed as a business outcome is history, not a restorable deletion"
    )


@pytest.mark.asyncio
async def test_an_unknown_entity_is_refused_not_guessed(session, seeded_world, actor_for, manager_a1):
    rb = RecycleBinService(session, actor_for(manager_a1))
    with pytest.raises(Validation):
        await rb.list_deleted(entity="invoices")


# ── Permanent deletion (purge) — the governed exception to rule 13 ──────────


@pytest.mark.asyncio
async def test_purge_permanently_deletes_a_binned_record(
    session, seeded_world, actor_for, admin_a1
):
    """The row leaves the database entirely — that is the point of the option."""
    from sqlalchemy import func, select

    from src.models.account import Account

    acct = await _deleted_account(session, seeded_world, actor_for, admin_a1)
    rb = RecycleBinService(session, actor_for(admin_a1))
    res = await rb.purge(entity="accounts", record_id=acct.id)
    assert res["permanent"] is True
    await session.flush()

    gone = (
        await session.execute(
            select(func.count(Account.id)).where(Account.id == acct.id)
        )
    ).scalar()
    assert gone == 0, "a purge must remove the row, not hide it"
    # ...and it is no longer offered in the bin.
    page = await rb.list_deleted(entity="accounts")
    assert str(acct.id) not in [i["id"] for i in page["items"]]


@pytest.mark.asyncio
async def test_the_audit_trail_survives_the_purge(
    session, seeded_world, actor_for, admin_a1
):
    """Data leaves; history does not. audit_logs holds no FK to these tables, so
    the record of what happened outlives the row — including the purge itself."""
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    acct = await _deleted_account(session, seeded_world, actor_for, admin_a1)
    await RecycleBinService(session, actor_for(admin_a1)).purge(
        entity="accounts", record_id=acct.id
    )
    await session.flush()

    actions = (
        (
            await session.execute(
                select(AuditLog.action).where(AuditLog.entity_id == acct.id)
            )
        )
        .scalars()
        .all()
    )
    assert "account.purged" in actions
    assert "account.deleted" in actions, "the earlier history survives too"


@pytest.mark.asyncio
async def test_purge_is_admin_only_even_for_a_manager_who_may_soft_delete(
    session, seeded_world, actor_for, manager_a1, admin_a1
):
    """Nothing undoes a purge, so its gate is narrower than the delete gate the
    same manager passes."""
    acct = await _deleted_account(session, seeded_world, actor_for, manager_a1)
    rb = RecycleBinService(session, actor_for(manager_a1))
    # The manager can see it in the bin...
    page = await rb.list_deleted(entity="accounts")
    assert str(acct.id) in [i["id"] for i in page["items"]]
    # ...but cannot destroy it.
    with pytest.raises(PermissionDenied):
        await rb.purge(entity="accounts", record_id=acct.id)


@pytest.mark.asyncio
async def test_a_live_record_cannot_be_purged_in_one_step(
    session, seeded_world, actor_for, admin_a1
):
    """A purge is always a SECOND decision about a record already out of use —
    there is no one-click path from live data to gone."""
    from src.schemas.account import AccountCreate

    live = await AccountService(session, actor_for(seeded_world.user_rep_a1)).create(
        AccountCreate(name=f"Live {uuid.uuid4().hex[:6]}", region_id=seeded_world.region_a1.id)
    )
    with pytest.raises(NotFound):
        await RecycleBinService(session, actor_for(admin_a1)).purge(
            entity="accounts", record_id=live.id
        )


@pytest.mark.asyncio
async def test_purge_is_refused_when_realized_revenue_would_be_orphaned(
    session, seeded_world, actor_for, admin_a1
):
    """The database is the policy: revenue_actuals is RESTRICT, so a purge that
    would leave the ledger pointing at nothing cannot commit — and the admin is
    told why rather than shown a Postgres error."""
    from datetime import UTC, date, datetime
    from decimal import Decimal

    from src.models.lead_source import LeadSource
    from src.models.revenue_actual import RevenueActual
    from src.models.service_offering import ServiceOffering
    from src.models.lead import SqlStatus
    from src.services.lead_service import LeadService
    from src.services.opportunity_service import OpportunityService

    rep = actor_for(seeded_world.user_rep_a1)
    channel = f"pg-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=channel, label="Inbound"))
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    lead = await LeadService(session, rep).create(
        subject=f"Purge {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=seeded_world.region_a1.id,
    )
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    opp = await OpportunityService(session, rep).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id,
        name=f"Purge deal {uuid.uuid4().hex[:6]}",
        service_offering_id=off.id,
        tcv_currency="USD",
        auto_account_name=f"Purge Co {uuid.uuid4().hex[:5]}",
    )
    now = datetime.now(UTC)
    session.add(
        RevenueActual(
            org_id=seeded_world.org_a.id, opportunity_id=opp.id,
            fiscal_year=now.year, fiscal_period=1,
            period_start=date(now.year, 1, 1), period_end=date(now.year, 1, 31),
            amount=Decimal("500.00"), currency="USD", source="manual",
            recognized_at=now, entered_by_user_id=admin_a1.id,
        )
    )
    await session.flush()
    await OpportunityService(session, actor_for(admin_a1)).delete(opp.id)
    await session.flush()

    with pytest.raises(Conflict) as err:
        await RecycleBinService(session, actor_for(admin_a1)).purge(
            entity="opportunities", record_id=opp.id
        )
    assert "actual" in str(err.value).lower()
