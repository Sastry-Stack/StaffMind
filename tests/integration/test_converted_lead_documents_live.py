"""A converted lead's Documents panel must LOAD, not 404 — but stay read-only.

Found live: the Leads page lists converted/disqualified leads (include_terminal,
so pipeline counts stay honest) and renders the detail from that list row. But
`LeadService.get()` hard-filtered `is_deleted`, and conversion soft-deletes the
lead — so every child panel that authorizes through it 404'd. The user sees the
lead rendered on screen while its Documents section reads "Lead not found."

The rule this pins:
  * READ  a terminal lead (list/get/download its documents) → allowed;
  * WRITE to one (upload/rename/archive) → still refused, because a file
    attached after conversion would never reach the deal it was meant for;
  * a soft-delete with a NON-terminal status (a real delete) stays invisible
    to both.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import NotFound
from src.models.lead import LeadStatus, MqlStatus, SourceChannel, SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.services.document_service import DocumentService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _qualified_lead(session, w, actor, subject="Lead"):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    lead = await LeadService(session, actor).create(
        subject=subject, source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    lead.mql_status = MqlStatus.APPROVED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()
    return lead


@pytest.mark.asyncio
async def test_documents_list_works_on_a_converted_lead(
    session, seeded_world, actor_for
):
    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "Converted lead")
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id, name="Deal", service_offering_id=off.id, tcv_currency="USD",
    )
    await session.refresh(lead)
    assert lead.is_deleted is True and lead.status == LeadStatus.CONVERTED

    # The panel loads instead of 404-ing on a lead the user is looking at.
    docs = await DocumentService(session, actor).list_for_record(
        entity_type="lead", entity_id=lead.id
    )
    assert docs == []


@pytest.mark.asyncio
async def test_uploading_to_a_converted_lead_is_still_refused(
    session, seeded_world, actor_for
):
    """Read-only, not reopened: a file attached now would never reach the deal."""
    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "No late uploads")
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id, name="Deal", service_offering_id=off.id, tcv_currency="USD",
    )

    with pytest.raises(NotFound):
        await DocumentService(session, actor).initiate_upload(
            entity_type="lead", entity_id=lead.id,
            filename="late.pdf", content_type="application/pdf", size_bytes=10,
        )


@pytest.mark.asyncio
async def test_a_real_soft_delete_stays_invisible(session, seeded_world, actor_for):
    """Only TERMINAL soft-deletes are history; an ordinary delete stays gone."""
    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "Really deleted")
    lead.is_deleted = True
    lead.status = LeadStatus.QUALIFIED  # deleted, but NOT a terminal outcome
    await session.flush()

    with pytest.raises(NotFound):
        await DocumentService(session, actor).list_for_record(
            entity_type="lead", entity_id=lead.id
        )


@pytest.mark.asyncio
async def test_converted_lead_mirrors_the_deals_documents(
    session, seeded_world, actor_for
):
    """The promotion proof stays visible from the lead it was gathered on.

    One row, owned by the opportunity — mirrored onto the lead, never copied.
    """
    from src.models.document import (
        Document, DocumentEntityType, DocumentStatus, DocumentStorageProvider,
    )

    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "Has proof")
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    session.add(Document(
        org_id=w.org_a.id, entity_type=DocumentEntityType.LEAD, entity_id=lead.id,
        owner_user_id=w.user_rep_a1.id, uploaded_by_user_id=w.user_rep_a1.id,
        original_filename="signed-rfi.pdf", display_name="signed-rfi.pdf",
        content_type="application/pdf", size_bytes=99,
        status=DocumentStatus.READY,
        storage_provider=DocumentStorageProvider.AZURE_BLOB,
        storage_container="crm-documents",
        storage_object_key=f"{uuid.uuid4().hex}/signed-rfi.pdf",
    ))
    await session.flush()

    opp = await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id, name="Deal", service_offering_id=off.id, tcv_currency="USD",
    )
    svc = DocumentService(session, actor)

    from_lead = await svc.list_for_record(entity_type="lead", entity_id=lead.id)
    assert [d.display_name for d in from_lead] == ["signed-rfi.pdf"], (
        "A converted lead must still show the evidence gathered on it."
    )
    # Mirrored, not copied: the row's real owner is the deal.
    assert from_lead[0].entity_type == DocumentEntityType.OPPORTUNITY
    assert from_lead[0].entity_id == opp.id

    from_opp = await svc.list_for_record(entity_type="opportunity", entity_id=opp.id)
    assert [d.id for d in from_opp] == [d.id for d in from_lead], "Same single row."


@pytest.mark.asyncio
async def test_a_live_lead_mirrors_nothing(session, seeded_world, actor_for):
    """Mirroring is strictly a post-conversion read-through."""
    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "Still open")
    docs = await DocumentService(session, actor).list_for_record(
        entity_type="lead", entity_id=lead.id
    )
    assert docs == []


@pytest.mark.asyncio
async def test_get_still_defaults_to_live_rows_only(session, seeded_world, actor_for):
    """The permissive path is OPT-IN — write callers must keep the strict default."""
    w = seeded_world
    actor = actor_for(w.user_rep_a1)
    lead = await _qualified_lead(session, w, actor, "Strict by default")
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id, name="Deal", service_offering_id=off.id, tcv_currency="USD",
    )

    svc = LeadService(session, actor)
    with pytest.raises(NotFound):
        await svc.get(lead.id)
    assert (await svc.get(lead.id, include_terminal=True)).id == lead.id
