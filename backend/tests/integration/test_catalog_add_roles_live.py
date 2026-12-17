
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


def test_catalog_create_roles_excludes_external_and_system_actors():
    assert "restricted_partner" not in CATALOG_CREATE_ROLES
    assert "delivery_pmo_system" not in CATALOG_CREATE_ROLES
    for role in ("sales_rep", "sales_manager", "exec", "org_admin", "super_admin"):
        assert role in CATALOG_CREATE_ROLES, role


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
    w = seeded_world
    with pytest.raises(PermissionDenied) as ei:
        await create_service_offering(
            _actor(w, "delivery_pmo_user"), session,
            ServiceOfferingCreate(code=f"PM{uuid.uuid4().hex[:6].upper()}", name="PMO offering"),
        )
    msg = str(ei.value)
    assert "service offering" in msg.lower()
    assert "delivery_pmo_user" not in msg, "raw role literal leaked into the message"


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


def test_region_create_roles_excludes_every_region_locked_role():
    from src.services.base import REGION_CREATE_ROLES, REGION_SCOPED_ROLES

    assert not (set(REGION_CREATE_ROLES) & set(REGION_SCOPED_ROLES)), (
        "a region-locked role must never be able to create a region it "
        "could not then file anything under"
    )
    for role in ("sales_rep", "sales_manager", "exec", "sales_ops",
                 "marketing_lead", "org_admin", "super_admin"):
        assert role in REGION_CREATE_ROLES, role
    for role in ("pre_sales", "restricted_partner"):
        assert role not in REGION_CREATE_ROLES, role


@pytest.mark.asyncio
async def test_a_sales_rep_can_now_add_a_region(session, seeded_world):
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
    from src.models.lead_source import LeadSource
    from src.services.lead_service import LeadService

    w = seeded_world
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()

    rep = _actor(w, "sales_rep")
    lead = await LeadService(session, rep).create(
        subject="Cross-region lead", source_channel=code,
        region_id=w.region_a2.id, company_name="Elsewhere Ltd",
    )
    assert lead.region_id == w.region_a2.id
    assert (await LeadService(session, rep).get(lead.id)).id == lead.id


@pytest.mark.asyncio
async def test_editing_a_region_stays_admin_only(session, seeded_world):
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
