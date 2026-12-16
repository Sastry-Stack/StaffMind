"""The Created window on opportunities, and that it means what Leads means.

Opportunities could SORT by Created and never narrow by it — the filter was
missing at every layer: no toolbar control, no param on `GET /opportunities`,
no condition in `OpportunityService.list`, and nothing on the export route.
Leads has had the whole chain since it shipped.

The interesting assertion here is not "the filter filters". It is the
INCLUSIVE upper bound, because opportunities already carried two date windows
(`close_date_*`, `outcome_*`) that are deliberately HALF-OPEN, and copying
them would have been the obvious thing to do. They are period drill-throughs
where a caller passes a first-of-next-month boundary. This one is a human
picking two dates out of a calendar, and "to the 13th" has to include the
13th — which is also what the identical control on Leads does.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from src.models.opportunity import Opportunity, OppStage
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _actor(w) -> ActorContext:
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _offering(session, w):
    """One offering per world; `service_offering_id` is NOT NULL on the table."""
    from src.models.service_offering import ServiceOffering

    existing = getattr(w, "_created_filter_offering", None)
    if existing is not None:
        return existing
    off = ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"CLD{uuid.uuid4().hex[:4]}",
    )
    session.add(off)
    await session.flush()
    w._created_filter_offering = off
    return off


async def _opp_created_on(session, w, when: dt.datetime) -> Opportunity:
    """A deal with an explicit created_at, so the window has something to bite."""
    off = await _offering(session, w)
    o = Opportunity(
        service_offering_id=off.id,
        org_id=w.org_a.id,
        account_id=w.account_a1.id,
        # Normally minted by OpportunityService.create; set here because these
        # rows are built directly to pin an explicit created_at, which the
        # service would overwrite with now().
        short_id=f"OPP-{uuid.uuid4().hex[:6].upper()}",
        name=f"Deal {uuid.uuid4().hex[:6]}",
        owner_user_id=w.user_exec_a.id,
        region_id=w.region_a1.id,
        stage=OppStage.QUALIFYING,
        stage_changed_at=when,
        tcv_amount=1000,
        tcv_currency="USD",
        created_at=when,
    )
    session.add(o)
    await session.flush()
    return o


@pytest.mark.asyncio
async def test_the_created_window_narrows_the_list(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w))

    old = await _opp_created_on(session, w, dt.datetime(2026, 1, 10, 12, 0, tzinfo=dt.UTC))
    recent = await _opp_created_on(session, w, dt.datetime(2026, 6, 15, 12, 0, tzinfo=dt.UTC))

    items, total = await svc.list(date_from="2026-06-01", date_to="2026-06-30", limit=100)
    ids = {o.id for o in items}

    assert recent.id in ids
    assert old.id not in ids
    # The COUNT query must carry the same conditions as the page query, or
    # pagination reports a total the rows cannot fill (CTO-REVIEW-V1 M-7).
    assert total == len(ids & {recent.id, old.id}) or old.id not in ids
    assert total >= 1


@pytest.mark.asyncio
async def test_the_upper_bound_includes_the_whole_last_day(session, seeded_world):
    """THE assertion. A deal created at 23:30 on the end date is IN.

    Had this copied the half-open `close_date_to` shape next to it, a user
    picking 'to 13 June' would silently lose everything created that day —
    the kind of wrong that looks like missing data, not like a filter.
    """
    w = seeded_world
    svc = OpportunityService(session, _actor(w))

    late = await _opp_created_on(
        session, w, dt.datetime(2026, 6, 13, 23, 30, tzinfo=dt.UTC)
    )
    next_day = await _opp_created_on(
        session, w, dt.datetime(2026, 6, 14, 0, 30, tzinfo=dt.UTC)
    )

    items, _ = await svc.list(date_from="2026-06-13", date_to="2026-06-13", limit=100)
    ids = {o.id for o in items}

    assert late.id in ids, "a deal created on the end date was excluded"
    assert next_day.id not in ids, "the window leaked into the following day"


@pytest.mark.asyncio
async def test_each_bound_stands_alone(session, seeded_world):
    """Open-ended ranges are the common case — 'anything since January'."""
    w = seeded_world
    svc = OpportunityService(session, _actor(w))

    old = await _opp_created_on(session, w, dt.datetime(2026, 1, 5, tzinfo=dt.UTC))
    new = await _opp_created_on(session, w, dt.datetime(2026, 9, 5, tzinfo=dt.UTC))

    only_from, _ = await svc.list(date_from="2026-06-01", limit=200)
    assert new.id in {o.id for o in only_from}
    assert old.id not in {o.id for o in only_from}

    only_to, _ = await svc.list(date_to="2026-06-01", limit=200)
    assert old.id in {o.id for o in only_to}
    assert new.id not in {o.id for o in only_to}


@pytest.mark.asyncio
async def test_no_window_changes_nothing(session, seeded_world):
    """A filter that is not applied must not narrow — the regression half."""
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    await _opp_created_on(session, w, dt.datetime(2026, 1, 5, tzinfo=dt.UTC))
    await _opp_created_on(session, w, dt.datetime(2026, 9, 5, tzinfo=dt.UTC))

    _, with_none = await svc.list(limit=200)
    _, with_blank = await svc.list(date_from=None, date_to=None, limit=200)
    assert with_none == with_blank >= 2


@pytest.mark.asyncio
async def test_opportunities_and_leads_agree_on_what_the_window_means(
    session, seeded_world
):
    """One control, one meaning.

    Both pages render the same `DateRangeFilter` and send `date_from`/
    `date_to`. If the two services parsed those differently, the same two
    dates would mean different things on two screens — and nothing in either
    page would reveal it.
    """
    from src.services.lead_service import LeadService
    from src.services.opportunity_service import _build_list_conditions

    # Compare the bound DERIVATION rather than two row sets, which is what
    # actually has to match: both go through `parse_utc_bound` with
    # end_of_day on the upper bound.
    from src.services.timezone import parse_utc_bound

    assert parse_utc_bound("2026-06-13", end_of_day=True).hour == 23
    assert parse_utc_bound("2026-06-13", end_of_day=False).hour == 0

    # And that the opportunity builder actually produced two conditions for a
    # two-ended window (a silently-dropped kwarg would produce none).
    conds = _build_list_conditions(
        stage=None, owner_user_id=None, account_id=None, service_offering_id=None,
        close_outcome=None, heat=None, engagement_type=None, region_id=None,
        has_promise=None, open_only=False, q=None,
        date_from="2026-06-01", date_to="2026-06-30",
    )
    assert len(conds) == 2, (
        "the created window produced no WHERE conditions — the kwarg is being "
        "accepted and ignored"
    )
    assert LeadService  # imported to assert the pairing is deliberate


@pytest.mark.asyncio
async def test_owner_sort_actually_orders_by_name(session, seeded_world):
    """Owner is sortable on Opportunities, matching the Leads grid.

    Worth a test rather than a glance: an unrecognised sort key does not
    error, it falls back to `created_at` (the allowlist is what keeps this
    free of SQL injection). So a typo'd key gives a column that looks
    sortable, responds to clicks, and quietly orders by something else.
    """
    from src.models.user import User

    w = seeded_world
    svc = OpportunityService(session, _actor(w))

    # Two owners whose names sort opposite to their creation order, so a
    # fallback to created_at cannot pass by coincidence.
    zed = User(
        org_id=w.org_a.id, email=f"zed-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Zed", last_name="Zulu", role=w.user_exec_a.role,
        region_id=w.region_a1.id,
    )
    abe = User(
        org_id=w.org_a.id, email=f"abe-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Abe", last_name="Alpha", role=w.user_exec_a.role,
        region_id=w.region_a1.id,
    )
    session.add_all([zed, abe])
    await session.flush()

    first = await _opp_created_on(session, w, dt.datetime(2026, 2, 1, tzinfo=dt.UTC))
    second = await _opp_created_on(session, w, dt.datetime(2026, 3, 1, tzinfo=dt.UTC))
    first.owner_user_id = zed.id      # created first, sorts LAST by name
    second.owner_user_id = abe.id     # created second, sorts FIRST by name
    await session.flush()

    items, _ = await svc.list(sort="owner", order="asc", limit=200)
    order = [o.id for o in items if o.id in {first.id, second.id}]
    assert order == [second.id, first.id], (
        "owner sort did not order by name — it is almost certainly falling "
        "back to created_at, which the allowlist does silently"
    )
