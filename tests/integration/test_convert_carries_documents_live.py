"""A lead's documents must follow it onto the opportunity it converts into.

Found live: a rep attaches promotion proof (signed RFI, budget approval) in
the Promote-to-Opportunity flow, promotes, and the document is gone — the
opportunity's Documents tab reads "No documents yet."

The document was never lost; it still pointed at the LEAD. But conversion
soft-deletes the lead (FR-L-11), so no surface lists it any more: the evidence
for the deal becomes unreachable at the exact moment the deal is created.

Documents are RE-POINTED, not copied — one document, one owner (rule 12). The
blob, checksum and audit history are untouched; only the (entity_type,
entity_id) pair moves. Provenance stays readable via originating_lead_id.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.audit_log import AuditLog
from src.models.document import (
    Document,
    DocumentEntityType,
    DocumentStatus,
    DocumentStorageProvider,
)
from src.models.lead import MqlStatus, SourceChannel, SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _doc(org_id, owner_id, name: str, **over) -> Document:
    """A settled document hanging off a lead (storage fields are server-owned)."""
    return Document(
        org_id=org_id,
        entity_type=DocumentEntityType.LEAD,
        entity_id=uuid.uuid4(),  # replaced with the real lead id by _converted
        owner_user_id=owner_id,
        uploaded_by_user_id=owner_id,
        original_filename=name,
        display_name=name,
        content_type="application/pdf",
        size_bytes=1024,
        status=DocumentStatus.READY,
        storage_provider=DocumentStorageProvider.AZURE_BLOB,
        storage_container="crm-documents",
        storage_object_key=f"{uuid.uuid4().hex}/{name}",
        **over,
    )


async def _converted(session, w, actor_for, docs: list[Document]):
    """Seed a qualified lead + its documents, convert it, return (lead, opp)."""
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    actor = actor_for(w.user_rep_a1)
    lead = await LeadService(session, actor).create(
        subject="Lead with promotion proof", source_channel=channel,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
    )
    lead.mql_status = MqlStatus.APPROVED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()

    for d in docs:
        d.entity_id = lead.id
        session.add(d)
    await session.flush()

    opp = await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_notes="Fixture context: convert_lead requires the lead to have notes (2026-08-25); these leads are built without a description.",
        lead_id=lead.id,
        name="Converted with proof",
        service_offering_id=off.id,
        tcv_currency="USD",
    )
    return lead, opp


@pytest.mark.asyncio
async def test_lead_documents_move_to_the_new_opportunity(
    session, seeded_world, actor_for
):
    w = seeded_world
    proof = _doc(w.org_a.id, w.user_rep_a1.id, "signed-rfi.pdf")
    lead, opp = await _converted(session, w, actor_for, [proof])

    await session.refresh(proof)
    assert proof.entity_type == DocumentEntityType.OPPORTUNITY, (
        "Promotion proof must follow the deal — conversion soft-deletes the "
        "lead, so a document left behind is unreachable from every surface."
    )
    assert proof.entity_id == opp.id

    # Re-pointed, not copied: still exactly one row, same blob.
    rows = (
        await session.execute(
            select(Document).where(Document.storage_object_key == proof.storage_object_key)
        )
    ).scalars().all()
    assert len(rows) == 1, "One document, one owner — never duplicate the row."
    assert proof.storage_container == "crm-documents"

    # ...and nothing is left addressed to the dead lead.
    left = (
        await session.execute(
            select(Document).where(
                Document.entity_type == DocumentEntityType.LEAD,
                Document.entity_id == lead.id,
                Document.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    assert left == []


@pytest.mark.asyncio
async def test_the_move_is_audited(session, seeded_world, actor_for):
    w = seeded_world
    _lead, opp = await _converted(
        session, w, actor_for, [_doc(w.org_a.id, w.user_rep_a1.id, "budget-approval.pdf")]
    )
    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == opp.id,
                AuditLog.action == "document.carried_to_opportunity",
            )
        )
    ).scalars().all()
    assert len(audit) == 1, "Moving a record's documents is a state change — audit it."
    assert audit[0].context["count"] == 1


@pytest.mark.asyncio
async def test_deleted_documents_are_left_behind(session, seeded_world, actor_for):
    """A soft-deleted document stays deleted — conversion must not resurrect it."""
    w = seeded_world
    gone = _doc(w.org_a.id, w.user_rep_a1.id, "superseded.pdf", is_deleted=True)
    _lead, opp = await _converted(session, w, actor_for, [gone])

    await session.refresh(gone)
    assert gone.entity_type == DocumentEntityType.LEAD
    assert gone.entity_id != opp.id


@pytest.mark.asyncio
async def test_convert_without_documents_writes_no_audit_noise(
    session, seeded_world, actor_for
):
    """The common case (no attachments) must stay a no-op, not an empty event."""
    w = seeded_world
    _lead, opp = await _converted(session, w, actor_for, [])
    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == opp.id,
                AuditLog.action == "document.carried_to_opportunity",
            )
        )
    ).scalars().all()
    assert audit == []
