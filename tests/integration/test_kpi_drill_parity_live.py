"""A KPI tile's number must equal what its drill-through lands on.

Reported live: "Closing this quarter" showed 4, clicking it listed 3. Both
numbers were right — they answered different questions. The tile counts by
EXPECTED CLOSE DATE across every open stage; the drill went to `?filter=closing`,
the Closing STAGE. One deal due that quarter sat in Proposing, so the counts
legitimately differed and the UI looked broken.

Every count tile had some version of this: `won_period` (counted in-period,
drilled to all wins ever), `open_opps` (counted open, drilled to everything),
`new_period` (counted by creation date, drilled to status='new'),
`open_leads` (counted non-terminal STATUS, drilled on the soft-delete flag).

This is the parity guard: for each count tile, run the tile's own drill query
through the SAME list service the grid uses and assert the totals agree. Percent
tiles are rates, not row counts, so they only assert their drill resolves.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import pytest

from src.services.entity_kpis_service import EntityKpisService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _params(drill_to: str) -> dict[str, str]:
    q = parse_qs(urlparse(drill_to).query)
    return {k: v[0] for k, v in q.items()}


def _csv(v: str | None):
    return [x for x in (v or "").split(",") if x] or None


async def _opp_total(session, actor, p: dict[str, str]) -> int:
    from datetime import date as _date, datetime as _dt
    from src.models.opportunity import CloseOutcome, OppStage
    # outcome_from/outcome_to were NOT forwarded until 2026-12-09. Every drill
    # carrying them (won_period, and now win_rate) was therefore compared
    # against an UNWINDOWED count -- the helper quietly answered a different
    # question than the URL asked. A parity test that drops half the filter
    # can only prove parity by accident.
    _, total = await OpportunityService(session, actor).list(
        stage=[OppStage(s) for s in (_csv(p.get("stage")) or [])] or None,
        close_outcome=[CloseOutcome(c) for c in (_csv(p.get("filter")) or [])
                       if c in {e.value for e in CloseOutcome}] or None,
        open_only=p.get("open_only") == "true",
        close_from=_date.fromisoformat(p["close_date_from"]) if "close_date_from" in p else None,
        close_to=_date.fromisoformat(p["close_date_to"]) if "close_date_to" in p else None,
        outcome_from=_dt.fromisoformat(p["outcome_from"]) if "outcome_from" in p else None,
        outcome_to=_dt.fromisoformat(p["outcome_to"]) if "outcome_to" in p else None,
        limit=1, offset=0,
    )
    return total


async def _lead_total(session, actor, p: dict[str, str]) -> int:
    from src.models.lead import LeadStatus
    _, total = await LeadService(session, actor).list(
        status=[LeadStatus(s) for s in (_csv(p.get("status")) or [])] or None,
        include_terminal=p.get("include_terminal") == "true",
        date_from=p.get("date_from"),
        date_to=p.get("date_to"),
        limit=1, offset=0,
    )
    return total


@pytest.mark.asyncio
@pytest.mark.parametrize("period", ["month", "quarter", "year"])
async def test_opportunity_tiles_match_their_drill(session, seeded_world, actor_for, period):
    actor = actor_for(seeded_world.user_exec_a)
    payload = await EntityKpisService(session, actor).opportunities(period=period)
    checked = 0
    for tile in payload["tiles"]:
        if not tile["drill_to"].startswith("/opportunities"):
            continue  # nothing should land here now; kept as a guard
        p = _params(tile["drill_to"])
        if tile["unit"] == "percent":
            continue  # a rate is not a row count
        total = await _opp_total(session, actor, p)
        assert total == tile["value"], (
            f"{period}/{tile['key']}: tile says {tile['value']} but its drill "
            f"({tile['drill_to']}) lands on {total}"
        )
        checked += 1
    assert checked >= 3, "expected the open / won / closing tiles to be checked"


@pytest.mark.asyncio
@pytest.mark.parametrize("period", ["month", "quarter", "year"])
async def test_lead_tiles_match_their_drill(session, seeded_world, actor_for, period):
    actor = actor_for(seeded_world.user_exec_a)
    payload = await EntityKpisService(session, actor).leads(period=period)
    checked = 0
    for tile in payload["tiles"]:
        if not tile["drill_to"].startswith("/leads") or tile["unit"] == "percent":
            continue
        total = await _lead_total(session, actor, _params(tile["drill_to"]))
        assert total == tile["value"], (
            f"{period}/{tile['key']}: tile says {tile['value']} but its drill "
            f"({tile['drill_to']}) lands on {total}"
        )
        checked += 1
    assert checked >= 3, "expected the open / new / qualified tiles to be checked"


@pytest.mark.asyncio
async def test_no_count_tile_drills_to_a_bare_page(session, seeded_world, actor_for):
    """A bare page ignores the tile's lens — that IS the defect. Every count tile
    must carry at least one narrowing parameter."""
    actor = actor_for(seeded_world.user_exec_a)
    for payload in (
        await EntityKpisService(session, actor).opportunities(period="quarter"),
        await EntityKpisService(session, actor).leads(period="quarter"),
    ):
        for tile in payload["tiles"]:
            if tile["unit"] == "percent":
                continue
            assert "?" in tile["drill_to"], (
                f"{tile['key']} drills to the unfiltered page — it counts a subset"
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("period", ["month", "quarter", "year"])
async def test_win_rate_drills_to_the_deals_behind_it(
    session, seeded_world, actor_for, period
):
    """Reported 2026-12-09: the Opportunities win-rate tile navigated to
    Revenue Attainment and "does not show the details of 9 out of 29".

    Both halves of that are one defect. The tile's own `so_what` already
    names the numerator and the denominator -- they were computed and then
    made unreachable, because the tile was the only one on the strip whose
    drill left the Opportunities list entirely.

    Parity for a RATE is not the tile's value (that is a percentage, not a
    row count) -- it is the DENOMINATOR. Landing on the decided set is what
    lets someone see the 29 that produced the 9.
    """
    import uuid
    from datetime import UTC, datetime
    from decimal import Decimal

    from src.models.opportunity import CloseOutcome
    from src.models.service_offering import ServiceOffering

    actor = actor_for(seeded_world.user_exec_a)
    w = seeded_world

    # Seed a REAL win and a REAL loss, decided now so they land inside every
    # period window. Without them `decided` is 0, the rate is 0, and the
    # denominator assertion below never runs -- the test would pass while
    # proving nothing, which is the failure mode this whole file exists to
    # catch.
    off = ServiceOffering(org_id=w.org_a.id, name="AI",
                          code=f"AI-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    svc = OpportunityService(session, actor)
    seeded = []
    for outcome in (CloseOutcome.WON, CloseOutcome.LOST):
        opp = await svc.create(
            name=f"Decided {outcome.value} {uuid.uuid4().hex[:6]}",
            account_id=w.account_a1.id,
            service_offering_id=off.id,
            region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
        )
        opp.close_outcome = outcome
        opp.close_outcome_at = datetime.now(UTC)
        seeded.append(opp)
    await session.flush()

    payload = await EntityKpisService(session, actor).opportunities(period=period)
    tile = next(t for t in payload["tiles"] if t["key"] == "win_rate")

    # It stays on the entity it is about.
    assert tile["drill_to"].startswith("/opportunities"), (
        f"win rate drills to {tile['drill_to']} -- a different page answering "
        "a different question"
    )
    p = _params(tile["drill_to"])
    # The decided window IS the filter; naming one outcome would land on the
    # numerator and silently halve the denominator.
    assert "outcome_from" in p and "outcome_to" in p
    assert p.get("filter") != "closed_won"

    m = re.match(r"(\d+) won of (\d+) decided", tile["so_what"])
    assert m, (
        f"{period}: expected a decided count in {tile['so_what']!r} -- two "
        "decided deals were just seeded, so this branch must be reachable"
    )
    won, decided = int(m.group(1)), int(m.group(2))
    assert decided >= 2 and won >= 1, (
        f"{period}: seeded a win and a loss but the tile reports "
        f"{won} won of {decided} decided"
    )
    total = await _opp_total(session, actor, p)
    assert total == decided, (
        f"{period}: tile says {won} won of {decided} decided, but its drill "
        f"({tile['drill_to']}) lands on {total} deals"
    )
