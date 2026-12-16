"""MVP-1 Wave B — the CLM seam on real Postgres.

StaffMind→CLM: request_contract records the CLM request id (mock transmit).
CLM→StaffMind: apply_contract_executed matches the opp, writes sync fields, and
drives the auto-Won chain (Won + account activation) through close_won —
idempotent on contract_id, and a no-match becomes an audited reconciliation
record, never a guess.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.account import Account, AccountStatus
from src.models.audit_log import AuditLog
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="CLM", code=f"CLM-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _open_opp(session, actor_for, w, offering):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"CLM-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("400000"),
        probability_pct=70,
        has_promise=True,
    )


@pytest.mark.asyncio
async def test_request_contract_records_sync_field(session, seeded_world, actor_for):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)

    engine = ActionEngine(session, actor_for(w.user_exec_a))
    intent = await engine.submit(
        intent_type="request_contract",
        subject_type="opportunities",
        subject_id=opp.id,
        payload={"opportunity_id": str(opp.id)},
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref=f"opp:{opp.id}:request_contract",
        rationale="customer accepted",
    )
    from src.models.action_intent import IntentStatus

    assert intent.status == IntentStatus.EXECUTED  # internal auto
    await session.refresh(opp)
    assert opp.clm_request_id is not None
    assert opp.contract_status == "requested"


@pytest.mark.asyncio
async def test_contract_executed_drives_auto_won_and_is_idempotent(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    # Simulate the outbound request already happened.
    opp.clm_request_id = "clmreq-abc123"
    opp.contract_status = "requested"
    await session.flush()

    # The webhook's system actor (delivery_pmo_system, org-wide).
    engine = ActionEngine(session, actor_for(w.user_exec_a))
    payload = {
        "contract_id": "CON-9001",
        "clm_request_id": "clmreq-abc123",
        "contract_number": "MSA-2026-9001",
        "contract_value": "400000",
        "contract_currency": "USD",
        "effective_date": "2026-07-10",
    }
    intent = await engine.submit(
        intent_type="apply_contract_executed",
        subject_type="opportunities",
        subject_id=None,
        payload=payload,
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref="clm:executed:CON-9001",
        rationale="Claim reported executed",
    )
    assert intent.result.get("matched") is True

    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON  # auto-Won, no manager gate
    assert opp.contract_id == "CON-9001"
    assert opp.contract_status == "executed"
    assert opp.contract_number == "MSA-2026-9001"
    # Account activated by the win chain.
    acct_status = (
        await session.execute(
            select(Account.account_status).where(Account.id == w.account_a1.id)
        )
    ).scalar_one()
    assert acct_status == AccountStatus.ACTIVE_CUSTOMER

    # Re-delivery of the same executed event is idempotent (engine key +
    # handler guard) — still exactly one WON, no error.
    again = await engine.submit(
        intent_type="apply_contract_executed",
        subject_type="opportunities",
        subject_id=None,
        payload=payload,
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref="clm:executed:CON-9001",
        rationale="Claim re-delivered",
    )
    assert again.id == intent.id  # idempotent resubmit → same intent


@pytest.mark.asyncio
async def test_contract_executed_no_match_is_reconciled_not_guessed(
    session, seeded_world, actor_for
):
    w = seeded_world
    engine = ActionEngine(session, actor_for(w.user_exec_a))
    intent = await engine.submit(
        intent_type="apply_contract_executed",
        subject_type="opportunities",
        subject_id=None,
        payload={"contract_id": "CON-NOPE", "clm_request_id": "clmreq-nomatch"},
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref="clm:executed:CON-NOPE",
        rationale="orphan event",
    )
    assert intent.result.get("matched") is False
    recon = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.org_id == w.org_a.id,
                AuditLog.action == "clm.executed_unmatched",
            )
        )
    ).scalars().all()
    assert recon
