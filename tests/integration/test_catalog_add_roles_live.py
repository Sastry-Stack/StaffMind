"""Who may ADD a service offering / lead source while capturing a record.

2026-08-12, at the org's request: creating either was `org_admin` / `super_admin`
only, so a sales rep whose offering or channel was missing dead-ended in the
middle of the capture form with no way forward and no explanation. The people who
create leads and deals can now ADD one inline.

The split this pins, and why it is a split rather than a blanket widening:

  ADD    (POST)   — additive, and undoable by deactivating the row.
                    Open to CATALOG_CREATE_ROLES.
  RENAME (PATCH)  — rewrites how every historical record reports.
  REMOVE (DELETE) — same.
                    Both stay org_admin / super_admin.

Two roles are excluded from ADD even though they can write leads/pipeline:
  * `restricted_partner` — an external, account-scoped actor; the org's own
    catalogue is not theirs to extend.
  * `delivery_pmo_system` — a service actor for inbound webhooks. An integration
    must never invent catalogue rows as a side effect of ingest.

The router functions are called directly (the same way the export routes are
tested) because these gates live in the router, not in a service.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import PermissionDenied
from src.routers.lead_sources import create_lead_source, update_lead_source
from src.routers.service_offerings import (
    create_service_offering,
    delete_service_offering,
    update_service_offering,
)
from src.schemas.lead_source import LeadSourceCreate, LeadSourceUpdate
from src.schemas.service_offering import ServiceOfferingCreate, ServiceOfferingUpdate
from src.services.base import CATALOG_CREATE_ROLES, ActorContext

pytestmark = pytest.mark.integration


def _actor(w, role: str) -> ActorContext:
    u = w.user_rep_a1
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=role,
        region_id=u.region_id, is_restricted_partner=(role == "restricted_partner"),
    )


# ── the constant itself ──────────────────────────────────────────────────────


def test_catalog_create_roles_excludes_external_and_system_actors():
    """A pure invariant on the role set, so a future edit to the tuple cannot
    quietly hand catalogue creation to an external partner or a webhook."""
    assert "restricted_partner" not in CATALOG_CREATE_ROLES
    assert "delivery_pmo_system" not in CATALOG_CREATE_ROLES
    # The roles the org actually asked for.
    for role in ("sales_rep", "sales_manager", "exec", "org_admin", "super_admin"):
        assert role in CATALOG_CREATE_ROLES, role


# ── service offerings ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sales_rep_can_add_a_service_offering(session, seeded_world):
    w = seeded_world
    code = f"SR{uuid.uuid4().hex[:6].upper()}"
    resp = await create_service_offering(
        _actor(w, "sales_rep"), session,
        ServiceOfferingCreate(code=code, name="Rep-added offering"),
    )
    assert resp.code == code
    assert resp.name == "Rep-added offering"


@pytest.mark.asyncio
async def test_sales_rep_cannot_rename_or_remove_an_offering(session, seeded_world):
    """The asymmetry that makes widening ADD safe: history stays protected."""
    w = seeded_world
    created = await create_service_offering(
        _actor(w, "org_admin"), session,
        ServiceOfferingCreate(code=f"AD{uuid.uuid4().hex[:6].upper()}", name="Admin offering"),
    )
    rep = _actor(w, "sales_rep")
    with pytest.raises(PermissionDenied):
        await update_service_offering(
            rep, session, created.id, ServiceOfferingUpdate(name="renamed by a rep"),
        )
    with pytest.raises(PermissionDenied):
        await delete_service_offering(rep, session, created.id)


@pytest.mark.asyncio
async def test_restricted_partner_cannot_add_an_offering(session, seeded_world):
    w = seeded_world
    with pytest.raises(PermissionDenied):
        await create_service_offering(
            _actor(w, "restricted_partner"), session,
            ServiceOfferingCreate(
                code=f"RP{uuid.uuid4().hex[:6].upper()}", name="Partner offering",
            ),
        )


@pytest.mark.asyncio
async def test_the_refusal_names_the_role_in_words(session, seeded_world):
    """A refusal a user can act on — not a bare role literal."""
    w = seeded_world
    with pytest.raises(PermissionDenied) as ei:
        await create_service_offering(
            _actor(w, "delivery_pmo_user"), session,
            ServiceOfferingCreate(code=f"PM{uuid.uuid4().hex[:6].upper()}", name="PMO offering"),
        )
    msg = str(ei.value)
    assert "service offering" in msg.lower()
    assert "delivery_pmo_user" not in msg, "raw role literal leaked into the message"


# ── lead sources ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sales_rep_can_add_a_lead_source(session, seeded_world):
    w = seeded_world
    code = f"src{uuid.uuid4().hex[:6]}"
    resp = await create_lead_source(
        _actor(w, "sales_rep"), session,
        LeadSourceCreate(code=code, label="Event 2026"),
    )
    assert resp.code == code
    assert resp.label == "Event 2026"


@pytest.mark.asyncio
async def test_marketing_lead_can_add_a_lead_source(session, seeded_world):
    """Lead generation is Marketing's job — they must not be blocked either."""
    w = seeded_world
    code = f"mkt{uuid.uuid4().hex[:6]}"
    resp = await create_lead_source(
        _actor(w, "marketing_lead"), session,
        LeadSourceCreate(code=code, label="Webinar"),
    )
    assert resp.code == code


@pytest.mark.asyncio
async def test_sales_rep_cannot_rename_a_lead_source(session, seeded_world):
    w = seeded_world
    created = await create_lead_source(
        _actor(w, "org_admin"), session,
        LeadSourceCreate(code=f"adm{uuid.uuid4().hex[:6]}", label="Admin source"),
    )
    with pytest.raises(PermissionDenied):
        await update_lead_source(
            _actor(w, "sales_rep"), session, created.id,
            LeadSourceUpdate(label="renamed by a rep"),
        )


@pytest.mark.asyncio
async def test_a_new_source_is_immediately_usable_on_a_lead(session, seeded_world):
    """The whole point of the change: the rep adds the channel and keeps going.
    `LeadService._validate_source_channel` must accept it on the next breath."""
    from src.services.lead_service import LeadService

    w = seeded_world
    rep = _actor(w, "sales_rep")
    code = f"evt{uuid.uuid4().hex[:6]}"
    await create_lead_source(rep, session, LeadSourceCreate(code=code, label="Trade show"))

    lead = await LeadService(session, rep).create(
        subject="Booth conversation", source_channel=code,
        region_id=w.region_a1.id, company_name="Kite Robotics",
    )
    assert lead.source_channel == code


# ── regions: narrower, and the reason is Iron Rule 4 ─────────────────────────


def test_region_create_roles_excludes_every_region_locked_role():
    """The RULE, not the membership: whoever cannot use a region cannot create
    one. `REGION_CREATE_ROLES` is DERIVED as CATALOG_CREATE_ROLES minus
    REGION_SCOPED_ROLES, so it tracked the 2026-08-12 amendment on its own —
    reps and managers stopped being region-locked and gained region-add in the
    same edit, with no second list to update.
    """
    from src.services.base import REGION_CREATE_ROLES, REGION_SCOPED_ROLES

    assert not (set(REGION_CREATE_ROLES) & set(REGION_SCOPED_ROLES)), (
        "a region-locked role must never be able to create a region it "
        "could not then file anything under"
    )
    # Post-amendment membership, asserted so a silent re-narrowing is visible.
    for role in ("sales_rep", "sales_manager", "exec", "sales_ops",
                 "marketing_lead", "org_admin", "super_admin"):
        assert role in REGION_CREATE_ROLES, role
    # Still excluded: pre-sales + the external partner remain region-locked.
    for role in ("pre_sales", "restricted_partner"):
        assert role not in REGION_CREATE_ROLES, role


@pytest.mark.asyncio
async def test_a_sales_rep_can_now_add_a_region(session, seeded_world):
    """AMENDED 2026-08-12 — asserted the opposite until reps stopped being
    region-locked. A still-locked role (`pre_sales`) is refused in the same
    test, so the rule behind the change stays visible."""
    from src.routers.regions import create_region
    from src.schemas.region import RegionCreate

    w = seeded_world
    sfx = uuid.uuid4().hex[:4].upper()
    created = await create_region(
        _actor(w, "sales_rep"), session,
        RegionCreate(name=f"Rep Region {sfx}", code=f"RP{sfx}", default_currency="USD"),
    )
    assert created.code == f"RP{sfx}"

    with pytest.raises(PermissionDenied):
        await create_region(
            _actor(w, "pre_sales"), session,
            RegionCreate(
                name=f"PreSales Region {sfx}", code=f"PS{sfx}", default_currency="USD",
            ),
        )


@pytest.mark.asyncio
async def test_a_rep_can_now_file_a_lead_in_another_region(session, seeded_world):
    """The write half of the amendment — and the half that makes region-add
    worth having. Creating the region would be pointless if the rep were still
    refused every attempt to file under it."""
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    w = seeded_world
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()

    rep = _actor(w, "sales_rep")            # region_a1
    lead = await LeadService(session, rep).create(
        subject="Cross-region lead", source_channel=code,
        region_id=w.region_a2.id, company_name="Elsewhere Ltd",
    )
    assert lead.region_id == w.region_a2.id
    # ...and it must not vanish on read — write without read would be a trap.
    assert (await LeadService(session, rep).get(lead.id)).id == lead.id

    # No counter-example is asserted here on purpose. After the amendment no role
    # is both in LEAD_WRITE_ROLES and region-scoped, so nothing can demonstrate a
    # region refusal on lead creation: `pre_sales` is refused earlier, by the ROLE
    # gate, and asserting that would prove the wrong thing. The region layer that
    # remains is covered where it can still be shown honestly — reads, in
    # test_scope_isolation_live.py.


@pytest.mark.asyncio
async def test_editing_a_region_stays_admin_only(session, seeded_world):
    """ADD widened; RENAME did not. Regions are a GLOBAL table — renaming one
    re-labels every account, lead and deal already filed under it."""
    from src.routers.regions import create_region, update_region
    from src.schemas.region import RegionCreate, RegionUpdate

    w = seeded_world
    sfx = uuid.uuid4().hex[:4].upper()
    created = await create_region(
        _actor(w, "org_admin"), session,
        RegionCreate(name=f"Admin Region {sfx}", code=f"AR{sfx}", default_currency="USD"),
    )
    for role in ("sales_ops", "exec", "marketing_lead"):
        with pytest.raises(PermissionDenied):
            await update_region(
                _actor(w, role), session, created.id, RegionUpdate(name="renamed"),
            )
