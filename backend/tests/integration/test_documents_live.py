
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.document import DocumentStatus
from src.models.user import User, UserRole
from src.services.document_service import DocumentService
from src.services.storage.fake import InMemoryStorageProvider

pytestmark = pytest.mark.asyncio

PDF = "application/pdf"


async def _svc(session, actor, storage):
    return DocumentService(session, actor, storage=storage)


async def _upload_ready(session, actor, storage, *, entity_type, entity_id,
                        filename="proposal.pdf", data=b"%PDF-1.4 hello", ct=PDF):
    svc = DocumentService(session, actor, storage=storage)
    doc, grant = await svc.initiate_upload(
        entity_type=entity_type, entity_id=entity_id,
        filename=filename, content_type=ct, size_bytes=len(data),
    )
    assert grant.method == "PUT"
    storage.put(
        container=doc.storage_container,
        object_key=doc.storage_object_key,
        data=data, content_type=ct,
    )
    done = await svc.complete_upload(document_id=doc.id)
    return done


async def test_full_upload_and_download(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    doc = await _upload_ready(
        session, actor, storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    assert doc.status == DocumentStatus.READY
    assert doc.size_bytes == len(b"%PDF-1.4 hello")

    svc = DocumentService(session, actor, storage=storage)
    got, grant = await svc.create_download_access(document_id=doc.id)
    assert grant.url and grant.expires_in_seconds > 0

    rows = await svc.list_for_record(entity_type="account", entity_id=w.account_a1.id)
    assert [r.id for r in rows] == [doc.id]
    d = DocumentService.to_dict(doc)
    assert "storage_object_key" not in d and "storage_container" not in d


async def test_completion_is_idempotent(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    doc = await _upload_ready(
        session, actor, storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    svc = DocumentService(session, actor, storage=storage)
    again = await svc.complete_upload(document_id=doc.id)
    assert again.id == doc.id and again.status == DocumentStatus.READY


async def test_complete_without_blob_never_marks_ready(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    svc = DocumentService(session, actor, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="ghost.pdf", content_type=PDF, size_bytes=10,
    )
    with pytest.raises(Validation):
        await svc.complete_upload(document_id=doc.id)
    refreshed = await svc.get(doc.id)
    assert refreshed.status == DocumentStatus.PENDING_UPLOAD


async def test_size_mismatch_fails(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    svc = DocumentService(session, actor, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="x.pdf", content_type=PDF, size_bytes=999,
    )
    storage.put(container=doc.storage_container, object_key=doc.storage_object_key,
                data=b"tiny", content_type=PDF)
    with pytest.raises(Validation):
        await svc.complete_upload(document_id=doc.id)
    assert (await svc.get(doc.id)).status == DocumentStatus.FAILED


async def test_retry_failed_rearms(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    svc = DocumentService(session, actor, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="x.pdf", content_type=PDF, size_bytes=4,
    )
    with pytest.raises(Validation):
        await svc.complete_upload(document_id=doc.id)
    storage.put(container=doc.storage_container, object_key=doc.storage_object_key,
                data=b"aa", content_type=PDF)
    doc2, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="y.pdf", content_type=PDF, size_bytes=999,
    )
    storage.put(container=doc2.storage_container, object_key=doc2.storage_object_key,
                data=b"z", content_type=PDF)
    with pytest.raises(Validation):
        await svc.complete_upload(document_id=doc2.id)
    assert (await svc.get(doc2.id)).status == DocumentStatus.FAILED
    _, grant = await svc.retry_failed(document_id=doc2.id)
    assert grant.method == "PUT"
    assert (await svc.get(doc2.id)).status == DocumentStatus.PENDING_UPLOAD


async def test_unsupported_type_rejected(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    svc = DocumentService(session, actor_for(w.user_rep_a1), storage=storage)
    with pytest.raises(Validation):
        await svc.initiate_upload(
            entity_type="account", entity_id=w.account_a1.id,
            filename="evil.exe", content_type="application/x-msdownload",
            size_bytes=10,
        )


async def test_oversize_rejected(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    svc = DocumentService(session, actor_for(w.user_rep_a1), storage=storage)
    with pytest.raises(Validation):
        await svc.initiate_upload(
            entity_type="account", entity_id=w.account_a1.id,
            filename="huge.pdf", content_type=PDF,
            size_bytes=10 * 1024 * 1024 * 1024,
        )


async def test_cross_org_parent_is_404(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    svc = DocumentService(session, actor_for(w.user_rep_a1), storage=storage)
    with pytest.raises(NotFound):
        await svc.list_for_record(entity_type="account", entity_id=w.account_b1.id)
    with pytest.raises(NotFound):
        await svc.initiate_upload(
            entity_type="account", entity_id=w.account_b1.id,
            filename="x.pdf", content_type=PDF, size_bytes=4,
        )


async def test_cross_region_parent_is_404(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    svc = DocumentService(session, actor_for(w.user_pre_sales_a1), storage=storage)
    with pytest.raises(NotFound):
        await svc.list_for_record(entity_type="account", entity_id=w.account_a2.id)


async def test_cross_org_document_id_is_404(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    doc = await _upload_ready(
        session, actor_for(w.user_rep_a1), storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    ob_user = User(
        org_id=w.org_b.id, email=f"b-{uuid.uuid4().hex[:6]}@ex.com",
        first_name="B", last_name="User", role=UserRole.EXEC,
        region_id=w.region_b1.id,
    )
    session.add(ob_user)
    await session.flush()
    svc_b = DocumentService(session, actor_for(ob_user), storage=storage)
    with pytest.raises(NotFound):
        await svc_b.get(doc.id)


async def test_write_authority_enforced(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    mkt = User(
        org_id=w.org_a.id, email=f"mkt-{uuid.uuid4().hex[:6]}@ex.com",
        first_name="Mkt", last_name="Lead", role=UserRole.MARKETING_LEAD,
        region_id=w.region_a1.id,
    )
    session.add(mkt)
    await session.flush()
    svc = DocumentService(session, actor_for(mkt), storage=storage)
    with pytest.raises(PermissionDenied):
        await svc.initiate_upload(
            entity_type="account", entity_id=w.account_a1.id,
            filename="x.pdf", content_type=PDF, size_bytes=4,
        )


async def test_uploader_may_delete_their_own_ready_doc(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    doc = await _upload_ready(
        session, actor_for(w.user_rep_a1), storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    rep_svc = DocumentService(session, actor_for(w.user_rep_a1), storage=storage)
    await rep_svc.soft_delete(document_id=doc.id)
    with pytest.raises(NotFound):
        await rep_svc.get(doc.id)

    doc2 = await _upload_ready(
        session, actor_for(w.user_rep_a1), storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    mgr = User(
        org_id=w.org_a.id, email=f"mgr-{uuid.uuid4().hex[:6]}@ex.com",
        first_name="Mgr", last_name="A", role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    mgr_svc = DocumentService(session, actor_for(mgr), storage=storage)
    await mgr_svc.soft_delete(document_id=doc2.id)
    rows = await mgr_svc.list_for_record(
        entity_type="account", entity_id=w.account_a1.id
    )
    assert rows == []
    with pytest.raises(NotFound):
        await mgr_svc.get(doc2.id)


async def test_uploader_may_abandon_own_incomplete_stub(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    rep = actor_for(w.user_rep_a1)
    svc = DocumentService(session, rep, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="stub.pdf", content_type=PDF, size_bytes=4,
    )
    assert doc.status == DocumentStatus.PENDING_UPLOAD
    await svc.soft_delete(document_id=doc.id)
    with pytest.raises(NotFound):
        await svc.get(doc.id)


async def test_rep_still_cannot_delete_others_ready_doc(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    doc = await _upload_ready(
        session, actor_for(w.user_rep_a1), storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    other = actor_for(w.user_rep_a2)
    with pytest.raises(PermissionDenied):
        await DocumentService(session, other, storage=storage).soft_delete(
            document_id=doc.id
        )


async def test_rename_keeps_storage_key(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    doc = await _upload_ready(
        session, actor, storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    original_key = doc.storage_object_key
    svc = DocumentService(session, actor, storage=storage)
    renamed = await svc.rename(document_id=doc.id, display_name="Signed MSA.pdf")
    assert renamed.display_name == "Signed MSA.pdf"
    assert renamed.storage_object_key == original_key


async def test_archive_restore_cycle(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    doc = await _upload_ready(
        session, actor, storage,
        entity_type="account", entity_id=w.account_a1.id,
    )
    svc = DocumentService(session, actor, storage=storage)
    archived = await svc.archive(document_id=doc.id)
    assert archived.status == DocumentStatus.ARCHIVED and archived.archived_at
    restored = await svc.restore(document_id=doc.id)
    assert restored.status == DocumentStatus.READY and restored.archived_at is None


async def test_labels_on_upload_and_update(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    svc = DocumentService(session, actor, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="msa.pdf", content_type=PDF, size_bytes=4,
        category="contract", tags=["  Signed ", "SIGNED", "Final"],
    )
    assert doc.category == "contract"
    assert doc.tags == ["signed", "final"]

    up = await svc.update_metadata(document_id=doc.id, category="nda",
                                   tags=["urgent"])
    assert up.category == "nda" and up.tags == ["urgent"]
    cleared = await svc.update_metadata(document_id=doc.id, category=None)
    assert cleared.category is None and cleared.tags == ["urgent"]

    custom = await svc.update_metadata(document_id=doc.id, category="Security Review")
    assert custom.category == "security_review"
    with pytest.raises(Validation):
        await svc.update_metadata(document_id=doc.id, category="x" * 40)
    await svc.update_metadata(document_id=doc.id, category=None)
    d = DocumentService.to_dict(cleared)
    assert d["category"] is None and d["tags"] == ["urgent"]


async def test_custom_category_on_upload_is_accepted_and_normalized(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = DocumentService(session, actor_for(w.user_rep_a1),
                          storage=InMemoryStorageProvider())
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="x.pdf", content_type=PDF, size_bytes=4,
        category="Security Questionnaire",
    )
    assert doc.category == "security_questionnaire"


async def test_overlong_category_on_upload_rejected(session, seeded_world, actor_for):
    w = seeded_world
    svc = DocumentService(session, actor_for(w.user_rep_a1),
                          storage=InMemoryStorageProvider())
    with pytest.raises(Validation):
        await svc.initiate_upload(
            entity_type="account", entity_id=w.account_a1.id,
            filename="x.pdf", content_type=PDF, size_bytes=4, category="n" * 40,
        )


async def test_document_appears_once_in_opportunity_timeline(
    session, seeded_world, actor_for
):
    import uuid as _uuid
    from decimal import Decimal

    from src.models.service_offering import ServiceOffering
    from src.services.opportunity_service import OpportunityService
    from src.services.opportunity_workspace_service import OpportunityWorkspaceService

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    off = ServiceOffering(org_id=w.org_a.id, name="D",
                          code=f"D-{_uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    opp = await OpportunityService(session, rep).create(
        name=f"DocDeal-{_uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("120000"),
    )
    storage = InMemoryStorageProvider()
    await _upload_ready(
        session, rep, storage,
        entity_type="opportunity", entity_id=opp.id, filename="msa.pdf",
    )
    ws = await OpportunityWorkspaceService(session, rep).workspace(opp.id)
    doc_events = [e for e in ws["timeline"] if e["kind"] == "document"]
    assert len(doc_events) == 1
    assert doc_events[0]["title"] == "Document uploaded — msa.pdf"
    assert doc_events[0]["ref"]["type"] == "document"


async def test_abandoned_sweep(session, seeded_world, actor_for):
    w = seeded_world
    storage = InMemoryStorageProvider()
    actor = actor_for(w.user_rep_a1)
    svc = DocumentService(session, actor, storage=storage)
    doc, _ = await svc.initiate_upload(
        entity_type="account", entity_id=w.account_a1.id,
        filename="stale.pdf", content_type=PDF, size_bytes=4,
    )
    from datetime import datetime, timedelta, timezone as tz
    doc.created_at = datetime.now(tz.utc) - timedelta(hours=5)
    await session.flush()
    n = await svc.sweep_abandoned_uploads()
    assert n >= 1
    assert (await svc.get(doc.id)).status == DocumentStatus.FAILED
