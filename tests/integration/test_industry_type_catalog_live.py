"""Industry Type is a catalog, not a free-text box (UAT fix 2026-08-25).

The UAT ask: "While creating an Account, the Industry Type field should be a
searchable dropdown. If the required industry is not available, the user
should have an option to add a new Industry Type."

What has to hold for that to be true, and stay true:
  * the catalog self-heals (an empty table seeds the standard taxonomy), or
    the dropdown is empty on a fresh install;
  * names dedupe CASE-INSENSITIVELY — the entire reason the catalog replaced
    free text was that "Healthcare" and "healthcare" were two different
    values nobody could group or report on;
  * an account's industry round-trips as a resolved NAME on the API while the
    column stores an id;
  * adding one is open to the roles that capture records (a missing industry
    must never be a dead end), while renaming/removing stays admin-only
    because it relabels every account already filed under it;
  * an industry still referenced by an account cannot be deleted out from
    under it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.core.exceptions import Conflict, PermissionDenied
from src.models.industry_type import IndustryType
from src.schemas.account import AccountCreate, AccountUpdate
from src.schemas.industry_type import IndustryTypeCreate, IndustryTypeUpdate
from src.services.account_service import AccountService
from src.services.industry_type_resolver import (
    industry_name,
    industry_names,
    resolve_industry_type_id,
)

pytestmark = pytest.mark.integration


async def _seeded(session):
    from src.services.org_provisioning_service import ensure_default_industry_types

    await ensure_default_industry_types(session)
    await session.flush()


@pytest.mark.asyncio
async def test_catalog_self_heals_so_the_dropdown_is_never_empty(session):
    """A fresh install must not show an empty industry dropdown."""
    await _seeded(session)
    count = (
        await session.execute(select(func.count()).select_from(IndustryType))
    ).scalar_one()
    assert count > 20, "the standard taxonomy should be seeded"
    # Called twice, seeds once — it must be safe on every read.
    await _seeded(session)
    again = (
        await session.execute(select(func.count()).select_from(IndustryType))
    ).scalar_one()
    assert again == count


@pytest.mark.asyncio
async def test_the_same_industry_typed_two_ways_is_one_row(session):
    """THE bug this fix exists to prevent. Free text let "Healthcare" and
    "healthcare" coexist; a catalog that allowed that would have solved
    nothing."""
    a = await resolve_industry_type_id(session, "Renewable Energy")
    b = await resolve_industry_type_id(session, "renewable energy")
    c = await resolve_industry_type_id(session, "  RENEWABLE ENERGY  ")
    assert a == b == c
    rows = (
        await session.execute(
            select(func.count()).select_from(IndustryType)
            .where(IndustryType.name.ilike("renewable energy"))
        )
    ).scalar_one()
    assert rows == 1


@pytest.mark.asyncio
async def test_an_unstated_industry_stays_unstated(session):
    """A blank column must never become an invented industry."""
    assert await resolve_industry_type_id(session, None) is None
    assert await resolve_industry_type_id(session, "") is None
    assert await resolve_industry_type_id(session, "   ") is None


@pytest.mark.asyncio
async def test_account_industry_round_trips_as_a_name(
    session, seeded_world, actor_for
):
    """The column stores an id; every reader still sees a name."""
    w = seeded_world
    industry_id = await resolve_industry_type_id(session, "Financial Services")
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(
            name=f"Roundtrip {uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            industry_type_id=industry_id,
        )
    )
    got = await svc.get(acct.id)
    assert got.industry_type_id == industry_id
    assert await industry_name(session, got.industry_type_id) == "Financial Services"
    # Batch resolution is what the list endpoint uses — same answer, no N+1.
    assert (await industry_names(session, [industry_id]))[industry_id] == "Financial Services"


@pytest.mark.asyncio
async def test_industry_can_be_changed_and_cleared(session, seeded_world, actor_for):
    """The column is nullable, so "no industry" has to be reachable — picking
    the blank option in the grid must clear it, not be silently ignored."""
    w = seeded_world
    svc = AccountService(session, actor_for(w.user_rep_a1))
    first = await resolve_industry_type_id(session, "Retail")
    second = await resolve_industry_type_id(session, "Manufacturing")
    acct = await svc.create(
        AccountCreate(
            name=f"Switch {uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            industry_type_id=first,
        )
    )
    await svc.update(acct.id, AccountUpdate(industry_type_id=second))
    assert (await svc.get(acct.id)).industry_type_id == second
    await svc.update(acct.id, AccountUpdate(industry_type_id=None))
    assert (await svc.get(acct.id)).industry_type_id is None


@pytest.mark.asyncio
async def test_keyword_search_still_finds_an_account_by_its_industry(
    session, seeded_world, actor_for
):
    """Free text made this a plain column LIKE. It must keep working through
    the FK, or the fix would have quietly removed a search capability."""
    w = seeded_world
    uniq = f"Cryogenics{uuid.uuid4().hex[:6]}"
    industry_id = await resolve_industry_type_id(session, uniq)
    svc = AccountService(session, actor_for(w.user_rep_a1))
    acct = await svc.create(
        AccountCreate(
            name=f"Hidden {uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            industry_type_id=industry_id,
        )
    )
    found, total = await svc.list(q=uniq, limit=50)
    assert total >= 1
    assert acct.id in {a.id for a in found}


def _actor(w, role: str):
    """Synthesize an actor at `role` — the same pattern
    test_catalog_add_roles_live.py uses, because these gates live in the
    router, not in a service."""
    from src.services.base import ActorContext

    u = w.user_rep_a1
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=role,
        region_id=u.region_id, is_restricted_partner=(role == "restricted_partner"),
    )


@pytest.mark.asyncio
async def test_adding_an_industry_is_open_to_the_people_who_capture_records(
    session, seeded_world
):
    """A rep who cannot add the industry in front of them is exactly the dead
    end this fix removes."""
    from src.routers.industry_types import create_industry_type

    w = seeded_world
    name = f"Marine Services {uuid.uuid4().hex[:6]}"
    resp = await create_industry_type(
        _actor(w, "sales_rep"), session, IndustryTypeCreate(name=name)
    )
    assert resp.name == name
    assert resp.is_active is True


@pytest.mark.asyncio
async def test_an_external_partner_cannot_extend_the_shared_catalog(
    session, seeded_world
):
    """The list is the org's own; an account-scoped external actor does not
    get to add to it (mirrors the service-offering / lead-source split)."""
    from src.routers.industry_types import create_industry_type

    w = seeded_world
    with pytest.raises(PermissionDenied):
        await create_industry_type(
            _actor(w, "restricted_partner"), session,
            IndustryTypeCreate(name=f"Partner {uuid.uuid4().hex[:6]}"),
        )


@pytest.mark.asyncio
async def test_a_duplicate_add_is_refused_and_names_the_existing_row(
    session, seeded_world
):
    """Two rows differing only by case is the thing being prevented — the
    refusal names the row that already exists so the UI can point at it."""
    from src.routers.industry_types import create_industry_type

    w = seeded_world
    name = f"Hydrogen {uuid.uuid4().hex[:6]}"
    await create_industry_type(
        _actor(w, "org_admin"), session, IndustryTypeCreate(name=name)
    )
    with pytest.raises(Conflict) as err:
        await create_industry_type(
            _actor(w, "org_admin"), session, IndustryTypeCreate(name=name.lower())
        )
    assert name in str(err.value)


@pytest.mark.asyncio
async def test_renaming_stays_admin_only(session, seeded_world):
    """A rename relabels every account already filed under it — a different
    act from adding a row, so it carries a narrower gate."""
    from src.routers.industry_types import create_industry_type, update_industry_type

    w = seeded_world
    created = await create_industry_type(
        _actor(w, "org_admin"), session,
        IndustryTypeCreate(name=f"Agritech {uuid.uuid4().hex[:6]}"),
    )

    with pytest.raises(PermissionDenied):
        await update_industry_type(
            _actor(w, "sales_rep"), session, created.id,
            IndustryTypeUpdate(name="Nope"),
        )

    patched = await update_industry_type(
        _actor(w, "org_admin"), session, created.id,
        IndustryTypeUpdate(is_active=False),
    )
    assert patched.is_active is False


@pytest.mark.asyncio
async def test_an_industry_in_use_cannot_be_deleted(
    session, seeded_world, actor_for
):
    """Deleting one out from under an account would blank a field nobody
    touched. Refuse, and name what is holding it."""
    from src.routers.industry_types import delete_industry_type

    w = seeded_world
    industry_id = await resolve_industry_type_id(session, f"Foundry {uuid.uuid4().hex[:6]}")
    acct = await AccountService(session, actor_for(w.user_rep_a1)).create(
        AccountCreate(
            name=f"InUse {uuid.uuid4().hex[:6]}",
            region_id=w.region_a1.id,
            industry_type_id=industry_id,
        )
    )
    await session.flush()

    with pytest.raises(Conflict) as err:
        await delete_industry_type(_actor(w, "org_admin"), session, industry_id)
    assert acct.name in str(err.value.details) or "still reference it" in str(err.value)


@pytest.mark.asyncio
async def test_an_unused_industry_can_be_deleted(session, seeded_world):
    """The in-use guard must not become a blanket ban — config cleanup of a
    row nothing references is still allowed (catalog convention)."""
    from src.routers.industry_types import delete_industry_type

    w = seeded_world
    unused = await resolve_industry_type_id(session, f"Unused {uuid.uuid4().hex[:6]}")
    await delete_industry_type(_actor(w, "org_admin"), session, unused)
    gone = (
        await session.execute(select(IndustryType).where(IndustryType.id == unused))
    ).scalar_one_or_none()
    assert gone is None
