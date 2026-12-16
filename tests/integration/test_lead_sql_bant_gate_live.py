"""SQL-approval soft gate on required BANT (domain: SQL == sales-qualified).

A lead can't be declared Sales-Qualified while Budget / Authority / Need are
unconfirmed — sql_approve refuses with a `bant_incomplete` 409. It's a SOFT
gate: a manager may approve anyway by passing bant_override + a reason
(recorded as a qualification override). Once required BANT is confirmed,
approval is friction-free.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Conflict, Validation
from src.models.lead import LeadStatus, SqlStatus
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _mql_lead(session, actor_for, w):
    """Create + MQL-approve a lead via a manager actor (exec) — MQL approval
    is marketing_lead/manager+, and exec can also SQL-approve + set BANT."""
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_exec_a))
    lead = await svc.create(
        subject=f"BANT gate {uuid.uuid4().hex[:6]}", source_channel=code,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    await svc.mql_approve(lead.id)  # SQL requires MQL first
    return lead


@pytest.mark.asyncio
async def test_sql_approve_blocked_when_required_bant_missing(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _mql_lead(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))
    with pytest.raises(Conflict) as ei:
        await svc.sql_approve(lead.id)
    assert ei.value.details.get("code") == "bant_incomplete"
    assert set(ei.value.details.get("missing")) == {"budget", "authority", "need"}
    # lead stays un-qualified — nothing leaked through
    fresh = await svc.get(lead.id)
    assert fresh.sql_status == SqlStatus.PENDING
    assert fresh.status != LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_sql_approve_clean_when_required_bant_confirmed(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _mql_lead(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    approved = await svc.sql_approve(lead.id)  # no override needed
    assert approved.sql_status == SqlStatus.APPROVED
    # AMENDED 2026-08-13: the ATTRIBUTE and the STAGE are still separate fields,
    # but this lead was already MQL-approved, so SQL cleared the LAST outstanding
    # gate and the stage advances with it. A single gate still moves nothing —
    # that case is pinned in test_lead_creation_qualification_live.py.
    assert approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_override_requires_a_reason(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _mql_lead(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))
    with pytest.raises(Validation) as ei:
        await svc.sql_approve(lead.id, bant_override=True)  # no reason
    assert ei.value.details.get("code") == "bant_override_needs_reason"


@pytest.mark.asyncio
async def test_override_with_reason_approves_and_audits(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _mql_lead(session, actor_for, w)
    svc = LeadService(session, actor_for(w.user_exec_a))
    approved = await svc.sql_approve(
        lead.id, rationale="Budget verbal from CFO; formalizing next week", bant_override=True,
    )
    assert approved.sql_status == SqlStatus.APPROVED
    # AMENDED 2026-08-13: the ATTRIBUTE and the STAGE are still separate fields,
    # but this lead was already MQL-approved, so SQL cleared the LAST outstanding
    # gate and the stage advances with it. A single gate still moves nothing —
    # that case is pinned in test_lead_creation_qualification_live.py.
    assert approved.status == LeadStatus.QUALIFIED
