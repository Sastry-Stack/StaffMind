"""Audit history reads — scope, roll-up, redaction and honesty, against real PG.

`audit_rules` is unit-tested separately (tests/test_audit_rules.py); nothing here
re-tests shape parsing. What needs a database is everything the pure module
cannot know:

  * SCOPE. `for_record` does not implement a visibility check — it delegates to
    the entity's own `get()`. That is the right design (one copy of the security
    boundary) and it is also the thing most likely to be quietly broken by a
    refactor, so it is pinned from the outside: an actor who cannot see the
    record must not be able to read its history.
  * RESOLUTION. Owner changes store bare UUIDs. If the resolver regresses, the
    UI shows "ec3b631d-…" — which is what this feature exists to prevent.
  * SURVIVAL. `audit_logs` holds no FK to the business tables, so history
    outlives the record. An unresolvable id must read "(deleted)", never raise.
  * NOISE. CLM polling is ~68% of a real deal's rows. Hidden by default.
  * SECURITY ROWS. auth/email rows carry addresses and identity ids and must
    never appear in a StaffMind audit surface.

Region note: `sales_rep` and `sales_manager` are org-wide since 2026-08-12, so a
rep can no longer demonstrate the region layer. `pre_sales` still can, which is
why the cross-region actors here are the pre-sales pair.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.services.audit_read_service import AuditReadService

pytestmark = pytest.mark.asyncio


def _log(*, org_id, user_id, action, entity_type, entity_id, context=None):
    return AuditLog(
        org_id=org_id, user_id=user_id, action=action,
        entity_type=entity_type, entity_id=entity_id, context=context or {},
    )


@pytest.fixture
async def w(session, seeded_world):
    """seeded_world + an account/opportunity with a hand-written audit trail.

    Rows are inserted directly: this suite tests the READER, and writing them
    through twenty different service calls would test those services instead.
    """
    from src.models.opportunity import Opportunity, OppStage
    from src.models.service_offering import ServiceOffering
    from src.models.user import User, UserRole

    wd = seeded_world
    org, region = wd.org_a.id, wd.region_a1.id

    wd.admin = User(
        org_id=org, email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Ada", last_name="Admin", role=UserRole.ORG_ADMIN,
        region_id=region,
    )
    wd.mgr = User(
        org_id=org, email=f"mgr-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Mo", last_name="Manager", role=UserRole.SALES_MANAGER,
        region_id=region,
    )
    session.add_all([wd.admin, wd.mgr])
    await session.flush()

    wd.offering = ServiceOffering(
        org_id=org, name="Cloud", code=f"CLD{uuid.uuid4().hex[:4]}",
    )
    session.add(wd.offering)
    await session.flush()

    wd.opp = Opportunity(
        org_id=org, name="Audited deal", account_id=wd.account_a1.id,
        region_id=region, service_offering_id=wd.offering.id,
        stage=OppStage.QUALIFYING, tcv_currency="USD", tcv_amount=1000,
        stage_changed_at=datetime.now(UTC), owner_user_id=wd.user_rep_a1.id,
        short_id=f"OPP-{uuid.uuid4().hex[:6].upper()}",
    )
    session.add(wd.opp)
    await session.flush()

    session.add_all([
        # a real field diff, with FK values as bare UUIDs
        _log(org_id=org, user_id=wd.mgr.id, action="opportunity.owner_changed",
             entity_type="opportunities", entity_id=wd.opp.id,
             context={"prior": str(wd.user_rep_a1.id), "new": str(wd.mgr.id)}),
        # a transition
        _log(org_id=org, user_id=wd.mgr.id, action="opportunity.stage_changed",
             entity_type="opportunities", entity_id=wd.opp.id,
             context={"from": "qualifying", "to": "developing", "reason": None}),
        # nested-changes shape
        _log(org_id=org, user_id=wd.mgr.id, action="opportunity.details_updated",
             entity_type="opportunities", entity_id=wd.opp.id,
             context={"changes": {"tcv_amount": {"prior": "1000", "new": "5000"}}}),
        # machine noise
        _log(org_id=org, user_id=wd.mgr.id, action="claim.status_refreshed",
             entity_type="opportunities", entity_id=wd.opp.id,
             context={"msa": "countersigned"}),
        # a security row that must never surface here
        _log(org_id=org, user_id=wd.admin.id, action="auth.user_provisioned",
             entity_type="users", entity_id=wd.admin.id,
             context={"email": "x@y.com", "entra_object_id": "secret-oid"}),
        # lifecycle on the ACCOUNT
        _log(org_id=org, user_id=wd.admin.id, action="account.updated",
             entity_type="accounts", entity_id=wd.account_a1.id,
             context={"changes": {"name": {"prior": "A1 Inc", "new": "A1 Limited"}}}),
    ])
    await session.flush()
    return wd


# ── scope: visibility is inherited, never re-implemented ────────────────────

async def test_an_actor_who_can_see_the_deal_can_read_its_history(session, w, actor_for):
    items, total = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    assert total >= 3
    assert any(i["action"] == "opportunity.owner_changed" for i in items)


async def test_a_rep_can_read_their_own_records_history(session, w, actor_for):
    """Deliberate: gating this to managers would recreate the "why did this
    change?" mystery the feature exists to remove."""
    items, _ = await AuditReadService(session, actor_for(w.user_rep_a1)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    assert items


async def test_a_cross_region_actor_is_refused_by_the_records_own_gate(
    session, w, actor_for,
):
    """`pre_sales` is still region-scoped; the deal is in region A1, this actor
    is in A2. The 404 comes from OpportunityService.get, not from this service —
    which is the point."""
    with pytest.raises(NotFound):
        await AuditReadService(session, actor_for(w.user_pre_sales_a2)).for_record(
            entity_type="opportunities", entity_id=w.opp.id,
        )


async def test_a_cross_org_record_is_not_found(session, w, actor_for):
    from src.models.account import Account

    other = (await session.execute(
        __import__("sqlalchemy").select(Account).where(Account.id == w.account_b1.id)
    )).scalar_one()
    with pytest.raises(NotFound):
        await AuditReadService(session, actor_for(w.mgr)).for_record(
            entity_type="accounts", entity_id=other.id,
        )


async def test_an_entity_type_with_no_history_surface_is_refused(session, w, actor_for):
    from src.core.exceptions import Validation

    with pytest.raises(Validation):
        await AuditReadService(session, actor_for(w.mgr)).for_record(
            entity_type="quotes", entity_id=w.opp.id,
        )


# ── resolution: no UUID and no snake_case may reach a user ──────────────────

async def test_owner_uuids_are_resolved_to_names(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    row = next(i for i in items if i["action"] == "opportunity.owner_changed")
    change = row["changes"][0]
    assert change["field_label"] == "Owner"
    assert "Mo Manager" == change["current"]
    assert "Rep A1" == change["previous"]
    # the thing this feature exists to prevent
    for value in (change["previous"], change["current"]):
        assert "-" not in value or len(value) < 36


async def test_stored_enum_values_are_humanized(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    row = next(i for i in items if i["action"] == "opportunity.stage_changed")
    assert row["changes"][0]["current"] == "Developing"


async def test_no_rendered_value_contains_snake_case(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, include_system=True,
    )
    for i in items:
        assert "_" not in i["action_label"]
        for c in i["changes"]:
            assert "_" not in c["field_label"]


async def test_an_unresolvable_id_reads_as_deleted_not_a_crash(session, w, actor_for):
    """audit_logs holds no FK to the business tables, so history outlives the
    record it describes. A purged owner is the NORMAL case, not an error."""
    session.add(_log(
        org_id=w.org_a.id, user_id=w.mgr.id, action="opportunity.owner_changed",
        entity_type="opportunities", entity_id=w.opp.id,
        context={"prior": str(uuid.uuid4()), "new": str(w.mgr.id)},
    ))
    await session.flush()
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    ghosts = [c for i in items for c in i["changes"] if c["previous"] == "(deleted)"]
    assert ghosts


# ── noise + redaction ───────────────────────────────────────────────────────

async def test_sync_polling_is_hidden_by_default(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    assert not any(i["action"] == "claim.status_refreshed" for i in items)


async def test_sync_polling_is_available_on_request(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, include_system=True,
    )
    row = next(i for i in items if i["action"] == "claim.status_refreshed")
    assert row["category"] == "system"


async def test_auth_rows_never_appear_in_a_record_history(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.admin)).for_record(
        entity_type="accounts", entity_id=w.account_a1.id, include_system=True,
    )
    assert not any(i["action"].startswith("auth.") for i in items)


async def test_auth_rows_never_appear_in_the_global_log(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.admin)).global_log(
        include_system=True, limit=200,
    )
    assert items
    for i in items:
        assert not i["action"].startswith("auth.")
        assert not i["action"].startswith("email.")


# ── roll-up ─────────────────────────────────────────────────────────────────

async def test_a_deals_proposal_events_roll_up_onto_the_deal(session, w, actor_for):
    from decimal import Decimal

    from src.models.quote import Quote, QuoteStatus

    quote = Quote(
        org_id=w.org_a.id, opportunity_id=w.opp.id, version=1,
        status=QuoteStatus.DRAFT, currency="USD", amount=Decimal("5000"),
    )
    session.add(quote)
    await session.flush()
    session.add(_log(
        org_id=w.org_a.id, user_id=w.mgr.id, action="quote.drafted",
        entity_type="quotes", entity_id=quote.id, context={"version": 1},
    ))
    await session.flush()

    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id,
    )
    row = next(i for i in items if i["action"] == "quote.drafted")
    assert row["action_label"] == "Proposal drafted"
    assert row["entity_type"] == "quotes"


async def test_an_accounts_contact_events_roll_up_onto_the_account(
    session, w, actor_for,
):
    from src.models.contact import Contact

    c = Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id,
        first_name="Cara", last_name="Contact", email=f"c{uuid.uuid4().hex[:6]}@x.com",
    )
    session.add(c)
    await session.flush()
    session.add(_log(
        org_id=w.org_a.id, user_id=w.admin.id, action="contact.created",
        entity_type="contacts", entity_id=c.id, context={},
    ))
    await session.flush()

    items, _ = await AuditReadService(session, actor_for(w.admin)).for_record(
        entity_type="accounts", entity_id=w.account_a1.id,
    )
    assert any(i["action"] == "contact.created" for i in items)


async def test_roll_up_does_not_reach_grandchildren(session, w, actor_for):
    """An account must not inherit every contact's every deal's every quote —
    the reader opened one record, not the whole subtree."""
    items, _ = await AuditReadService(session, actor_for(w.admin)).for_record(
        entity_type="accounts", entity_id=w.account_a1.id, include_system=True,
    )
    assert not any(i["entity_type"] == "quotes" for i in items)


# ── global log ──────────────────────────────────────────────────────────────

async def test_the_global_log_is_admin_only(session, w, actor_for):
    for user in (w.mgr, w.user_rep_a1):
        with pytest.raises(PermissionDenied):
            await AuditReadService(session, actor_for(user)).global_log()


async def test_an_admin_reads_across_records(session, w, actor_for):
    items, total = await AuditReadService(session, actor_for(w.admin)).global_log(limit=200)
    assert total >= 4
    assert {i["entity_type"] for i in items} >= {"opportunities", "accounts"}


async def test_the_global_log_names_the_record_each_row_is_about(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.admin)).global_log(limit=200)
    row = next(i for i in items if i["entity_type"] == "accounts")
    assert row["entity_label"] == "A1 Inc"


async def test_the_global_log_filters_by_entity_type(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.admin)).global_log(
        entity_types=["accounts"], limit=200,
    )
    assert items and all(i["entity_type"] == "accounts" for i in items)


async def test_the_global_log_filters_by_action_and_actor(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.admin)).global_log(
        actions=["opportunity.stage_changed"], user_ids=[w.mgr.id], limit=200,
    )
    assert items and all(i["action"] == "opportunity.stage_changed" for i in items)


async def test_a_bogus_entity_type_filter_returns_nothing_rather_than_everything(
    session, w, actor_for,
):
    items, total = await AuditReadService(session, actor_for(w.admin)).global_log(
        entity_types=["users"], limit=200,
    )
    assert (items, total) == ([], 0)


async def test_action_facets_are_admin_only_and_labelled(session, w, actor_for):
    with pytest.raises(PermissionDenied):
        await AuditReadService(session, actor_for(w.mgr)).action_facets()
    facets = await AuditReadService(session, actor_for(w.admin)).action_facets()
    assert facets
    for f in facets:
        assert "_" not in f["label"]
        assert f["count"] >= 1


# ── paging + ordering ───────────────────────────────────────────────────────

async def test_paging_is_stable_and_totals_are_the_full_population(
    session, w, actor_for,
):
    svc = AuditReadService(session, actor_for(w.mgr))
    first, total = await svc.for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=2, offset=0,
    )
    second, total2 = await svc.for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=2, offset=2,
    )
    assert total == total2 >= 3
    assert len(first) == 2
    # No row appears on both pages — the id tie-break makes the order total.
    assert not {i["id"] for i in first} & {i["id"] for i in second}


async def test_newest_first(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=50,
    )
    stamps = [i["ts"] for i in items if i["ts"]]
    assert stamps == sorted(stamps, reverse=True)


async def test_a_silly_limit_is_clamped_not_an_error(session, w, actor_for):
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=10_000,
    )
    assert len(items) <= 200


# ── honesty ─────────────────────────────────────────────────────────────────

async def test_a_change_with_no_recorded_before_value_says_so(session, w, actor_for):
    session.add(_log(
        org_id=w.org_a.id, user_id=w.mgr.id, action="opportunity.details_updated",
        entity_type="opportunities", entity_id=w.opp.id,
        context={"changes": {"notes": {"new": "call them back"}}},
    ))
    await session.flush()
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=50,
    )
    diff = next(
        c for i in items for c in i["changes"]
        if c["field"] == "notes" and c["previous_missing"]
    )
    # "not recorded" is the UI's job; the API must not fake a prior value.
    assert diff["previous"] is None


async def test_a_lifecycle_row_carries_no_invented_diff(session, w, actor_for):
    session.add(_log(
        org_id=w.org_a.id, user_id=w.mgr.id, action="opportunity.created",
        entity_type="opportunities", entity_id=w.opp.id, context={},
    ))
    await session.flush()
    items, _ = await AuditReadService(session, actor_for(w.mgr)).for_record(
        entity_type="opportunities", entity_id=w.opp.id, limit=50,
    )
    row = next(i for i in items if i["action"] == "opportunity.created")
    assert row["changes"] == []
    assert row["category"] == "lifecycle"


async def test_identity_secrets_are_not_rendered_even_if_a_row_reaches_us(
    session, w, actor_for,
):
    """Belt and braces: auth rows are excluded by action prefix, but the
    denylist must also hold if a secret is ever written under a StaffMind action."""
    session.add(_log(
        org_id=w.org_a.id, user_id=w.admin.id, action="account.updated",
        entity_type="accounts", entity_id=w.account_a1.id,
        context={"entra_object_id": "secret-oid", "note": "fine"},
    ))
    await session.flush()
    items, _ = await AuditReadService(session, actor_for(w.admin)).for_record(
        entity_type="accounts", entity_id=w.account_a1.id, limit=50,
    )
    blob = repr(items)
    assert "secret-oid" not in blob
