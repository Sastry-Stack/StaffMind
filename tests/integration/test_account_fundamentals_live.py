"""Account fundamentals — the enterprise field set a real user expects.

Compared to the D365 minimal Account form, our create/edit path was thinner
than the model: phone / website / a mailing address / a designated primary
contact didn't exist at all, and annual revenue / employees / parent account
were stored but not capturable. This closes that gap — all optional (only
name + region are required), with FK targets org-guarded (F-06).

Tombstone: keep these fields round-tripping through create + update + get.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.schemas.account import AccountCreate, AccountUpdate
from src.services.account_service import AccountService
from src.services.contact_service import ContactService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_create_persists_all_fundamentals(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(
            name=f"Northwind {uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            domain="northwind.example",
            website="https://www.northwind.example",
            phone="+1 415 555 0142",
            country="US",
            employee_count=4200,
            public_revenue_usd=Decimal("180000000"),
            revenue_band="from_50m_to_250m",
            address_street1="1 Market St",
            address_street2="Suite 400",
            address_city="San Francisco",
            address_state="CA",
            address_postal_code="94105",
            description="Evaluating a lakehouse migration off legacy reporting.",
        )
    )
    got = await svc.get(acct.id)
    assert got.website == "https://www.northwind.example"
    assert got.phone == "+1 415 555 0142"
    assert got.employee_count == 4200
    assert got.public_revenue_usd == Decimal("180000000")
    rb = got.revenue_band
    assert (rb.value if hasattr(rb, "value") else rb) == "from_50m_to_250m"
    assert got.address_street1 == "1 Market St"
    assert got.address_street2 == "Suite 400"
    assert got.address_city == "San Francisco"
    assert got.address_state == "CA"
    assert got.address_postal_code == "94105"
    assert got.description.startswith("Evaluating")


@pytest.mark.asyncio
async def test_update_sets_primary_contact_and_parent(session, seeded_world, actor_for):
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    parent = await svc.create(
        AccountCreate(name=f"Parent {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    child = await svc.create(
        AccountCreate(name=f"Child {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    contact = await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=child.id,
        first_name="Dana",
        last_name="Reyes",
        email=f"dana.{uuid.uuid4().hex[:6]}@child.example",
    )

    updated = await svc.update(
        child.id,
        AccountUpdate(primary_contact_id=contact.id, parent_account_id=parent.id),
    )
    assert updated.primary_contact_id == contact.id
    assert updated.parent_account_id == parent.id


@pytest.mark.asyncio
async def test_update_revenue_band_serializes(session, seeded_world, actor_for):
    """Regression: updating revenue_band and serializing the result must not 500.

    The service `setattr`s the payload value onto the model, but the in-memory
    attribute is only re-coerced to the RevenueBand enum on a fresh DB load —
    so `_to_response`'s `.value` hit a bare `str` and raised AttributeError
    (HTTP 500) on the save response, while a later reload looked fine. Two
    guards close it: the schema coerces the input to an enum MEMBER, and
    `_to_response` tolerates enum-or-string.
    """
    from src.routers.accounts import _to_response

    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(name=f"Banded {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )

    # The exact failing flow: update the band, then serialize the returned row.
    updated = await svc.update(acct.id, AccountUpdate(revenue_band="under_50m"))
    resp = _to_response(updated)  # pre-fix: AttributeError on a str attribute
    assert resp.revenue_band == "under_50m"

    # Defense in depth: even if a bare string reaches the serializer (any path
    # that didn't round-trip through the schema), it must not crash.
    updated.revenue_band = "over_1b"  # simulate the un-coerced in-memory state
    assert _to_response(updated).revenue_band == "over_1b"


@pytest.mark.asyncio
async def test_update_rejects_unknown_revenue_band(session, seeded_world, actor_for):
    """An unknown band is a clean validation error, never a 500."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AccountUpdate(revenue_band="mega_corp")


@pytest.mark.asyncio
async def test_primary_contact_must_be_in_org(session, seeded_world, actor_for):
    """A primary-contact FK pointing outside the org is 404-shaped (F-06)."""
    from src.core.exceptions import NotFound

    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(name=f"Guarded {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id)
    )
    with pytest.raises(NotFound):
        await svc.update(acct.id, AccountUpdate(primary_contact_id=uuid.uuid4()))
