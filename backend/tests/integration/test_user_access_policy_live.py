
from __future__ import annotations

import datetime as _dt
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

from src.core.access_policy import OWN, AccessPolicy
from src.models.user import UserRegion
from src.services import revenue_formulas as rf
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


async def _actor_for(session, user, *, resolve: bool = True) -> ActorContext:
    from src.core import tenant_state

    base = ActorContext(
        org_id=user.org_id,
        user_id=user.id,
        role=user.role.value if hasattr(user.role, "value") else str(user.role),
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
    )
    if not resolve:
        return base
    tenant_state.clear_cache()
    policy = await tenant_state.user_access_policy(user.id, user.org_id, session)
    assert policy is not None, "the resolver could not read a policy it just wrote"
    return ActorContext(
        org_id=base.org_id,
        user_id=base.user_id,
        role=base.role,
        region_id=base.region_id,
        is_restricted_partner=base.is_restricted_partner,
        access_policy=policy,
    )


@pytest_asyncio.fixture
async def restricted_rep(session, seeded_world):
    session.add(
        UserRegion(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a1.id,
            region_id=seeded_world.region_a1.id,
        )
    )
    await session.flush()
    return seeded_world.user_rep_a1


@pytest.mark.asyncio
async def test_an_unrestricted_rep_still_sees_every_region(session, seeded_world):
    from src.services.account_service import AccountService

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    assert actor.access_policy.is_unrestricted
    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    names = {a.name for a in rows}
    assert "A1 Inc" in names
    assert "A2 Inc" in names, (
        "a sales_rep with no per-user policy must still read org-wide — the "
        "2026-08-12 amendment, unchanged by this feature"
    )


@pytest.mark.asyncio
async def test_a_region_grant_narrows_a_role_that_is_not_region_scoped(
    session, seeded_world, restricted_rep
):
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    assert actor.access_policy.restricts_regions

    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    names = {a.name for a in rows}
    assert "A1 Inc" in names
    assert "A2 Inc" not in names


@pytest.mark.asyncio
async def test_the_count_agrees_with_the_rows(session, seeded_world, restricted_rep):
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    rows, total = await AccountService(session, actor).list(limit=50, offset=0)
    assert total == len(rows)


@pytest.mark.asyncio
async def test_an_out_of_scope_record_is_404_not_403(
    session, seeded_world, restricted_rep
):
    from src.core.exceptions import NotFound
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(NotFound):
        await AccountService(session, actor).get(seeded_world.account_a2.id)


@pytest.mark.asyncio
async def test_several_regions_are_all_honoured(session, seeded_world):
    from src.services.account_service import AccountService

    for region in (seeded_world.region_a1, seeded_world.region_a2):
        session.add(
            UserRegion(
                org_id=seeded_world.org_a.id,
                user_id=seeded_world.user_rep_a1.id,
                region_id=region.id,
            )
        )
    await session.flush()

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    assert len(actor.access_policy.region_ids) == 2
    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    names = {a.name for a in rows}
    assert {"A1 Inc", "A2 Inc"} <= names


@pytest.mark.asyncio
async def test_tenancy_still_holds_underneath(session, seeded_world, restricted_rep):
    from src.core.exceptions import NotFound
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(NotFound):
        await AccountService(session, actor).get(seeded_world.account_b1.id)


@pytest.mark.asyncio
async def test_creating_outside_the_granted_regions_is_refused(
    session, seeded_world, restricted_rep
):
    from src.core.exceptions import PermissionDenied
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(PermissionDenied):
        await AccountService(session, actor).create(
            AccountCreate(name=f"Outside {uuid.uuid4().hex[:6]}",
                          region_id=seeded_world.region_a2.id)
        )


@pytest.mark.asyncio
async def test_creating_inside_the_granted_regions_is_allowed(
    session, seeded_world, restricted_rep
):
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    created = await AccountService(session, actor).create(
        AccountCreate(name=f"Inside {uuid.uuid4().hex[:6]}",
                      region_id=seeded_world.region_a1.id)
    )
    assert created.region_id == seeded_world.region_a1.id


@pytest.mark.asyncio
async def test_a_foreign_key_to_an_out_of_region_account_is_refused(
    session, seeded_world, restricted_rep
):
    from src.core.exceptions import PermissionDenied
    from src.services.base import TenantScopedService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(PermissionDenied):
        await TenantScopedService(session, actor).assert_account_visible(
            seeded_world.account_a2.id
        )


@pytest.mark.asyncio
async def test_the_region_catalogue_offers_only_usable_regions(
    session, seeded_world, restricted_rep
):
    from src.routers.regions import list_regions

    actor = await _actor_for(session, restricted_rep)
    rows = await list_regions(actor, session)
    ids = {r.id for r in rows}
    assert seeded_world.region_a1.id in ids
    assert seeded_world.region_a2.id not in ids


@pytest.mark.asyncio
async def test_a_restricted_user_cannot_create_a_region(
    session, seeded_world, restricted_rep
):
    from src.core.exceptions import PermissionDenied
    from src.routers.regions import create_region
    from src.schemas.region import RegionCreate

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(PermissionDenied):
        await create_region(
            actor,
            session,
            RegionCreate(code=f"X{uuid.uuid4().hex[:3].upper()}",
                         name="Nope", default_currency="USD"),
        )


@pytest.mark.asyncio
async def test_search_is_narrowed_too(session, seeded_world, restricted_rep):
    from src.routers.search import global_search

    actor = await _actor_for(session, restricted_rep)
    result = await global_search(actor, session, q="Inc", limit_per_type=25)
    titles = {h.title for h in result.hits}

    assert "A1 Inc" in titles, "search found nothing at all; the absence below proves nothing"
    assert "A2 Inc" not in titles


@pytest.mark.asyncio
async def test_the_policy_comes_from_the_database_not_the_token(
    session, seeded_world, restricted_rep
):
    from sqlalchemy import delete

    from src.core import tenant_state

    actor = await _actor_for(session, restricted_rep)
    assert actor.access_policy.restricts_regions

    await session.execute(
        delete(UserRegion).where(UserRegion.user_id == restricted_rep.id)
    )
    await session.flush()
    await tenant_state.clear_user_access_policy(restricted_rep.id)

    actor_after = await _actor_for(session, restricted_rep)
    assert actor_after.access_policy.is_unrestricted, (
        "the policy is being read from somewhere that survived the delete — "
        "if that is the token, an administrator's change does not take effect"
    )


@pytest.mark.asyncio
async def test_an_unknown_user_resolves_restrictively(session, seeded_world):
    from src.core import tenant_state

    tenant_state.clear_cache()
    policy = await tenant_state.user_access_policy(
        uuid.uuid4(), seeded_world.org_a.id, session
    )
    assert policy == AccessPolicy(data_scope=OWN, region_ids=frozenset())


@pytest_asyncio.fixture
async def fy_targets(session, seeded_world):
    import datetime as dt

    from src.models.service_offering import ServiceOffering
    from src.models.target_bob_forecast import GtmTarget

    offering = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Test Offering",
        code=f"TO{uuid.uuid4().hex[:4].upper()}",
    )
    session.add(offering)
    await session.flush()

    fy = dt.date.today().year
    session.add_all([
        GtmTarget(
            org_id=seeded_world.org_a.id, fiscal_year=fy,
            service_offering_id=offering.id,
            target_amount=1_000_000, currency="USD",
        ),
        GtmTarget(
            org_id=seeded_world.org_a.id, fiscal_year=fy,
            service_offering_id=offering.id,
            region_id=seeded_world.region_a1.id,
            target_amount=250_000, currency="USD",
        ),
    ])
    await session.flush()
    return fy


@pytest.mark.asyncio
async def test_a_narrowed_viewer_draws_on_the_region_plan_not_the_company_one(
    session, seeded_world, restricted_rep, fy_targets
):
    from src.services.target_forecast_service import ForecastService

    actor = await _actor_for(session, restricted_rep)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 250_000, (
        "a region-confined viewer must draw on the REGION plan; "
        f"got {cum['target']} (the company plan is 1,000,000)"
    )
    assert cum["target_level"] == "region"


@pytest.mark.asyncio
async def test_no_region_plan_is_an_absence_not_the_company_number(
    session, seeded_world, fy_targets
):
    from src.services.target_forecast_service import ForecastService

    session.add(
        UserRegion(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a2.id,
            region_id=seeded_world.region_a2.id,
        )
    )
    await session.flush()

    actor = await _actor_for(session, seeded_world.user_rep_a2)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 0, (
        "the company plan leaked into a region-confined view; "
        "attainment would be measured against everybody's quota"
    )
    assert cum["coverage"] is None
    assert rf.attainment(cum["won_to_date"], cum["target"]) is None


@pytest.mark.asyncio
async def test_an_unrestricted_viewer_still_sees_the_company_plan(
    session, seeded_world, fy_targets
):
    from src.services.target_forecast_service import ForecastService

    actor = await _actor_for(session, seeded_world.user_exec_a)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 1_000_000
    assert cum["target_level"] == "company"


@pytest.mark.asyncio
async def test_a_plan_covering_only_some_visible_regions_is_an_absence(
    session, seeded_world, fy_targets
):
    from src.services.target_forecast_service import ForecastService

    for region in (seeded_world.region_a1, seeded_world.region_a2):
        session.add(
            UserRegion(
                org_id=seeded_world.org_a.id,
                user_id=seeded_world.user_rep_a1.id,
                region_id=region.id,
            )
        )
    await session.flush()

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 0, (
        "A1's 250,000 plan was used as the denominator for wins from A1 AND "
        "A2 — attainment would read higher than it is"
    )


@pytest.mark.asyncio
async def test_a_plan_covering_every_visible_region_is_used(
    session, seeded_world, fy_targets
):
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import ForecastService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id)
            .limit(1)
        )
    ).scalar_one()
    session.add(
        GtmTarget(
            org_id=seeded_world.org_a.id, fiscal_year=fy_targets,
            service_offering_id=offering_id,
            region_id=seeded_world.region_a2.id,
            target_amount=150_000, currency="USD",
        )
    )
    for region in (seeded_world.region_a1, seeded_world.region_a2):
        session.add(
            UserRegion(
                org_id=seeded_world.org_a.id,
                user_id=seeded_world.user_rep_a1.id,
                region_id=region.id,
            )
        )
    await session.flush()

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 400_000, "250,000 (A1) + 150,000 (A2)"


@pytest_asyncio.fixture
async def own_only_rep(session, seeded_world):
    seeded_world.user_rep_a1.data_scope = OWN
    await session.flush()
    return seeded_world.user_rep_a1


@pytest.mark.asyncio
async def test_own_records_hides_other_peoples_rows(
    session, seeded_world, own_only_rep
):
    from src.services.account_service import AccountService

    actor = await _actor_for(session, own_only_rep)
    assert actor.access_policy.restricts_to_own

    rows, total = await AccountService(session, actor).list(limit=50, offset=0)
    names = {a.name for a in rows}
    assert "A1 Inc" in names
    assert "A2 Inc" not in names
    assert total == len(rows), "the count must narrow with the page"


@pytest.mark.asyncio
async def test_somebody_elses_record_is_404(session, seeded_world, own_only_rep):
    from src.core.exceptions import NotFound
    from src.services.account_service import AccountService

    actor = await _actor_for(session, own_only_rep)
    with pytest.raises(NotFound):
        await AccountService(session, actor).get(seeded_world.account_a2.id)


@pytest.mark.asyncio
async def test_an_unowned_record_is_invisible(session, seeded_world, own_only_rep):
    from src.models.account import Account
    from src.services.account_service import AccountService

    session.add(
        Account(
            org_id=seeded_world.org_a.id, name="Nobody Owns Me",
            normalized_name="nobody owns me",
            region_id=seeded_world.region_a1.id, owner_user_id=None,
        )
    )
    await session.flush()

    actor = await _actor_for(session, own_only_rep)
    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    assert "Nobody Owns Me" not in {a.name for a in rows}


@pytest.mark.asyncio
async def test_ownership_does_not_gate_foreign_keys(
    session, seeded_world, own_only_rep
):
    from src.services.base import TenantScopedService

    actor = await _actor_for(session, own_only_rep)
    await TenantScopedService(session, actor).assert_account_visible(
        seeded_world.account_a2.id
    )


@pytest.mark.asyncio
async def test_search_is_narrowed_by_ownership(
    session, seeded_world, own_only_rep
):
    from src.routers.search import global_search

    actor = await _actor_for(session, own_only_rep)
    result = await global_search(actor, session, q="Inc", limit_per_type=25)
    titles = {h.title for h in result.hits}
    assert "A1 Inc" in titles, "search returned nothing; the absence below proves nothing"
    assert "A2 Inc" not in titles


@pytest.mark.asyncio
async def test_the_plan_narrows_with_the_person(
    session, seeded_world, own_only_rep, fy_targets
):
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import ForecastService

    actor = await _actor_for(session, own_only_rep)
    cum = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum["target"] == 0, "the company plan leaked into a one-person view"
    assert cum["target_level"] == "salesperson"

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()
    session.add(
        GtmTarget(
            org_id=seeded_world.org_a.id, fiscal_year=fy_targets,
            service_offering_id=offering_id,
            salesperson_user_id=own_only_rep.id,
            target_amount=90_000, currency="USD",
        )
    )
    await session.flush()

    cum2 = await ForecastService(session, actor).cumulative_forecast(
        fiscal_year=fy_targets
    )
    assert cum2["target"] == 90_000, "their own plan must be used once it exists"


@pytest.mark.asyncio
async def test_both_layers_compose(session, seeded_world, own_only_rep):
    from src.services.account_service import AccountService

    session.add(
        UserRegion(
            org_id=seeded_world.org_a.id, user_id=own_only_rep.id,
            region_id=seeded_world.region_a2.id,
        )
    )
    await session.flush()

    actor = await _actor_for(session, own_only_rep)
    assert actor.access_policy.restricts_to_own
    assert actor.access_policy.restricts_regions

    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    assert {a.name for a in rows} == set()


@pytest.mark.asyncio
async def test_an_unrestricted_user_is_untouched_by_any_of_this(
    session, seeded_world
):
    from src.services.account_service import AccountService

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    assert actor.access_policy.is_unrestricted
    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    assert {"A1 Inc", "A2 Inc"} <= {a.name for a in rows}


@pytest_asyncio.fixture
async def region_manager(session, seeded_world):
    from src.models.user import UserRole

    mgr = seeded_world.user_rep_a1
    mgr.role = UserRole.SALES_MANAGER
    session.add(
        UserRegion(
            org_id=seeded_world.org_a.id, user_id=mgr.id,
            region_id=seeded_world.region_a1.id,
        )
    )
    await session.flush()
    return mgr


@pytest.mark.asyncio
async def test_a_confined_manager_may_write_their_own_regions_plan(
    session, seeded_world, region_manager, fy_targets
):
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()

    actor = await _actor_for(session, region_manager)
    row = await TargetService(session, actor).upsert_target(
        fiscal_year=fy_targets, service_offering_id=offering_id,
        salesperson_user_id=None, region_id=seeded_world.region_a1.id,
        target_amount=Decimal("300000"), currency="USD",
    )
    assert row.region_id == seeded_world.region_a1.id


@pytest.mark.asyncio
async def test_a_confined_manager_cannot_write_another_regions_plan(
    session, seeded_world, region_manager, fy_targets
):
    from src.core.exceptions import PermissionDenied
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()

    actor = await _actor_for(session, region_manager)
    with pytest.raises(PermissionDenied):
        await TargetService(session, actor).upsert_target(
            fiscal_year=fy_targets, service_offering_id=offering_id,
            salesperson_user_id=None, region_id=seeded_world.region_a2.id,
            target_amount=Decimal("999999"), currency="USD",
        )


@pytest.mark.asyncio
async def test_a_confined_manager_cannot_touch_the_company_plan(
    session, seeded_world, region_manager, fy_targets
):
    from src.core.exceptions import PermissionDenied
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()

    actor = await _actor_for(session, region_manager)
    with pytest.raises(PermissionDenied):
        await TargetService(session, actor).upsert_target(
            fiscal_year=fy_targets, service_offering_id=offering_id,
            salesperson_user_id=None, region_id=None,
            target_amount=Decimal("999999"), currency="USD",
        )


@pytest.mark.asyncio
async def test_deleting_another_regions_plan_is_refused(
    session, seeded_world, region_manager, fy_targets
):
    from src.core.exceptions import PermissionDenied
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    other = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget)
            .where(GtmTarget.org_id == seeded_world.org_a.id)
            .where(GtmTarget.region_id == seeded_world.region_a1.id)
            .limit(1)
        )
    ).scalar_one()
    other.region_id = seeded_world.region_a2.id
    await session.flush()

    actor = await _actor_for(session, region_manager)
    with pytest.raises(PermissionDenied):
        await TargetService(session, actor).delete_target(target_id=other.id)


@pytest.mark.asyncio
async def test_an_unrestricted_manager_writes_targets_as_before(
    session, seeded_world, fy_targets
):
    from src.models.target_bob_forecast import GtmTarget
    from src.models.user import UserRole
    from src.services.target_forecast_service import TargetService

    mgr = seeded_world.user_rep_a2
    mgr.role = UserRole.SALES_MANAGER
    await session.flush()

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()

    actor = await _actor_for(session, mgr)
    assert actor.access_policy.is_unrestricted
    row = await TargetService(session, actor).upsert_target(
        fiscal_year=fy_targets, service_offering_id=offering_id,
        salesperson_user_id=None, region_id=None,
        target_amount=Decimal("1234000"), currency="USD",
    )
    assert row.target_amount == Decimal("1234000")


@pytest_asyncio.fixture
async def four_entities(session, seeded_world):
    from src.models.contact import Contact
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity, OppStage
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    offering = ServiceOffering(
        org_id=w.org_a.id, name="Sweep Offering",
        code=f"SW{uuid.uuid4().hex[:4].upper()}",
    )
    session.add(offering)
    await session.flush()

    session.add_all([
        Lead(org_id=w.org_a.id, subject="Lead Mine", region_id=w.region_a1.id,
             owner_user_id=w.user_rep_a1.id, account_id=w.account_a1.id),
        Lead(org_id=w.org_a.id, subject="Lead Theirs", region_id=w.region_a2.id,
             owner_user_id=w.user_rep_a2.id, account_id=w.account_a2.id),
        Opportunity(org_id=w.org_a.id, name="Opp Mine", region_id=w.region_a1.id,
                    short_id=f"OPP-{uuid.uuid4().hex[:8].upper()}",
                    service_offering_id=offering.id, stage=OppStage.QUALIFYING,
                    stage_changed_at=_dt.datetime.now(_dt.UTC),
                    tcv_amount=1000, tcv_currency="USD",
                    owner_user_id=w.user_rep_a1.id, account_id=w.account_a1.id),
        Opportunity(org_id=w.org_a.id, name="Opp Theirs", region_id=w.region_a2.id,
                    short_id=f"OPP-{uuid.uuid4().hex[:8].upper()}",
                    service_offering_id=offering.id, stage=OppStage.QUALIFYING,
                    stage_changed_at=_dt.datetime.now(_dt.UTC),
                    tcv_amount=1000, tcv_currency="USD",
                    owner_user_id=w.user_rep_a2.id, account_id=w.account_a2.id),
        Contact(org_id=w.org_a.id, first_name="Contact", last_name="Mine",
                account_id=w.account_a1.id, owner_user_id=w.user_rep_a1.id),
        Contact(org_id=w.org_a.id, first_name="Contact", last_name="Theirs",
                account_id=w.account_a2.id, owner_user_id=w.user_rep_a2.id),
    ])
    await session.flush()


def _label(row) -> str:
    get = row.get if isinstance(row, dict) else lambda k: getattr(row, k, None)
    for key in ("name", "subject"):
        if get(key):
            return str(get(key))
    label = f"{get('first_name') or ''} {get('last_name') or ''}".strip()
    assert label, f"could not label a {type(row).__name__} row: {row!r}"
    return label


async def _list_of(kind: str, session, actor):
    if kind == "accounts":
        from src.services.account_service import AccountService
        return await AccountService(session, actor).list(limit=50, offset=0)
    if kind == "leads":
        from src.services.lead_service import LeadService
        return await LeadService(session, actor).list(limit=50, offset=0)
    if kind == "opportunities":
        from src.services.opportunity_service import OpportunityService
        return await OpportunityService(session, actor).list(limit=50, offset=0)
    from src.services.contact_service import ContactService
    return await ContactService(session, actor).list(limit=50, offset=0)


ENTITIES = ["accounts", "leads", "opportunities", "contacts"]
MINE = {"accounts": "A1 Inc", "leads": "Lead Mine",
        "opportunities": "Opp Mine", "contacts": "Contact Mine"}
THEIRS = {"accounts": "A2 Inc", "leads": "Lead Theirs",
          "opportunities": "Opp Theirs", "contacts": "Contact Theirs"}


@pytest.mark.parametrize("kind", ENTITIES)
@pytest.mark.asyncio
async def test_region_grant_narrows_every_entity(
    session, seeded_world, restricted_rep, four_entities, kind
):
    actor = await _actor_for(session, restricted_rep)
    rows, total = await _list_of(kind, session, actor)
    labels = {_label(r) for r in rows}
    assert MINE[kind] in labels, f"{kind}: the in-scope row vanished too"
    assert THEIRS[kind] not in labels, f"{kind}: an out-of-region row leaked"
    assert total == len(rows), f"{kind}: the count disagrees with the page"


@pytest.mark.parametrize("kind", ENTITIES)
@pytest.mark.asyncio
async def test_own_records_narrows_every_entity(
    session, seeded_world, own_only_rep, four_entities, kind
):
    actor = await _actor_for(session, own_only_rep)
    rows, total = await _list_of(kind, session, actor)
    labels = {_label(r) for r in rows}
    assert MINE[kind] in labels, f"{kind}: the actor's own row vanished"
    assert THEIRS[kind] not in labels, f"{kind}: somebody else's row leaked"
    assert total == len(rows), f"{kind}: the count disagrees with the page"


@pytest.mark.parametrize("kind", ENTITIES)
@pytest.mark.asyncio
async def test_an_unrestricted_actor_sees_both_on_every_entity(
    session, seeded_world, four_entities, kind
):
    actor = await _actor_for(session, seeded_world.user_rep_a1)
    rows, _ = await _list_of(kind, session, actor)
    labels = {_label(r) for r in rows}
    assert {MINE[kind], THEIRS[kind]} <= labels, (
        f"{kind}: an unrestricted actor cannot see both rows, so the "
        "narrowing tests above prove nothing"
    )


@pytest.mark.asyncio
async def test_a_confined_manager_may_write_a_plan_for_a_rep_in_their_region(
    session, seeded_world, region_manager, fy_targets
):
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()
    actor = await _actor_for(session, region_manager)
    svc = TargetService(session, actor)

    row = await svc.upsert_target(
        fiscal_year=fy_targets, service_offering_id=offering_id,
        salesperson_user_id=seeded_world.user_pre_sales_a1.id, region_id=None,
        target_amount=Decimal("50000"), currency="USD",
    )
    assert row.salesperson_user_id == seeded_world.user_pre_sales_a1.id


@pytest.mark.asyncio
async def test_a_confined_manager_cannot_write_a_plan_for_a_rep_elsewhere(
    session, seeded_world, region_manager, fy_targets
):
    from src.core.exceptions import PermissionDenied
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    offering_id = (
        await session.execute(
            __import__("sqlalchemy").select(GtmTarget.service_offering_id)
            .where(GtmTarget.org_id == seeded_world.org_a.id).limit(1)
        )
    ).scalar_one()
    actor = await _actor_for(session, region_manager)
    with pytest.raises(PermissionDenied):
        await TargetService(session, actor).upsert_target(
            fiscal_year=fy_targets, service_offering_id=offering_id,
            salesperson_user_id=seeded_world.user_pre_sales_a2.id,
            region_id=None,
            target_amount=Decimal("50000"), currency="USD",
        )


@pytest.mark.asyncio
async def test_the_account_kpi_deck_is_scoped_like_the_grid_it_sits_above(
    session, seeded_world, restricted_rep
):
    from src.models.activity_transcript import Activity, ActivityType
    from src.models.contact import Contact
    from src.services.entity_kpis_service import EntityKpisService

    now = _dt.datetime.now(_dt.UTC)
    for acct, tag in (
        (seeded_world.account_a1, "a1"),
        (seeded_world.account_a2, "a2"),
    ):
        session.add(
            Contact(
                org_id=seeded_world.org_a.id,
                account_id=acct.id,
                first_name="Person",
                last_name=tag.upper(),
                email=f"person.{tag}@example.com",
                owner_user_id=acct.owner_user_id,
            )
        )
        session.add(
            Activity(
                org_id=seeded_world.org_a.id,
                account_id=acct.id,
                activity_type=ActivityType.CALL,
                subject=f"call {tag}",
                occurred_at=now - _dt.timedelta(days=2),
            )
        )
    await session.flush()

    actor = await _actor_for(session, restricted_rep)
    deck = await EntityKpisService(session, actor).accounts()

    assert deck["total"] == 1, "control — the account tile was already scoped"
    assert deck["contacts"] == 1, (
        "the contacts tile counted every contact in the org; a user who can "
        "see one region must not be told the size of the whole book"
    )
    assert deck["active_last_30d"] == 1, (
        "'accounts with activity' counted accounts this user cannot open"
    )


@pytest.mark.asyncio
async def test_the_account_kpi_deck_still_counts_everything_unrestricted(
    session, seeded_world
):
    from src.models.activity_transcript import Activity, ActivityType
    from src.models.contact import Contact
    from src.services.entity_kpis_service import EntityKpisService

    now = _dt.datetime.now(_dt.UTC)
    for acct, tag in (
        (seeded_world.account_a1, "a1"),
        (seeded_world.account_a2, "a2"),
    ):
        session.add(
            Contact(
                org_id=seeded_world.org_a.id,
                account_id=acct.id,
                first_name="Person",
                last_name=tag.upper(),
                email=f"person.{tag}@example.com",
                owner_user_id=acct.owner_user_id,
            )
        )
        session.add(
            Activity(
                org_id=seeded_world.org_a.id,
                account_id=acct.id,
                activity_type=ActivityType.CALL,
                subject=f"call {tag}",
                occurred_at=now - _dt.timedelta(days=2),
            )
        )
    await session.flush()

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    assert actor.access_policy.is_unrestricted
    deck = await EntityKpisService(session, actor).accounts()

    assert deck["total"] == 2
    assert deck["contacts"] == 2
    assert deck["active_last_30d"] == 2


@pytest.mark.asyncio
async def test_the_account_kpi_deck_narrows_to_own_records_too(
    session, seeded_world, own_only_rep
):
    from src.models.contact import Contact
    from src.services.entity_kpis_service import EntityKpisService

    session.add(
        Contact(
            org_id=seeded_world.org_a.id,
            account_id=seeded_world.account_a1.id,
            first_name="Mine",
            last_name="Contact",
            email="mine@example.com",
            owner_user_id=own_only_rep.id,
        )
    )
    session.add(
        Contact(
            org_id=seeded_world.org_a.id,
            account_id=seeded_world.account_a1.id,
            first_name="Theirs",
            last_name="Contact",
            email="theirs@example.com",
            owner_user_id=seeded_world.user_rep_a2.id,
        )
    )
    await session.flush()

    actor = await _actor_for(session, own_only_rep)
    assert actor.access_policy.restricts_to_own
    deck = await EntityKpisService(session, actor).accounts()

    assert deck["contacts"] == 1, "an own-records user counted other people's contacts"
