"""Live-Postgres tests — the captured closed-won amount (migration 0071).

`close_won` used to take no amount and never touch `tcv_amount`, so every "won
revenue" number in the product reused the rep's PURSUIT ESTIMATE as though it
were the OUTCOME. A deal pursued at $250k that closed at $220k booked $250k — in
the BoB cockpit, the Revenue Controller, forecast attainment, the goal rollup,
the PMO push and every export.

The risk in fixing it is not the intake. It is that ~20 reads had to move to one
resolver AT ONCE, and a single missed consumer means the product reports two
different won-revenue figures — the exact defect CLAUDE.md rule 5 exists to
prevent, and one that surfaces as a leadership complaint rather than a red test.

So this file pins three things that unit tests structurally cannot:

  1. **The two forms of the rule agree.** `booked_amount()` (Python) and
     `booked_amount_sql()` (COALESCE, for the three server-side aggregates that
     `group_by` currency) are two implementations of one rule. They are executed
     over the SAME rows here and compared. If they diverge, everything else in
     this file is meaningless.
  2. **Every won-revenue surface reports the same number.** Not "each surface
     works" — that a captured amount reads IDENTICALLY through
     `cumulative_forecast`, `bookings_in_window`, `booked_revenue_runrate`, the
     goal rollup and the Delivery/PMO hand-off bundle.
  3. **Nothing moves for deals that captured nothing.** The fallback is what
     makes this deployable against a live book.

The structural counterpart (no won-scoped read touches `tcv_amount` directly)
lives in `tests/test_booked_amount.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.models.opportunity import CloseOutcome, Opportunity
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.booked_amount import (
    SOURCE_CLM_CONTRACT,
    SOURCE_REP_ENTRY,
    booked_amount,
    booked_amount_sql,
)
from src.services.opportunity_service import OpportunityService
from src.services.target_forecast_service import ForecastService, TargetService

pytestmark = pytest.mark.integration

FY = datetime.now(UTC).year
TODAY = datetime.now(UTC).date()


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="WA", code=f"WA-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager(session, seeded_world):
    """A hard close-won needs sales_manager+ — the role gate is unchanged by
    this work and must stay that way, so the amount intake is exercised through
    the same authority as before."""
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="WA", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _mk_opp(session, w, actor_for, off, *, tcv, currency="USD"):
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    return await svc.create(
        name=f"WA-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
        expected_close_date=TODAY,
    )


# ------------------------------------------------- 1. the two forms agree


@pytest.mark.asyncio
async def test_the_python_and_sql_forms_agree_row_for_row(
    session, seeded_world, actor_for, offering, manager
):
    """The load-bearing test of this whole change.

    Three of the won-revenue consumers sum server-side over the full scoped
    population (deliberately — no row caps, F-03), so a Python resolver cannot
    reach them and the rule necessarily exists twice. Two implementations of one
    rule is what CLAUDE.md rule 12 forbids, and the ONLY thing that makes it
    defensible is this comparison. The population deliberately mixes all four
    states the resolver can meet: captured, captured-in-another-currency,
    not-captured, and no-amount-at-all.
    """
    w = seeded_world
    mgr = actor_for(manager)
    mgr_svc = OpportunityService(session, mgr)

    captured = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await mgr_svc.close_won(
        captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-1",
        won_amount=Decimal("220000"),
    )
    fx_captured = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await mgr_svc.close_won(
        fx_captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-2",
        won_amount=Decimal("90000"), won_currency="EUR",
    )
    estimate_only = await _mk_opp(session, w, actor_for, offering, tcv="70000")
    await mgr_svc.close_won(
        estimate_only.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-3",
    )
    # A deal with no amount at all — `tcv_amount` is nullable, and this is the
    # row that a `COALESCE` and a Python `or Decimal("0")` are most likely to
    # disagree about.
    valueless = await _mk_opp(session, w, actor_for, offering, tcv="0")
    valueless.tcv_amount = None
    await session.flush()

    ids = [captured.id, fx_captured.id, estimate_only.id, valueless.id]
    amount_expr, currency_expr = booked_amount_sql()
    sql_rows = {
        row[0]: (row[1], row[2])
        for row in (
            await session.execute(
                select(Opportunity.id, amount_expr, currency_expr).where(
                    Opportunity.id.in_(ids)
                )
            )
        ).all()
    }
    py_rows = {
        o.id: (booked_amount(o).amount, booked_amount(o).currency)
        for o in (
            await session.execute(
                select(Opportunity).where(Opportunity.id.in_(ids))
            )
        ).scalars()
    }

    assert set(sql_rows) == set(py_rows) == set(ids)
    for oid in ids:
        sql_amt, sql_ccy = sql_rows[oid]
        py_amt, py_ccy = py_rows[oid]
        # Compared as Decimals, not strings: NUMERIC(14,2) round-trips as
        # 220000.00 while the Python side holds 220000, and a string compare
        # would fail on a difference that does not exist.
        assert (sql_amt is None) == (py_amt is None), oid
        if sql_amt is not None:
            assert Decimal(sql_amt) == Decimal(py_amt), oid
        assert sql_ccy == py_ccy, oid

    # And the values are what we actually asked for — a parity test that
    # compared two identically-broken implementations would pass.
    assert py_rows[captured.id] == (Decimal("220000.00"), "USD")
    assert py_rows[fx_captured.id] == (Decimal("90000.00"), "EUR")
    assert py_rows[estimate_only.id] == (Decimal("70000.00"), "USD")
    assert py_rows[valueless.id][0] is None


# ------------------------------- 2. every won-revenue surface agrees


@pytest.mark.asyncio
async def test_every_won_revenue_surface_reports_the_same_captured_amount(
    session, seeded_world, actor_for, offering, manager
):
    """One deal, five surfaces, one number.

    This is the disagreement risk stated as a test. Each of these reads the book
    by a different route — a SQL group-by, a row loop, a fiscal-window
    aggregate, a per-goal rollup, and an outbound integration payload — and
    before the resolver they would all have reported the ESTIMATE. Any one of
    them left behind shows up here as $250k beside $220k.
    """
    w = seeded_world
    mgr = actor_for(manager)
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-agree",
        won_amount=Decimal("220000"),
    )
    BOOKED = Decimal("220000.00")
    ESTIMATE = Decimal("250000.00")

    fsvc = ForecastService(session, mgr)

    # (a) cumulative_forecast — the most-consumed won number in the product
    # (bob-cockpit, Revenue Controller, scenarios, Today all read it).
    cum = await fsvc.cumulative_forecast(FY)
    assert cum["won_to_date"] == BOOKED
    assert cum["won_to_date"] != ESTIMATE
    # The gap is derived from bookings, so it moves WITH the booked figure —
    # a surface reporting the booked win but the estimate's gap would be
    # internally inconsistent in a way no single-number assert would catch.
    assert cum["gap"] == Decimal("1000000.00") - BOOKED

    # (b) bookings_in_window — the window aggregate the Revenue Controller's
    # momentum reads. Takes dates, and the window is half-open [start, end),
    # so `end` must be tomorrow for a close stamped now() to fall inside it.
    window = await fsvc.bookings_in_window(
        start=TODAY - timedelta(days=1),
        end=TODAY + timedelta(days=1),
        reporting_currency="USD",
    )
    assert window == BOOKED

    # (c) booked_revenue_runrate — Ledger 3's bookings-by-month view. Summed
    # across months rather than read at a key, so the assertion does not depend
    # on which calendar month the suite happens to run in.
    runrate = await fsvc.booked_revenue_runrate(FY)
    assert sum(runrate["by_month"].values()) == BOOKED, runrate
    assert sum(runrate["by_quarter"].values()) == BOOKED, runrate

    # (d) the Delivery/PMO hand-off bundle — what Delivery staffs and bills
    # against. Getting this wrong sends the wrong number to a system StaffMind does
    # not control.
    from src.services.delivery_pmo_handoff_service import DeliveryPmoHandoffService

    bundle = await DeliveryPmoHandoffService(
        session, mgr
    ).build_handoff_bundle(opp.id)
    assert Decimal(bundle["tcv"]["amount"]) == BOOKED
    assert bundle["tcv"]["basis"] == "captured"
    # The estimate is preserved rather than destroyed — the whole reason the
    # captured amount is its own column.
    assert Decimal(bundle["tcv"]["estimated_amount"]) == ESTIMATE

    # (e) the raw SQL sum any future consumer would write, as a backstop that
    # the DB itself now holds the booked figure.
    amount_expr, _ = booked_amount_sql()
    db_total = (
        await session.execute(
            select(func.coalesce(func.sum(amount_expr), 0)).where(
                Opportunity.id == opp.id
            )
        )
    ).scalar_one()
    assert Decimal(db_total) == BOOKED


@pytest.mark.asyncio
async def test_the_pursuit_estimate_survives_the_close(
    session, seeded_world, actor_for, offering, manager
):
    """`tcv_amount` must be UNTOUCHED by a close that captures an amount.

    This is the felt problem that motivated the whole field:
    `SisterCompanyService.auto_close_won` had a real external amount and got it
    in by overwriting `tcv_amount`, destroying the number the forecast was
    built on. Once the estimate is gone, "what did we think this was worth"
    versus "what did we win" can never be asked again — which is precisely the
    question a revenue org needs after a quarter closes.
    """
    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-keep",
        won_amount=Decimal("220000"),
    )
    await session.refresh(opp)
    assert opp.tcv_amount == Decimal("250000.00")
    assert opp.won_amount == Decimal("220000.00")


# ------------------------------------------- 3. nothing moves without capture


@pytest.mark.asyncio
async def test_a_close_with_no_stated_amount_moves_no_number(
    session, seeded_world, actor_for, offering, manager
):
    """Back-compatibility, asserted rather than assumed.

    Every deal won before 0071 has `won_amount IS NULL`, and every caller that
    does not pass an amount must behave exactly as it did before. If this fails,
    deploying moves the historical book.
    """
    w = seeded_world
    mgr = actor_for(manager)
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("500000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="180000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-none",
    )
    await session.refresh(opp)
    assert opp.won_amount is None
    assert opp.won_amount_source is None

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)
    assert cum["won_to_date"] == Decimal("180000.00")  # the estimate, as before


# --------------------------------------------------- the intake and its trail


@pytest.mark.asyncio
async def test_the_captured_amount_and_its_provenance_are_audited(
    session, seeded_world, actor_for, offering, manager
):
    """"Who booked what, and was it their number or a contract's" is the
    question an audit of the book asks. On the row alone it is unanswerable
    after the next edit."""
    from src.models.audit_log import AuditLog

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-audit",
        won_amount=Decimal("221500.50"),
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.closed_won_hard")
        )
    ).scalars().all()[-1]
    assert Decimal(row.context["won_amount"]) == Decimal("221500.50")
    assert row.context["won_currency"] == "USD"
    assert row.context["won_amount_source"] == SOURCE_REP_ENTRY
    assert row.context["amount_basis"] == "captured"


@pytest.mark.asyncio
async def test_a_close_without_an_amount_says_so_in_the_trail(
    session, seeded_world, actor_for, offering, manager
):
    """The trail must distinguish "booked the estimate" from "booked a captured
    figure that happened to equal the estimate". Without `amount_basis` those
    two look identical in the audit, and the second is a real outcome while the
    first is a stand-in."""
    from src.models.audit_log import AuditLog

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-est",
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.closed_won_hard")
        )
    ).scalars().all()[-1]
    assert row.context["amount_basis"] == "tcv_estimate"
    assert row.context["won_amount"] is None


@pytest.mark.asyncio
async def test_the_database_refuses_an_amount_with_no_currency(
    session, seeded_world, actor_for, offering
):
    """The 0071 check constraint, exercised.

    The service enforces both-or-neither, but the aggregates GROUP BY the
    resolved currency — so a future writer that sets only the amount would
    either crash a revenue page or silently file the figure under the
    estimate's currency. The DB is the backstop, and a backstop nobody has
    fired is a hope.
    """
    from sqlalchemy.exc import IntegrityError

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    # Inside a SAVEPOINT: the failed flush poisons the enclosing transaction,
    # and rolling the SESSION back would take the fixture world with it (and
    # error in teardown). The savepoint contains the damage to this assertion.
    nested = await session.begin_nested()
    opp.won_amount = Decimal("90000")
    opp.won_currency = None
    with pytest.raises(IntegrityError):
        await session.flush()
    await nested.rollback()


# ----------------------------------------------------- CLM supersession


@pytest.mark.asyncio
async def test_a_contracted_figure_supersedes_the_reps_typed_one(
    session, seeded_world, actor_for, offering, manager
):
    """The seam where the two capture paths meet.

    A rep marks a deal won at their number; CLM later reports the executed
    contract at a different one. The contracted figure must win — and the
    reverse must not happen, or an executed contract could be overwritten by a
    typo. `close_won` is reached with `system_authority="clm_executed"` on that
    path, so this also confirms the precedence rule is not bypassed by the
    authority bypass.
    """
    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")

    # The reachable sequence. A HARD win cannot be re-closed at all
    # (`validate_close_won` raises Conflict), so the only way a second capture
    # reaches the same deal is provisional-then-executed — which is also the
    # common real one: the rep marks the verbal win at their number, the
    # contract lands later at the negotiated one.
    await rep_svc.close_won(opp.id, provisional=True, won_amount=Decimal("220000"))
    await session.refresh(opp)
    assert opp.won_amount_source == SOURCE_REP_ENTRY
    assert opp.won_amount == Decimal("220000.00")

    # What `_handle_apply_contract_executed` does: stamp the sync fields, then
    # close through the ONE close path carrying the contracted amount.
    opp.contract_value = Decimal("235000")
    opp.contract_currency = "USD"
    await session.flush()
    await svc.close_won(
        opp.id, provisional=False, system_authority="clm_executed",
        won_amount=opp.contract_value, won_currency=opp.contract_currency,
        won_amount_source=SOURCE_CLM_CONTRACT,
    )
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.won_amount == Decimal("235000.00")
    assert opp.won_amount_source == SOURCE_CLM_CONTRACT
    # The reverse direction — a rep entry overwriting a contracted figure — is
    # blocked in `booked_amount.supersedes` and pinned in
    # tests/test_booked_amount.py. It cannot be reached from here because the
    # deal is now hard-won and `close_won` refuses outright, which is a second
    # independent barrier and worth stating.


# ---------------------------------------------------------- revert clears it


@pytest.mark.asyncio
async def test_reverting_a_win_removes_the_captured_amount(
    session, seeded_world, actor_for, offering, manager
):
    """A reverted deal must stop reporting revenue.

    Leaving `won_amount` behind would make the deal read as "won X" to anything
    resolving through the resolver even though it carries no outcome, and
    leaving `won_amount_source` would claim a provenance for a figure that is
    gone. The amount that left is recorded in the audit so the correction is
    reconstructable.
    """
    from src.models.audit_log import AuditLog

    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await svc.close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-revert",
        won_amount=Decimal("220000"),
    )
    await svc.revert_won(opp.id, reason="Booked against the wrong account")
    await session.refresh(opp)

    assert opp.close_outcome is None
    assert opp.won_amount is None
    assert opp.won_currency is None
    assert opp.won_amount_source is None
    # The resolver now returns the estimate again — the deal is back in
    # pursuit, not worth nothing.
    assert booked_amount(opp).amount == Decimal("250000.00")

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.won_reverted")
        )
    ).scalars().all()[-1]
    assert Decimal(row.context["won_amount_cleared"]) == Decimal("220000.00")
    assert row.context["won_currency_cleared"] == "USD"


# ------------------------------------------------ provisional wins stay apart


@pytest.mark.asyncio
async def test_a_provisional_win_may_capture_an_amount_and_stays_labelled_apart(
    session, seeded_world, actor_for, offering, manager
):
    """H-8 is unchanged by this work.

    A rep's verbal win can carry a stated amount — that is useful — but it must
    still land in `won_provisional`, never inside `won_to_date`. The captured
    amount and the firm/provisional split are orthogonal, and a change that
    accidentally coupled them would inflate attainment with unbacked wins.
    """
    w = seeded_world
    mgr = actor_for(manager)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("500000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await rep_svc.close_won(opp.id, provisional=True, won_amount=Decimal("95000"))
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON_PROVISIONAL
    assert opp.won_amount == Decimal("95000.00")

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)
    assert cum["won_to_date"] == Decimal("0.00")
    assert cum["won_provisional"] == Decimal("95000.00")


# ------------------------------------------- the grid column and its export
#
# The grid's "Closed Amount" column is not decoration: a capture the seller
# cannot see on the list they work from is a database column, not an intake.
# Its two server-side dependencies are a sort key and an export field, and both
# have a specific way of being subtly wrong.


@pytest.mark.asyncio
async def test_sorting_by_booked_amount_uses_the_coalesce_not_the_raw_column(
    session, seeded_world, actor_for, offering, manager
):
    """The sort has to agree with what the column displays.

    The grid cell falls back to the estimate when nothing was captured, so
    sorting on `won_amount` alone would file every uncaptured win under NULL —
    beneath every captured one — while showing a real number next to it. A
    table whose sort disagrees with its own column reads as broken, and the
    reader has no way to tell which of the two is lying.

    The population is built so the two sorts give DIFFERENT answers: the
    uncaptured deal has the LARGEST estimate, so it must come first descending
    under the COALESCE and last (or nowhere) under the raw column.
    """
    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)

    big_uncaptured = await _mk_opp(session, w, actor_for, offering, tcv="900000")
    await svc.close_won(
        big_uncaptured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-SORT-1",
    )
    small_captured = await _mk_opp(session, w, actor_for, offering, tcv="10000")
    await svc.close_won(
        small_captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-SORT-2",
        won_amount=Decimal("500000"),
    )
    await session.flush()

    items, _ = await svc.list(
        close_outcome=CloseOutcome.WON, sort="booked", order="desc", limit=50
    )
    ranked = [o.id for o in items]
    assert big_uncaptured.id in ranked and small_captured.id in ranked
    # 900,000 (estimate, uncaptured) outranks 500,000 (captured).
    assert ranked.index(big_uncaptured.id) < ranked.index(small_captured.id)

    # And ascending is the mirror — a sort that only works one way usually
    # means a NULL is being swallowed rather than ordered.
    items_asc, _ = await svc.list(
        close_outcome=CloseOutcome.WON, sort="booked", order="asc", limit=50
    )
    ranked_asc = [o.id for o in items_asc]
    assert ranked_asc.index(small_captured.id) < ranked_asc.index(big_uncaptured.id)


@pytest.mark.asyncio
async def test_an_unknown_sort_key_still_falls_back_instead_of_erroring(
    session, seeded_world, actor_for, offering, manager
):
    """The allowlist is what keeps this free of any SQL-injection surface, and
    adding an EXPRESSION map beside it is exactly the change that could turn a
    junk key into a KeyError instead of a fallback."""
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(sort="'; drop table opportunities; --", limit=5)
    assert isinstance(items, list)  # fell back to created_at, did not raise


@pytest.mark.asyncio
async def test_the_export_carries_the_closed_amount_and_its_provenance(
    session, seeded_world, actor_for, offering, manager
):
    """Column visibility rides `Column.exportField`, so the three fields the
    grid column declares must exist in the export catalogue — otherwise
    showing the column names a field the file refuses to write and the export
    500s or silently drops it.

    Provenance is in the file deliberately: a bare figure cannot be judged.
    "220,000" means something different depending on whether a human typed it
    or an executed contract stated it, and a spreadsheet is exactly where that
    distinction gets lost.
    """
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-EXP",
        won_amount=Decimal("220000"),
    )
    await session.flush()

    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv",
        columns="name,won_amount,won_currency,won_amount_source,tcv_amount",
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    reader = _csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8")))
    rows = list(reader)
    headers = list(reader.fieldnames or [])

    assert "Closed Amount" in headers
    assert "Closed Amount Source" in headers
    mine = [r for r in rows if r["Opportunity"] == opp.name]
    assert len(mine) == 1
    assert Decimal(mine[0]["Closed Amount"]) == Decimal("220000.00")
    assert mine[0]["Closed Amount Source"] == SOURCE_REP_ENTRY
    # The estimate is in the SAME file, in its own column. A file that folded
    # them would be unauditable against either.
    assert Decimal(mine[0]["TCV"]) == Decimal("250000.00")


@pytest.mark.asyncio
async def test_an_uncaptured_win_exports_an_empty_closed_amount_not_a_zero(
    session, seeded_world, actor_for, offering, manager
):
    """A blank cell says "nothing was captured". A `0` says "this deal booked
    nothing", which is false and, unlike a blank, will be summed by whoever
    opens the sheet."""
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="180000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-EXP-NIL",
    )
    await session.flush()

    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv", columns="name,won_amount,tcv_amount",
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    reader = _csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8")))
    mine = [r for r in reader if r["Opportunity"] == opp.name]
    assert len(mine) == 1
    assert mine[0]["Closed Amount"].strip() == ""
    assert Decimal(mine[0]["TCV"]) == Decimal("180000.00")


# ---------------------------------------------------- the closed-amount filter
#
# The one range filter in the product that narrows the POPULATION as well as
# the value, which is why it gets its own block rather than riding along with
# the tcv/probability bounds in test_amount_filter_live.py.


@pytest.fixture
async def booked_ladder(session, seeded_world, actor_for, offering, manager):
    """Four rows the filter has to tell apart:

      captured_low   won, captured 120k  (estimate 500k -- so the estimate and
                                          the outcome disagree in the direction
                                          that catches a filter reading the
                                          wrong column)
      captured_high  won, captured 400k
      uncaptured     won, captured NOTHING, estimate 300k
      open_big       OPEN, estimate 900k  (must never appear -- its Closed
                                           Amount cell is an em-dash)
      lost_big       LOST, estimate 800k  (same)
    """
    w = seeded_world
    mgr_svc = OpportunityService(session, actor_for(manager))
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))

    captured_low = await _mk_opp(session, w, actor_for, offering, tcv="500000")
    await mgr_svc.close_won(
        captured_low.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-1",
        won_amount=Decimal("120000"),
    )
    captured_high = await _mk_opp(session, w, actor_for, offering, tcv="50000")
    await mgr_svc.close_won(
        captured_high.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-2",
        won_amount=Decimal("400000"),
    )
    uncaptured = await _mk_opp(session, w, actor_for, offering, tcv="300000")
    await mgr_svc.close_won(
        uncaptured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-3",
    )
    open_big = await _mk_opp(session, w, actor_for, offering, tcv="900000")
    lost_big = await _mk_opp(session, w, actor_for, offering, tcv="800000")
    from src.models.opportunity import ClosedLostReason

    await rep_svc.close_lost(lost_big.id, reason=ClosedLostReason.PRICE)
    await session.flush()

    class L:
        pass

    l = L()
    l.captured_low = captured_low
    l.captured_high = captured_high
    l.uncaptured = uncaptured
    l.open_big = open_big
    l.lost_big = lost_big
    return l


@pytest.mark.asyncio
async def test_the_closed_amount_bound_reads_the_captured_figure_not_the_estimate(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """`captured_low` was pursued at 500k and closed at 120k.

    A bound of >= 200k must EXCLUDE it. A filter reading `tcv_amount` would
    include it — and that is the whole bug this feature exists to fix, now
    expressible as a filter that returns the wrong deals.
    """
    svc = OpportunityService(session, actor_for(manager))
    items, total = await svc.list(booked_min=Decimal("200000"), limit=50)
    ids = {o.id for o in items}

    assert booked_ladder.captured_low.id not in ids   # closed at 120k
    assert booked_ladder.captured_high.id in ids      # closed at 400k
    assert total == len(ids)


@pytest.mark.asyncio
async def test_an_uncaptured_win_is_matched_on_the_estimate_the_column_shows(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """The reason the bound is on the COALESCE, not on `won_amount`.

    `uncaptured` displays 300k in the grid (muted, marked "est.") because that
    is what it books. Bounding the raw column would omit it from >= 200k while
    the row sits on screen showing 300k — a filter visibly disagreeing with the
    column it filters, which reads as a broken table rather than a subtlety.
    """
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(booked_min=Decimal("200000"), limit=50)
    assert booked_ladder.uncaptured.id in {o.id for o in items}

    # ...and it drops out below its own estimate, so it is genuinely being
    # RANGED and not just unconditionally included.
    items, _ = await svc.list(booked_min=Decimal("350000"), limit=50)
    assert booked_ladder.uncaptured.id not in {o.id for o in items}


@pytest.mark.asyncio
async def test_open_and_lost_deals_never_satisfy_a_closed_amount_bound(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """The outcome pin, which is what makes the filter mean its label.

    Both excluded rows have LARGE estimates, so a literal COALESCE bound with
    no outcome pin would rank them at the top of the result — and their Closed
    Amount cell is an em-dash. "Is this open deal's closed amount over 100k" is
    not a bound with a debatable answer; it is a category error.
    """
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(booked_min=Decimal("100000"), limit=50)
    ids = {o.id for o in items}
    assert booked_ladder.open_big.id not in ids
    assert booked_ladder.lost_big.id not in ids


@pytest.mark.asyncio
async def test_a_provisional_win_is_included_because_the_column_shows_it(
    session, seeded_world, actor_for, offering, manager
):
    """H-8 governs what counts as booked REVENUE in the ledgers, not what a
    grid filter can see. A verbal win did close at an amount and the Closed
    Amount column renders it, so the filter has to find it — otherwise a row
    displaying 95k is invisible to ">= 50k"."""
    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await OpportunityService(session, actor_for(w.user_rep_a1)).close_won(
        opp.id, provisional=True, won_amount=Decimal("95000")
    )
    await session.flush()

    items, _ = await OpportunityService(session, actor_for(manager)).list(
        booked_min=Decimal("50000"), limit=50
    )
    assert opp.id in {o.id for o in items}


@pytest.mark.asyncio
async def test_pairing_it_with_a_lost_outcome_returns_nothing_rather_than_lying(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """A contradictory pair must return an empty set, not quietly drop one of
    the two conditions.

    Both the explicit `close_outcome` filter and the bound's own outcome pin
    land in the SAME `conds` list, so they intersect. Zero rows is the honest
    answer — a lost deal has no closed amount — and it is very different from
    silently ignoring the outcome and showing won deals.
    """
    svc = OpportunityService(session, actor_for(manager))
    items, total = await svc.list(
        close_outcome=CloseOutcome.LOST, booked_min=Decimal("1"), limit=50
    )
    assert items == []
    assert total == 0


@pytest.mark.asyncio
async def test_the_bound_is_inclusive_at_both_edges(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """[min, max], not [min, max) — the `_min`/`_max` naming is the promise the
    date windows' `_from`/`_to` deliberately does not make."""
    svc = OpportunityService(session, actor_for(manager))
    at_min, _ = await svc.list(booked_min=Decimal("400000"), limit=50)
    assert booked_ladder.captured_high.id in {o.id for o in at_min}
    at_max, _ = await svc.list(booked_max=Decimal("120000"), limit=50)
    assert booked_ladder.captured_low.id in {o.id for o in at_max}


@pytest.mark.asyncio
async def test_the_filtered_count_matches_the_filtered_page(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """CTO-REVIEW-V1 M-7. The page and the count must share ONE `conds` list.

    This bound is the first one that appends THREE conditions rather than one,
    which is exactly the shape that gets half-applied — the pager would then
    promise rows that do not exist and the grid would page past the end.
    """
    svc = OpportunityService(session, actor_for(manager))
    _, total = await svc.list(
        booked_min=Decimal("200000"), booked_max=Decimal("450000"), limit=50
    )
    items, _ = await svc.list(
        booked_min=Decimal("200000"), booked_max=Decimal("450000"), limit=50
    )
    assert total == len(items)
    ids = {o.id for o in items}
    assert booked_ladder.captured_high.id in ids   # 400k
    assert booked_ladder.uncaptured.id in ids      # 300k estimate
    assert booked_ladder.captured_low.id not in ids  # 120k


@pytest.mark.asyncio
async def test_the_export_applies_the_same_closed_amount_bound(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """An export is the list route rendered. A bound the screen applies and the
    file ignores is a silent parity break — worse than a missing feature,
    because the file looks right."""
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router
    from src.routers.opportunities import list_opportunities

    mgr = actor_for(manager)
    listed = await list_opportunities(
        mgr, session, page=1, page_size=200, booked_min=Decimal("200000")
    )
    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv", booked_min=Decimal("200000")
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    rows = list(_csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8"))))

    assert len(rows) == listed.total
    names = {r["Opportunity"] for r in rows}
    assert booked_ladder.captured_high.name in names
    assert booked_ladder.captured_low.name not in names
    assert booked_ladder.open_big.name not in names


@pytest.mark.asyncio
async def test_the_audit_row_records_the_closed_amount_bounds(
    session, seeded_world, actor_for, manager, booked_ladder
):
    """R-12: the audit row has to name the slice that left the building, and a
    bound forwarded to the query but omitted from the audit dict understates
    what was extracted."""
    from src.models.audit_log import AuditLog
    from src.routers import exports as exports_router

    mgr = actor_for(manager)
    await exports_router.export_opportunities(
        mgr, session, fmt="csv",
        booked_min=Decimal("150000"), booked_max=Decimal("450000"),
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == seeded_world.org_a.id)
            .where(AuditLog.action == "export.generated")
        )
    ).scalars().all()[-1]
    assert row.context["filters"]["booked_min"] == "150000"
    assert row.context["filters"]["booked_max"] == "450000"
