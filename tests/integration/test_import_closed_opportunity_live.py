"""The three closed-deal columns the opportunity tombstone never asserted.

`test_import_field_coverage_live.py` carries `close_outcome`,
`actual_close_date` and `won_amount` as `(None, None)` — offered on the
mapping screen, referenced by the importer, and verified by nothing.

They are the three that matter most to get right, because they are the ones
that land in the books. A migrated won deal whose outcome silently failed to
import is an open pipeline row forever; one whose `won_amount` was dropped
reports its pursuit estimate as revenue. Neither announces itself — the import
says "committed", and the number is simply wrong from then on.

IMPORT AUTHORITY, NOT A LIVE TRANSITION
---------------------------------------
These are set directly under migration authority rather than routed through
`close_won`, deliberately: the file is recording history that already
happened, so it must not activate an account, fire a CS handoff or push a
booking to Delivery for a deal that closed three years ago. That is why this
test asserts the COLUMNS and not the side effects — the absence of those side
effects is the design.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.models.opportunity import CloseOutcome, Opportunity
from src.models.service_offering import ServiceOffering
from tests.integration.test_import_field_coverage_live import (
    _admin,
    _row_errors,
    _run,
)

pytestmark = pytest.mark.integration


async def _seed(session, w) -> None:
    from src.services.account_service import normalize_name

    session.add(
        Account(
            org_id=w.org_a.id,
            name="Ridgeline Manufacturing",
            normalized_name=normalize_name("Ridgeline Manufacturing"),
            region_id=w.region_a1.id,
        )
    )
    session.add(ServiceOffering(org_id=w.org_a.id, name="Managed Services", code="MS-COV"))
    await session.flush()


async def _newest_opp(session, name: str) -> Opportunity:
    return (
        (
            await session.execute(
                select(Opportunity)
                .where(Opportunity.name == name)
                .order_by(Opportunity.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )


@pytest.mark.asyncio
async def test_a_won_deal_imports_its_outcome_date_and_booked_amount(session, seeded_world):
    w = seeded_world
    await _seed(session, w)

    csv_text = (
        "name,account_name,amount,currency,stage,expected_close_date,"
        "close_outcome,actual_close_date,won_amount,service_offering,region\n"
        '"Ridgeline WMS rollout","Ridgeline Manufacturing","250000","USD",'
        '"Closing","2019-03-01","Won","2019-04-02","242500",'
        '"Managed Services","A-Region-1"\n'
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = await _newest_opp(session, "Ridgeline WMS rollout")

    assert opp.close_outcome == CloseOutcome.WON
    # The date the deal actually closed, not the date it was imported. Getting
    # this wrong puts the whole migrated book in the current period.
    assert opp.close_outcome_at.date() == date(2019, 4, 2)
    # The BOOKED figure, distinct from the pursuit estimate beside it. The two
    # differ here on purpose: identical values would pass even if the importer
    # had fallen back to `amount`.
    assert opp.won_amount == Decimal("242500")
    assert opp.tcv_amount == Decimal("250000")


@pytest.mark.asyncio
async def test_a_lost_deal_imports_as_lost(session, seeded_world):
    """The other outcome. A migrated loss landing as an open deal inflates
    pipeline permanently, and nothing on the record would say why."""
    w = seeded_world
    await _seed(session, w)

    csv_text = (
        "name,account_name,amount,currency,stage,expected_close_date,"
        "close_outcome,actual_close_date,service_offering,region\n"
        '"Ridgeline ERP bid","Ridgeline Manufacturing","90000","USD",'
        '"Closing","2019-06-01","Lost","2019-07-15",'
        '"Managed Services","A-Region-1"\n'
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = await _newest_opp(session, "Ridgeline ERP bid")
    assert opp.close_outcome == CloseOutcome.LOST
    assert opp.close_outcome_at.date() == date(2019, 7, 15)


@pytest.mark.asyncio
async def test_an_open_deal_keeps_no_outcome(session, seeded_world):
    """The control that stops the two above passing vacuously: with the
    outcome column blank, nothing must invent one."""
    w = seeded_world
    await _seed(session, w)

    csv_text = (
        "name,account_name,amount,currency,stage,expected_close_date,"
        "service_offering,region\n"
        '"Ridgeline open pursuit","Ridgeline Manufacturing","40000","USD",'
        '"Proposing","2027-01-31","Managed Services","A-Region-1"\n'
    )
    job, counts = await _run(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _row_errors(session, job.id)

    opp = await _newest_opp(session, "Ridgeline open pursuit")
    assert opp.close_outcome is None
    assert opp.close_outcome_at is None
    assert opp.won_amount is None
