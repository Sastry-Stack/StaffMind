"""A lead cannot become an opportunity with no stated ask.

The New-lead FORM requires notes, but `description` stays nullable server-side
on purpose: leads also arrive by import, webhook and email capture, where there
is nobody to prompt, and refusing those would drop real inbound demand.

Conversion is where the optionality ends (org, 2026-08-25). An opportunity is
pipeline — it gets worked by someone who was not on the first call, and "what is
the ask" has no other home on the record.

The rule lives in `OpportunityService.convert_lead`, not in the form, because
Ask StaffMind and the API convert too. A rule only one surface knows is not a rule.

What these pin:
  * a lead with no notes is REFUSED, naming the field so the UI can point at it;
  * `lead_notes` is the way THROUGH: it is written onto the lead, so the context
    lands on the record permanently rather than satisfying a check and vanishing;
  * a lead that already has notes converts untouched, and supplied notes NEVER
    overwrite what the rep wrote at capture;
  * the refusal comes AFTER the structural checks, so an unanchored lead still
    hears about its missing account first.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, Validation
from src.models.audit_log import AuditLog
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _actor(w, user=None, role="sales_ops"):
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=role,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _sql_approved_lead(session, w, *, description=None, account=True):
    """A lead ready to convert. `description=None` models one that arrived from
    an import / webhook / email capture — legitimately without notes."""
    lead = Lead(
        org_id=w.org_a.id,
        subject=f"Ask {uuid.uuid4().hex[:6]}",
        source_channel="inbound_marketing",
        region_id=w.region_a1.id,
        owner_user_id=w.user_rep_a1.id,
        account_id=w.account_a1.id if account else None,
        company_name=None if account else "Netnew Co",
        status=LeadStatus.QUALIFIED,
        mql_status=MqlStatus.APPROVED,
        sql_status=SqlStatus.APPROVED,
        description=description,
    )
    session.add(lead)
    await session.flush()
    return lead


@pytest.mark.asyncio
async def test_a_lead_with_no_notes_is_refused(session, seeded_world):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    with pytest.raises(Validation) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Should not convert",
            service_offering_id=off.id, tcv_currency="USD",
        )
    assert "no notes" in str(err.value).lower()
    # Names the field, so the UI can put the cursor in the right box instead of
    # floating a toast that says WHAT without WHERE.
    assert (err.value.details or {}).get("field") == "lead_notes"


@pytest.mark.asyncio
async def test_supplying_notes_converts_AND_writes_them_to_the_lead(
    session, seeded_world
):
    """The point of `lead_notes`: the context lands on the record. If it only
    satisfied the check, the opportunity would exist and the ask would still be
    nowhere."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    opp = await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Converted with notes",
        service_offering_id=off.id, tcv_currency="USD",
        lead_notes="  They need SSO before their December audit.  ",
    )
    assert opp is not None
    await session.refresh(lead)
    assert lead.description == "They need SSO before their December audit."


@pytest.mark.asyncio
async def test_writing_the_notes_is_audited(session, seeded_world):
    """A field filled during a conversion, by someone who may not be the
    original owner, is a change worth a row."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Audited", service_offering_id=off.id,
        tcv_currency="USD", lead_notes="Renewal plus expansion.",
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "lead.notes_added_on_convert")
            .where(AuditLog.entity_id == lead.id)
        )
    ).scalars().one()
    assert row.context["reason"] == "required to convert"


@pytest.mark.asyncio
async def test_a_lead_that_already_has_notes_converts_untouched(
    session, seeded_world
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="Original ask from the call.")

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Already had notes",
        service_offering_id=off.id, tcv_currency="USD",
    )
    await session.refresh(lead)
    assert lead.description == "Original ask from the call."


@pytest.mark.asyncio
async def test_supplied_notes_never_overwrite_what_the_rep_wrote(
    session, seeded_world
):
    """What was captured on the first call outranks anything typed into a
    convert dialog by whoever happened to promote it."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="The real ask.")

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Notes ignored", service_offering_id=off.id,
        tcv_currency="USD", lead_notes="Something a converter typed.",
    )
    await session.refresh(lead)
    assert lead.description == "The real ask."


@pytest.mark.asyncio
async def test_whitespace_is_not_notes(session, seeded_world):
    """A lead whose description is blank-but-not-null, and a caller passing
    spaces, are both the same absence."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="   ")

    with pytest.raises(Validation):
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Blank", service_offering_id=off.id,
            tcv_currency="USD", lead_notes="   \n  ",
        )


@pytest.mark.asyncio
async def test_the_missing_account_is_still_reported_first(session, seeded_world):
    """Ordering: an unanchored lead with no notes is missing two things. The
    account is structural — the opportunity cannot exist without one — and the
    UI already prompts for it inline. Hearing about notes instead would send the
    user to the wrong field."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None, account=False)
    lead.company_name = None          # no fallback name either
    await session.flush()

    with pytest.raises(Validation) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Unanchored", service_offering_id=off.id,
            tcv_currency="USD",
        )
    assert "auto_account_name" in str(err.value)


@pytest.mark.asyncio
async def test_the_gate_does_not_replace_the_existing_preconditions(
    session, seeded_world
):
    """A lead that is not SQL-approved must still fail on THAT, notes or no
    notes — the new rule is an addition, not a reordering of the workflow."""
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)
    lead.sql_status = SqlStatus.PENDING
    await session.flush()

    with pytest.raises(Conflict) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Not approved", service_offering_id=off.id,
            tcv_currency="USD", lead_notes="Notes present, gate still applies.",
        )
    assert "SQL-approved" in str(err.value)
