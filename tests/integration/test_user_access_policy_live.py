"""Per-user data access, driven against a real database.

WHY THIS TIER AND NOT A UNIT TEST
---------------------------------
The rules themselves are pinned in `tests/test_access_policy_rules.py`, which
is pure. What cannot be pinned there is the thing that actually matters: that
the rule reaches every query. Region scoping is applied at roughly seventy
points — 41 through `apply_region_scope`, the rest hand-rolled in joins, raw
SQL and routers — and the failure mode is not a wrong answer from the helper,
it is one query that never asked it.

So these tests restrict a real user and then READ, through the same services
the API calls, asserting on rows returned rather than on source text (H-10).

A note on the actor: `access_policy` is deliberately NOT a token claim, so
these tests build it the way `core/deps.py` does — resolved from the database
rather than asserted by the caller. A test that hand-waves the policy onto an
ActorContext would pass even if the resolver were deleted.
"""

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
    """An actor for `user`, with the policy RESOLVED from the database.

    Mirrors `_resolve_actor`: claims from the row, policy from a live read. The
    `resolve=False` form is the control — the same user with no policy applied,
    which is what every actor looked like before this feature.
    """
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
    # Read straight through the resolver's database half. The cache is bypassed
    # by clearing it first: a test must not pass because a previous one warmed
    # Redis with the answer it wanted.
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
    """`user_rep_a1` — a SALES_REP, a role that is NOT region-scoped — narrowed
    by an administrator to region A1 only.

    The role matters: `sales_rep` reads org-wide since the 2026-08-12
    amendment, so any narrowing observed here can only have come from the
    per-user grant. Using `pre_sales` would prove nothing, because its role
    already scopes it.
    """
    session.add(
        UserRegion(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a1.id,
            region_id=seeded_world.region_a1.id,
        )
    )
    await session.flush()
    return seeded_world.user_rep_a1


# ----------------------------------------------------------- the control


@pytest.mark.asyncio
async def test_an_unrestricted_rep_still_sees_every_region(session, seeded_world):
    """THE REGRESSION GUARD, and it runs first on purpose.

    Everything below asserts that a restriction narrows. This asserts that the
    absence of one does not — which is what makes the migration a no-op for
    every user already in the system. If this fails, the feature has quietly
    become mandatory.
    """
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


# ------------------------------------------------------- the region layer


@pytest.mark.asyncio
async def test_a_region_grant_narrows_a_role_that_is_not_region_scoped(
    session, seeded_world, restricted_rep
):
    """THE test of this file. `sales_rep` reads org-wide by role; the grant is
    the only thing that can be narrowing this."""
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    assert actor.access_policy.restricts_regions

    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    names = {a.name for a in rows}
    assert "A1 Inc" in names
    assert "A2 Inc" not in names


@pytest.mark.asyncio
async def test_the_count_agrees_with_the_rows(session, seeded_world, restricted_rep):
    """A scoped list and its total are built by two different statements, and
    a filter applied to one but not the other gives a page of three rows over
    the words "15 results"."""
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    rows, total = await AccountService(session, actor).list(limit=50, offset=0)
    assert total == len(rows)


@pytest.mark.asyncio
async def test_an_out_of_scope_record_is_404_not_403(
    session, seeded_world, restricted_rep
):
    """FR-SEC-13. A 403 confirms the row exists, which is an answer the caller
    is not entitled to."""
    from src.core.exceptions import NotFound
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(NotFound):
        await AccountService(session, actor).get(seeded_world.account_a2.id)


@pytest.mark.asyncio
async def test_several_regions_are_all_honoured(session, seeded_world):
    """"One or more regions" — the plural half. A grant of BOTH regions must
    read like no grant at all, which is what proves the predicate is a set
    membership and not a first-row comparison."""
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
    """The region layer is ON TOP of tenancy, never instead of it. Granting a
    region must not become a way to reach another organisation."""
    from src.core.exceptions import NotFound
    from src.services.account_service import AccountService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(NotFound):
        await AccountService(session, actor).get(seeded_world.account_b1.id)


# -------------------------------------------------------------- the writes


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
    """The other half, and the one that stops this being a lockout: a
    restriction must leave the person able to do their job."""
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
    """The shared write-side guard (`assert_account_visible`) must read the
    grant too — otherwise a record invisible in every list is still reachable
    as a foreign key."""
    from src.core.exceptions import PermissionDenied
    from src.services.base import TenantScopedService

    actor = await _actor_for(session, restricted_rep)
    with pytest.raises(PermissionDenied):
        await TenantScopedService(session, actor).assert_account_visible(
            seeded_world.account_a2.id
        )


# ------------------------------------------------------- reach: other surfaces


@pytest.mark.asyncio
async def test_the_region_catalogue_offers_only_usable_regions(
    session, seeded_world, restricted_rep
):
    """A picker that offers a region the save will refuse is a trap, and a grid
    facet that offers one is a filter that can only return nothing."""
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
    """The same reasoning `REGION_CREATE_ROLES` already encodes, followed down
    to the individual: a region they could not file under."""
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
    """Search builds its queries in the ROUTER, with five inline copies of the
    region rule. It is the surface most likely to be left behind, and a search
    box that finds what the grid hides is the same leak by another door."""
    from src.routers.search import global_search

    actor = await _actor_for(session, restricted_rep)
    result = await global_search(actor, session, q="Inc", limit_per_type=25)
    titles = {h.title for h in result.hits}

    # BOTH directions. Asserting only the absence would pass just as well if
    # search returned nothing at all, or if the result shape changed and the
    # names stopped being read — which is the way a negative-only test rots
    # into one that cannot fail.
    assert "A1 Inc" in titles, "search found nothing at all; the absence below proves nothing"
    assert "A2 Inc" not in titles


# ------------------------------------------------------------ the resolver


@pytest.mark.asyncio
async def test_the_policy_comes_from_the_database_not_the_token(
    session, seeded_world, restricted_rep
):
    """The property the whole design rests on.

    An administrator's change has to bite on the user's NEXT request, not at
    their next sign-in. Nothing here re-issues a token; the grant is removed
    and the very next resolve must already reflect it.
    """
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
    """A token naming a user id that is not in the org it claims. The approval
    gate refuses this case first, so this is defence in depth — but the answer
    must never be `UNRESTRICTED`."""
    from src.core import tenant_state

    tenant_state.clear_cache()
    policy = await tenant_state.user_access_policy(
        uuid.uuid4(), seeded_world.org_a.id, session
    )
    assert policy == AccessPolicy(data_scope=OWN, region_ids=frozenset())


# ---------------------------------------------- targets at a narrowed scope


@pytest_asyncio.fixture
async def fy_targets(session, seeded_world):
    """A company-level plan and a region-level plan for region A1.

    Both exist on purpose: the point of §F.2 is that these are DIFFERENT
    levels, and a viewer confined to a region draws on the region one or on
    nothing — never on the company number scaled down.
    """
    import datetime as dt

    from src.models.service_offering import ServiceOffering
    from src.models.target_bob_forecast import GtmTarget

    # `gtm_targets.service_offering_id` is NOT NULL, so a plan always hangs
    # off an offering. The seeded world has none; one is enough, and both
    # targets share it so the only thing differing between them is LEVEL.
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
    """THE ATTAINMENT BUG, pinned.

    Every other figure narrows to the viewer's regions. If the target does
    not, attainment becomes their regions' wins over EVERYBODY's quota — a
    number whose numerator and denominator have different scopes, and nothing
    on the page says so. Observed on a manager confined to three regions:
    58.5%, which reads as "behind plan" and meant nothing.
    """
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
    """The other branch, and the one that must not quietly fall back.

    This viewer is confined to region A2, which has no plan of its own. §F.2
    forbids dividing the company plan by region, so the honest answer is that
    there is no target here — which the Formula Library then renders as a null
    attainment rather than a percentage of the wrong denominator.
    """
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
    # `cumulative_forecast` returns `coverage` but no `attainment` key — the
    # percentage is derived by the caller. So the absence is asserted on both
    # halves of the actual contract: the value the service returns, and what
    # the Formula Library then makes of a zero target.
    assert cum["coverage"] is None
    assert rf.attainment(cum["won_to_date"], cum["target"]) is None


@pytest.mark.asyncio
async def test_an_unrestricted_viewer_still_sees_the_company_plan(
    session, seeded_world, fy_targets
):
    """The regression guard. Narrowing the target for CONFINED viewers must
    not narrow it for everyone — the company level is still the right answer
    for somebody who can see the company."""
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
    """THE INVERTED BUG. A partial denominator INFLATES attainment.

    This viewer can see A1 (which has a plan) and A2 (which does not). Summing
    the plans that happen to exist would measure wins from BOTH regions against
    a plan for ONE — reporting better-than-real performance, with nothing on
    the page saying the plan is short. It is the same mismatch as printing the
    company number, with the sign reversed, so it gets the same answer.
    """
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
    """The other side of all-or-nothing: full coverage must still produce a
    real number, or the rule above has quietly disabled the feature."""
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


# ------------------------------------------------------------ own records


@pytest_asyncio.fixture
async def own_only_rep(session, seeded_world):
    """`user_rep_a1` confined to their own records, with region left alone.

    Kept separate from the region fixture so the two layers can be observed
    independently — and then together, which is where the interesting bugs are.
    """
    seeded_world.user_rep_a1.data_scope = OWN
    await session.flush()
    return seeded_world.user_rep_a1


@pytest.mark.asyncio
async def test_own_records_hides_other_peoples_rows(
    session, seeded_world, own_only_rep
):
    """`account_a1` is owned by this rep; `account_a2` is owned by somebody
    else. Both are in the same org and the rep is NOT region-scoped, so
    ownership is the only thing that can be separating them."""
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
    """`owner_user_id` is nullable on accounts and contacts. An unowned row is
    owned by nobody, so it is hidden rather than shown to everybody — the same
    fail-closed choice a region-less account already gets."""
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
    """DECISION 2, pinned. Lists narrow; the account guard does not.

    Gate the FK as well and a new rep owns nothing, can therefore reach no
    account, and can therefore create nothing at all — a lockout dressed as a
    permission. `account_a2` is owned by somebody else and is invisible in
    every list above; it must still be usable as a parent.
    """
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
    """THE DENOMINATOR, again.

    Wins narrow to this person's deals. If the target stayed at company level,
    attainment would be one rep's bookings over the whole company's quota —
    the region bug wearing a different hat. The plan must come from the
    per-salesperson level, and be absent when they have none.
    """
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
    """Own records AND two regions is the intersection, not either one.

    Also the guard against a later refactor making them alternatives — the
    most natural wrong turn, since each is a single `if` on its own.
    """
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
    # A1 Inc is theirs but sits in region A1, which they can no longer see.
    # A2 Inc is in a region they CAN see but belongs to somebody else.
    # The intersection is empty, and that is the point.
    assert {a.name for a in rows} == set()


@pytest.mark.asyncio
async def test_an_unrestricted_user_is_untouched_by_any_of_this(
    session, seeded_world
):
    """The regression guard for Phase 4, same job as the one for Phase 3."""
    from src.services.account_service import AccountService

    actor = await _actor_for(session, seeded_world.user_rep_a1)
    assert actor.access_policy.is_unrestricted
    rows, _ = await AccountService(session, actor).list(limit=50, offset=0)
    assert {"A1 Inc", "A2 Inc"} <= {a.name for a in rows}


# ------------------------------------------------- writing the plan itself


@pytest_asyncio.fixture
async def region_manager(session, seeded_world):
    """A SALES MANAGER confined to region A1.

    The role matters twice: `sales_manager` is the role that may write targets
    at all, and it is NOT region-scoped by role — so anything observed here
    comes from the per-user grant.
    """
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
    """The permitted half, asserted FIRST so the refusals below cannot be
    mistaken for the feature simply blocking everything."""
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
    """THE HOLE. Target writes were gated on ROLE alone and scoped to the
    organisation, so a manager confined to two regions could still rewrite —
    and delete — the plan for every other region, including ones whose numbers
    they cannot read."""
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
    """Seeing one region is not standing to rewrite the organisation's plan."""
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
    """Deleting is editing to nothing. It was the unguarded verb that actually
    destroyed data — two region plans went missing from a dev database this
    way before the guard existed."""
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
    # Move it out of the manager's reach, then try to delete it.
    other.region_id = seeded_world.region_a2.id
    await session.flush()

    actor = await _actor_for(session, region_manager)
    with pytest.raises(PermissionDenied):
        await TargetService(session, actor).delete_target(target_id=other.id)


@pytest.mark.asyncio
async def test_an_unrestricted_manager_writes_targets_as_before(
    session, seeded_world, fy_targets
):
    """The regression guard: this must not have become harder for the people
    who were already doing it."""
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


# ================================================================= the sweep
#
# Everything above drives ACCOUNTS, because that is where the seeded world has
# two rows in two regions owned by two people. The rule, though, is supposed to
# hold for all four business entities and for both their page and their count.
#
# These parameterised tests are the drift guard. A fifth entity, or a fifth
# service whose `list` forgets one of the two filters, fails here rather than
# shipping — and they assert on ROWS RETURNED, not on source text, because the
# whole reason region scoping drifted in `reports.py` for a year was that the
# tests of the day asserted a module contained a string (finding H-10).


@pytest_asyncio.fixture
async def four_entities(session, seeded_world):
    """One row per entity in each of the two regions, owned by the two reps.

    Deliberately symmetrical: for every entity, exactly one row is BOTH in
    region A1 AND owned by rep A1, and exactly one is neither. So a region
    filter and an ownership filter each select the same single row, and a
    test cannot pass because the two happened to coincide on a lopsided
    fixture.
    """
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
        # `short_id` is NOT NULL and normally minted by OpportunityService.
        # Supplied here because this fixture writes rows directly: the subject
        # under test is the READ path, and routing through create() would drag
        # in its own role gates and side effects.
        # `short_id`, `service_offering_id`, `stage` and `stage_changed_at` are
        # all NOT NULL and normally filled by OpportunityService.create. They
        # are supplied here because this fixture writes rows directly: the
        # subject under test is the READ path, and routing through create()
        # would drag in its own role gates and side effects. Same shape as the
        # `_opp` helper in test_column_text_filters_live.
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
    """A human label for a row, whatever shape the service returns.

    Not every `list()` returns ORM objects: ContactService builds dicts so the
    denormalised account name can ride along. A helper that silently returned
    "" for those would have made the contacts cases pass by asserting nothing.
    """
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
    """The guard on the two guards above. Both assert that something is
    ABSENT, and an empty list satisfies that trivially — so this proves the
    fixture produces two visible rows in the first place."""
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
    """The per-SALESPERSON branch of the target guard.

    It has its own test because it was the branch nothing reached: the first
    version of `_assert_may_write_target` referenced a module-level `User`
    that does not exist in this module, and every test passed because they
    exercised the region-attributed and company-level branches instead. Ruff's
    F821 found it; this stops it coming back.
    """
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

    # `user_pre_sales_a1` sits in region A1, which this manager can see.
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
    """...and the refusal on the same branch. `user_pre_sales_a2` sits in
    region A2, which this manager cannot see."""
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


# ------------------------------------------- the Accounts KPI deck (2026-11-23)
#
# Reported from production: a rep narrowed to one region opened Accounts and
# read "Total Accounts 0" directly above "Total Contacts 3,223". The grid was
# scoped; the deck above it was not. `contacts` and `active_last_30d` applied
# the restricted-partner overlay ALONE — no region layer, no ownership layer —
# while the three tiles beside them applied all three.
#
# A count is a disclosure. "How many people does this company know" is exactly
# what the tile answers, and answering it org-wide to someone who may see one
# region hands them the size of the book they were refused. This is the failure
# mode this whole file exists for: not a wrong answer from the helper, but a
# query that never asked it.


@pytest.mark.asyncio
async def test_the_account_kpi_deck_is_scoped_like_the_grid_it_sits_above(
    session, seeded_world, restricted_rep
):
    """Every tile in the deck obeys the same scope as the rows beneath it."""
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
    """The guard that stops the assertions above passing vacuously.

    Without this, a deck that returned 1 because the fixtures only ever held
    one of each would look like a working scope.
    """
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
    """The ownership layer reaches the deck as well as the region layer.

    Contacts are counted by their OWN owner, matching what the Contacts list
    shows this person — not by the owner of the parent account, which would
    make the tile disagree with the page it links to.
    """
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
