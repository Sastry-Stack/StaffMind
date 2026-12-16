"""Live-Postgres tests — the win/loss surfaces.

These existed with **no test coverage at all** (`pending.md` §1 flagged it as a
precondition), and the captured-won-amount work touches both of them, so they
get covered here before anything else changes.

Two surfaces, one subject:

  * `GET /reports/win-loss` — the Win/Loss Reason Analysis payload
  * `ExportService._gather_win_loss` — the same numbers as a downloadable file

What is actually worth pinning:

  1. **H-8 holds.** A firm win and a verbal (provisional) win never share a
     bucket in the report. The export DOES merge them into `won_tcv_total`,
     which is a real pre-existing inconsistency (`pending.md` §4) — asserted
     here AS IT IS rather than as it should be, so that fixing it is a visible
     decision instead of a silent change.
  2. **Won-scoped amounts come from the resolver.** A captured final amount
     must reach both surfaces, and a LOSS must keep reporting its estimate
     (nothing was ever captured on it, and "the biggest deal we lost" is a
     question about the deal's size).
  3. **`by_win_reason` counts CITATIONS, not deals** — a win can cite several
     reasons, so the column deliberately sums to more than `won_count`. The
     payload says so in `win_reason_basis`; a chart that renders it as "deals
     won" would be wrong, and that label is the only thing standing between
     the two readings.
  4. **FX is converted, not added raw** (C-2).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.models.opportunity import ClosedLostReason, CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration

TODAY = datetime.now(UTC).date()


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="WL", code=f"WL-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="WL", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _mk_opp(session, w, actor_for, off, *, tcv, currency="USD"):
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    return await svc.create(
        name=f"WL-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
        expected_close_date=TODAY,
    )


@pytest.fixture
async def closed_book(session, seeded_world, actor_for, offering, manager):
    """A firm win with a CAPTURED amount, a provisional win, and a loss.

    Deliberately the smallest population that can distinguish every claim
    below: if firm and provisional were both plain wins, H-8 could break
    undetected; without a captured amount, the resolver could be bypassed
    undetected.
    """
    w = seeded_world
    mgr_svc = OpportunityService(session, actor_for(manager))
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))

    firm = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await mgr_svc.close_won(
        firm.id, provisional=False,
        reasons=["Better Technical Fit", "Competitive Pricing"],
        won_exception_reason="customer_paper", evidence_ref="PO-WL-1",
        won_amount=Decimal("220000"),
    )
    prov = await _mk_opp(session, w, actor_for, offering, tcv="80000")
    await rep_svc.close_won(prov.id, provisional=True, reasons=["Speed of Delivery"])
    lost = await _mk_opp(session, w, actor_for, offering, tcv="60000")
    await rep_svc.close_lost(
        lost.id, reason=ClosedLostReason.PRICE, competitor="Acme",
        notes="Undercut on rate card",
    )
    await session.flush()

    class B:
        pass

    b = B()
    b.firm, b.prov, b.lost = firm, prov, lost
    return b


# ------------------------------------------------------- GET /reports/win-loss


@pytest.mark.asyncio
async def test_win_loss_reports_the_captured_amount_for_a_firm_win(
    session, seeded_world, actor_for, manager, closed_book
):
    """The firm total must be what was BOOKED (220k), not what was pursued
    (250k). Before the resolver every number on this payload was the
    estimate."""
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")
    assert payload["won_count"] == 1


@pytest.mark.asyncio
async def test_a_provisional_win_never_enters_the_firm_total(
    session, seeded_world, actor_for, manager, closed_book
):
    """H-8. A verbal win is not revenue.

    This is the claim most likely to be broken by a well-meaning refactor that
    folds the two won outcomes together, and the payload's whole purpose is to
    keep them apart.
    """
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_provisional_tcv_total"]) == Decimal("80000.00")
    assert payload["won_provisional_count"] == 1
    # The firm total is unchanged by the provisional deal's existence.
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")


@pytest.mark.asyncio
async def test_a_loss_reports_its_estimate_because_it_captured_nothing(
    session, seeded_world, actor_for, manager, closed_book
):
    """A lost deal has no captured amount — `close_won` is the only writer —
    so the resolver returns its estimate, which is the right answer to "how
    big was the deal we lost"."""
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["lost_tcv_total"]) == Decimal("60000.00")
    assert payload["lost_count"] == 1


@pytest.mark.asyncio
async def test_win_reasons_are_counted_as_citations_and_the_payload_says_so(
    session, seeded_world, actor_for, manager, closed_book
):
    """One win citing two reasons contributes to two rows.

    So `sum(by_win_reason.values())` exceeds `won_count`, on purpose — but a
    chart that reads it as a deal count would be wrong, and `win_reason_basis`
    is the only thing on the payload that prevents that reading. An honest
    label is part of the contract, not documentation.
    """
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert payload["by_win_reason"]["Better Technical Fit"] == 1
    assert payload["by_win_reason"]["Competitive Pricing"] == 1
    assert sum(payload["by_win_reason"].values()) > payload["won_count"]
    assert payload["win_reason_basis"] == "citations_not_deals"


@pytest.mark.asyncio
async def test_loss_reasons_and_competitors_are_aggregated(
    session, seeded_world, actor_for, manager, closed_book
):
    """`by_reason` is a back-compat alias that has always meant LOSS reasons.

    Pinned because the name is ambiguous now that wins have reasons too, and a
    future cleanup that repointed it at wins would silently change every
    existing consumer's meaning rather than breaking it.
    """
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert payload["by_loss_reason"]["price"] == 1
    assert payload["by_reason"] == payload["by_loss_reason"]
    assert payload["by_competitor"]["Acme"] == 1


@pytest.mark.asyncio
async def test_a_captured_amount_in_another_currency_is_converted_not_added(
    session, seeded_world, actor_for, offering, manager
):
    """C-2, through the new column.

    A deal pursued in USD can CONTRACT in EUR, which is a way for raw addition
    to reappear that did not exist before `won_currency` did. The total must be
    FX-converted and flagged indicative, never a bare sum of two currencies.
    """
    from src.routers.reports import win_loss
    from src.services.fx_rate_service import FxRateService

    w = seeded_world
    admin = User(
        org_id=w.org_a.id, email=f"adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Adm", last_name="WL", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    session.add(admin)
    await session.flush()
    await FxRateService(session, actor_for(admin)).refresh()

    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-WL-FX",
        won_amount=Decimal("90000"), won_currency="EUR",
    )
    payload = await win_loss(mgr, session)
    total = Decimal(payload["won_tcv_total"])
    # Not the raw 90000 (which would be EUR mislabelled USD) and not the
    # 100000 estimate. The exact converted figure depends on the snapshot, so
    # the assertion is that a CONVERSION happened and was disclosed.
    assert total != Decimal("90000.00")
    assert total != Decimal("100000.00")
    assert total > 0
    assert payload["fx_indicative"] is True


# ------------------------------------------- ExportService._gather_win_loss


@pytest.mark.asyncio
async def test_the_export_carries_the_captured_amount_too(
    session, seeded_world, actor_for, manager, closed_book
):
    """An export is the report, rendered. A file that disagreed with the screen
    would be the worse defect of the two, because it looks authoritative and
    leaves the building."""
    from src.services.export_service import ExportService

    rows, headers = await ExportService(
        session, actor_for(manager)
    )._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    assert headers == ["metric", "value"]
    assert metrics["won_count"] == "1"
    assert metrics["lost_count"] == "1"
    assert Decimal(metrics["lost_tcv_total"]) == Decimal("60000.00")


@pytest.mark.asyncio
async def test_the_export_merges_provisional_into_won_which_the_report_does_not(
    session, seeded_world, actor_for, manager, closed_book
):
    """A REAL pre-existing inconsistency, asserted as it is (pending.md §4).

    `/reports/win-loss` keeps firm and provisional apart (H-8); the export adds
    them into one `won_tcv_total`. So the same org reading the screen sees
    220,000 and reading the file sees 300,000, and neither is labelled.

    This is NOT fixed here — changing it moves a number an org may already be
    reconciling against, which is their call, not a side effect of the
    won-amount work. It is pinned so that whoever fixes it does so
    deliberately and this test fails to tell them the report is now the only
    definition. The export also has no `won_provisional_count`-separated
    total, which is why there is nothing to compare it against in the file.
    """
    from src.services.export_service import ExportService

    rows, _ = await ExportService(session, actor_for(manager))._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    # 220,000 booked firm + 80,000 provisional, in ONE bucket.
    assert Decimal(metrics["won_tcv_total"]) == Decimal("300000.00")
    assert metrics["won_provisional_count"] == "1"
    # ...and the report, for the same book, reports the firm figure alone.
    from src.routers.reports import win_loss

    payload = await win_loss(actor_for(manager), session)
    assert Decimal(payload["won_tcv_total"]) == Decimal("220000.00")


@pytest.mark.asyncio
async def test_both_surfaces_are_iron_rule_4_scoped(
    session, seeded_world, actor_for, offering, closed_book
):
    """The book belongs to org A. A region-scoped reader in the OTHER region
    must see none of it.

    `pre_sales` is the actor, not a rep: reps and managers read org-wide since
    the 2026-08-12 amendment, so a rep can no longer demonstrate the region
    layer at all.
    """
    from src.routers.reports import win_loss
    from src.services.export_service import ExportService

    outsider = actor_for(seeded_world.user_pre_sales_a2)
    payload = await win_loss(outsider, session)
    assert payload["won_count"] == 0
    assert payload["lost_count"] == 0
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")

    rows, _ = await ExportService(session, outsider)._gather_win_loss()
    metrics = {r["metric"]: r["value"] for r in rows}
    assert metrics["won_count"] == "0"
    assert Decimal(metrics["won_tcv_total"]) == Decimal("0")


@pytest.mark.asyncio
async def test_an_open_deal_appears_on_neither_surface(
    session, seeded_world, actor_for, offering, manager, closed_book
):
    """Win/loss is about CLOSED deals. An open deal leaking in would inflate
    the loss bucket, because the report's final branch is an `else`."""
    from src.routers.reports import win_loss

    w = seeded_world
    await _mk_opp(session, w, actor_for, offering, tcv="999000")
    await session.flush()

    payload = await win_loss(actor_for(manager), session)
    assert payload["lost_count"] == 1
    assert Decimal(payload["lost_tcv_total"]) == Decimal("60000.00")
    assert payload["won_count"] + payload["won_provisional_count"] == 2


@pytest.mark.asyncio
async def test_a_reverted_win_leaves_the_won_totals(
    session, seeded_world, actor_for, manager, closed_book
):
    """The correction path, end to end on this surface.

    `revert_won` clears the captured amount, so the deal must disappear from
    the won buckets entirely — not linger at its old figure. A reverted win
    that kept reporting revenue is the failure mode that makes a correction
    verb worse than useless.
    """
    from src.routers.reports import win_loss

    mgr = actor_for(manager)
    await OpportunityService(session, mgr).revert_won(
        closed_book.firm.id, reason="Booked against the wrong account"
    )
    await session.flush()

    payload = await win_loss(mgr, session)
    assert payload["won_count"] == 0
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")
    # The provisional win is untouched by the other deal's correction.
    assert payload["won_provisional_count"] == 1


@pytest.mark.asyncio
async def test_a_deal_with_no_amount_is_counted_but_adds_nothing(
    session, seeded_world, actor_for, offering, manager
):
    """`tcv_amount` is nullable, so a closed deal can have no value at all.

    It must still be COUNTED (it closed) while contributing 0 to the total —
    the alternative, dropping it, would make `won_count` disagree with the
    number of won deals in the grid.
    """
    from src.routers.reports import win_loss

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="0")
    opp.tcv_amount = None
    await session.flush()
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-WL-NIL",
    )
    payload = await win_loss(mgr, session)
    assert payload["won_count"] == 1
    assert Decimal(payload["won_tcv_total"]) == Decimal("0")
    assert opp.close_outcome == CloseOutcome.WON
