# SCOPE-EXEMPT: region layer is not applied to this table by design


from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from src.core.config import get_settings
from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.document import (
    Document,
    DocumentEntityType,
    DocumentStatus,
    DocumentStorageProvider,
)
from src.services import document_rules as rules
from src.services.base import (
    CONTACT_WRITE_ROLES,
    DELETE_ROLES,
    LEAD_WRITE_ROLES,
    PIPELINE_WRITE_ROLES,
    TenantScopedService,
    humanize_role,
)
from src.services.storage import (
    DownloadGrant,
    StorageProvider,
    StorageUnavailable,
    UploadGrant,
    get_storage_provider,
)

_UNSET: Any = object()

_WRITE_ROLES: dict[str, tuple[str, ...]] = {
    "account": PIPELINE_WRITE_ROLES,
    "opportunity": PIPELINE_WRITE_ROLES,
    "lead": LEAD_WRITE_ROLES,
    "contact": CONTACT_WRITE_ROLES,
}


class DocumentService(TenantScopedService):
    def __init__(self, session, actor, storage: StorageProvider | None = None) -> None:
        super().__init__(session, actor)
        self._storage = storage or get_storage_provider()
        self._settings = get_settings()


    def _allowed_content_types(self):
        raw = self._settings.DOCUMENT_ALLOWED_CONTENT_TYPES.strip()
        if not raw:
            return None
        return frozenset(x.strip().lower() for x in raw.split(",") if x.strip())

    async def _authorize_parent_read(
        self, entity_type: str, entity_id: uuid.UUID, *, for_write: bool = False
    ) -> Any:
        if entity_type not in rules.DOCUMENT_ENTITY_TYPES:
            raise Validation(
                "Unsupported document entity type.",
                details={"entity_type": entity_type},
            )
        if entity_type == "opportunity":
            from src.services.opportunity_service import OpportunityService

            return await OpportunityService(self.session, self.actor).get(entity_id)
        if entity_type == "account":
            from src.services.account_service import AccountService

            return await AccountService(self.session, self.actor).get(entity_id)
        if entity_type == "lead":
            from src.services.lead_service import LeadService

            return await LeadService(self.session, self.actor).get(
                entity_id, include_terminal=not for_write
            )
        from src.services.contact_service import ContactService

        return await ContactService(self.session, self.actor).get(entity_id)

    def _assert_write_authority(self, entity_type: str) -> None:
        allowed = _WRITE_ROLES.get(entity_type, ())
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role may not modify "
                f"documents on a {entity_type}.",
                details={"required": list(allowed)},
            )

    async def _load_scoped(self, document_id: uuid.UUID) -> Document:
        doc = (
            await self.session.execute(
                select(Document)
                .where(Document.org_id == self.org_id)
                .where(Document.id == document_id)
                .where(Document.is_deleted.is_(False))
            )
        ).scalar_one_or_none()
        if doc is None:
            raise NotFound("Document not found.")
        return doc

    @staticmethod
    def to_dict(doc: Document, *, mirrored: bool = False) -> dict[str, Any]:
        return {
            "id": str(doc.id),
            "entity_type": doc.entity_type.value,
            "entity_id": str(doc.entity_id),
            "mirrored": mirrored,
            "display_name": doc.display_name,
            "original_filename": doc.original_filename,
            "content_type": doc.content_type,
            "size_bytes": doc.size_bytes,
            "status": doc.status.value,
            "category": doc.category,
            "tags": list(doc.tags or []),
            "owner_user_id": str(doc.owner_user_id),
            "uploaded_by_user_id": str(doc.uploaded_by_user_id),
            "failure_reason": doc.failure_reason,
            "created_at": doc.created_at.isoformat() if doc.created_at else None,
            "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
            "archived_at": doc.archived_at.isoformat() if doc.archived_at else None,
        }


    async def initiate_upload(
        self,
        *,
        entity_type: str,
        entity_id: uuid.UUID,
        filename: str,
        content_type: str,
        size_bytes: int,
        checksum_sha256: str | None = None,
        category: str | None = None,
        tags: list[str] | None = None,
    ) -> tuple[Document, UploadGrant]:
        parent = await self._authorize_parent_read(  # noqa: F841
            entity_type, entity_id, for_write=True
        )
        self._assert_write_authority(entity_type)

        category = rules.normalize_category(category)
        if not rules.is_category_allowed(category):
            raise Validation(
                "Document type must be 32 characters or fewer.",
                details={"category": category, "suggested": list(rules.DOCUMENT_CATEGORIES)},
            )
        norm_tags = rules.normalize_tags(tags)

        if not rules.is_content_type_allowed(
            content_type, allowed=self._allowed_content_types()
        ):
            raise Validation(
                "File type is not allowed.",
                details={"content_type": content_type},
            )
        if not rules.is_size_allowed(
            size_bytes, max_bytes=self._settings.DOCUMENT_MAX_SIZE_BYTES
        ):
            raise Validation(
                "File is empty or exceeds the maximum allowed size.",
                details={
                    "size_bytes": size_bytes,
                    "max_bytes": self._settings.DOCUMENT_MAX_SIZE_BYTES,
                },
            )

        safe_name = rules.sanitize_filename(filename)
        doc_id = uuid.uuid4()
        container = self._settings.AZURE_STORAGE_CONTAINER
        object_key = rules.generate_object_key(
            org_id=self.org_id,
            entity_type=entity_type,
            entity_id=entity_id,
            document_id=doc_id,
            filename=safe_name,
        )

        doc = Document(
            id=doc_id,
            org_id=self.org_id,
            entity_type=DocumentEntityType(entity_type),
            entity_id=entity_id,
            owner_user_id=self.actor.user_id,
            uploaded_by_user_id=self.actor.user_id,
            original_filename=safe_name,
            display_name=safe_name,
            content_type=content_type.split(";")[0].strip().lower(),
            size_bytes=size_bytes,
            checksum_sha256=checksum_sha256,
            storage_provider=DocumentStorageProvider.AZURE_BLOB,
            storage_container=container,
            storage_object_key=object_key,
            status=DocumentStatus.PENDING_UPLOAD,
            category=category,
            tags=norm_tags,
        )
        self.session.add(doc)
        await self.session.flush()

        try:
            grant = await self._storage.initiate_upload(
                container=container,
                object_key=object_key,
                content_type=doc.content_type,
                max_size_bytes=self._settings.DOCUMENT_MAX_SIZE_BYTES,
                expires_in_seconds=self._settings.DOCUMENT_UPLOAD_SAS_TTL_SECONDS,
            )
        except StorageUnavailable as exc:
            raise Validation(
                "Document storage is temporarily unavailable — please retry."
            ) from exc

        await self.write_audit(
            action="document.upload_initiated",
            entity_type="documents",
            entity_id=doc.id,
            context={
                "parent_entity_type": entity_type,
                "parent_entity_id": str(entity_id),
                "filename": safe_name,
                "size_bytes": size_bytes,
                "content_type": doc.content_type,
                "provider": doc.storage_provider.value,
            },
        )
        return doc, grant

    async def complete_upload(self, *, document_id: uuid.UUID) -> Document:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(
            doc.entity_type.value, doc.entity_id, for_write=True
        )
        self._assert_write_authority(doc.entity_type.value)

        if doc.status == DocumentStatus.READY:
            return doc
        if doc.status == DocumentStatus.ARCHIVED:
            return doc
        if doc.status not in (
            DocumentStatus.PENDING_UPLOAD,
            DocumentStatus.UPLOADED,
            DocumentStatus.FAILED,
        ):
            raise Validation(
                "Document is not awaiting completion.",
                details={"status": doc.status.value},
            )

        try:
            exists = await self._storage.object_exists(
                container=doc.storage_container, object_key=doc.storage_object_key
            )
        except StorageUnavailable as exc:
            raise Validation("Storage unavailable — cannot verify upload.") from exc

        if not exists:
            raise Validation(
                "Upload not found in storage — the upload did not complete.",
                details={"status": doc.status.value},
            )

        meta = await self._storage.read_metadata(
            container=doc.storage_container, object_key=doc.storage_object_key
        )
        if doc.size_bytes is not None and meta.size_bytes != doc.size_bytes:
            doc.status = DocumentStatus.FAILED
            doc.failure_reason = (
                f"Size mismatch: declared {doc.size_bytes}, stored "
                f"{meta.size_bytes}."
            )
            await self.session.flush()
            await self.write_audit(
                action="document.upload_failed",
                entity_type="documents",
                entity_id=doc.id,
                context={"reason": "size_mismatch", "stored": meta.size_bytes},
            )
            raise Validation(doc.failure_reason)

        doc.size_bytes = meta.size_bytes
        doc.status = DocumentStatus.READY
        doc.failure_reason = None
        await self.session.flush()
        await self.write_audit(
            action="document.upload_completed",
            entity_type="documents",
            entity_id=doc.id,
            context={
                "parent_entity_type": doc.entity_type.value,
                "parent_entity_id": str(doc.entity_id),
                "size_bytes": meta.size_bytes,
                "scan": "skipped_deferred",
            },
        )
        return doc

    async def retry_failed(
        self, *, document_id: uuid.UUID
    ) -> tuple[Document, UploadGrant]:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(
            doc.entity_type.value, doc.entity_id, for_write=True
        )
        self._assert_write_authority(doc.entity_type.value)
        if doc.status != DocumentStatus.FAILED:
            raise Validation(
                "Only a failed upload can be retried.",
                details={"status": doc.status.value},
            )
        doc.status = DocumentStatus.PENDING_UPLOAD
        doc.failure_reason = None
        await self.session.flush()
        grant = await self._storage.initiate_upload(
            container=doc.storage_container,
            object_key=doc.storage_object_key,
            content_type=doc.content_type,
            max_size_bytes=self._settings.DOCUMENT_MAX_SIZE_BYTES,
            expires_in_seconds=self._settings.DOCUMENT_UPLOAD_SAS_TTL_SECONDS,
        )
        await self.write_audit(
            action="document.upload_retried",
            entity_type="documents",
            entity_id=doc.id,
            context={"parent_entity_id": str(doc.entity_id)},
        )
        return doc, grant


    async def list_for_record(
        self, *, entity_type: str, entity_id: uuid.UUID
    ) -> list[Document]:
        parent = await self._authorize_parent_read(entity_type, entity_id)
        own = (
            await self.session.execute(
                select(Document)
                .where(Document.org_id == self.org_id)
                .where(Document.entity_type == DocumentEntityType(entity_type))
                .where(Document.entity_id == entity_id)
                .where(Document.is_deleted.is_(False))
                .order_by(Document.created_at.desc())
            )
        ).scalars().all()
        mirrored = await self._mirrored_from_conversion(entity_type, parent)
        return [*own, *mirrored]

    async def _mirrored_from_conversion(
        self, entity_type: str, parent: Any
    ) -> list[Document]:
        if entity_type != "lead":
            return []
        opp_id = getattr(parent, "converted_opportunity_id", None)
        if opp_id is None:
            return []
        from src.services.opportunity_service import OpportunityService

        try:
            await OpportunityService(self.session, self.actor).get(opp_id)
        except NotFound:
            return []
        rows = (
            await self.session.execute(
                select(Document)
                .where(Document.org_id == self.org_id)
                .where(Document.entity_type == DocumentEntityType.OPPORTUNITY)
                .where(Document.entity_id == opp_id)
                .where(Document.is_deleted.is_(False))
                .order_by(Document.created_at.desc())
            )
        ).scalars().all()
        return list(rows)

    async def get(self, document_id: uuid.UUID) -> Document:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(doc.entity_type.value, doc.entity_id)
        return doc

    async def create_download_access(
        self, *, document_id: uuid.UUID
    ) -> tuple[Document, DownloadGrant]:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(doc.entity_type.value, doc.entity_id)
        if doc.status not in (DocumentStatus.READY, DocumentStatus.ARCHIVED):
            raise Validation(
                "Document is not available for download.",
                details={"status": doc.status.value},
            )
        try:
            grant = await self._storage.create_download_access(
                container=doc.storage_container,
                object_key=doc.storage_object_key,
                download_filename=doc.display_name,
                content_type=doc.content_type,
                expires_in_seconds=self._settings.DOCUMENT_DOWNLOAD_SAS_TTL_SECONDS,
            )
        except StorageUnavailable as exc:
            raise Validation("Storage unavailable — cannot create download link.") from exc
        await self.write_audit(
            action="document.downloaded",
            entity_type="documents",
            entity_id=doc.id,
            context={"parent_entity_id": str(doc.entity_id)},
        )
        return doc, grant


    async def update_metadata(
        self,
        *,
        document_id: uuid.UUID,
        display_name: Any = _UNSET,
        category: Any = _UNSET,
        tags: Any = _UNSET,
    ) -> Document:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(
            doc.entity_type.value, doc.entity_id, for_write=True
        )
        self._assert_write_authority(doc.entity_type.value)

        changes: dict[str, Any] = {}
        if display_name is not _UNSET:
            new_name = rules.sanitize_filename(display_name)
            if not new_name or new_name == "file":
                raise Validation("A display name is required.")
            if new_name != doc.display_name:
                changes["display_name"] = {"from": doc.display_name, "to": new_name}
                doc.display_name = new_name
        if category is not _UNSET:
            category = rules.normalize_category(category)
            if not rules.is_category_allowed(category):
                raise Validation(
                    "Document type must be 32 characters or fewer.",
                    details={"category": category,
                             "suggested": list(rules.DOCUMENT_CATEGORIES)},
                )
            if category != doc.category:
                changes["category"] = {"from": doc.category, "to": category}
                doc.category = category
        if tags is not _UNSET:
            norm = rules.normalize_tags(tags)
            if norm != list(doc.tags or []):
                changes["tags"] = {"from": list(doc.tags or []), "to": norm}
                doc.tags = norm

        if not changes:
            return doc
        await self.session.flush()
        await self.write_audit(
            action="document.updated",
            entity_type="documents",
            entity_id=doc.id,
            context={"changes": changes},
        )
        return doc

    async def rename(self, *, document_id: uuid.UUID, display_name: str) -> Document:
        return await self.update_metadata(
            document_id=document_id, display_name=display_name
        )

    async def archive(self, *, document_id: uuid.UUID) -> Document:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(
            doc.entity_type.value, doc.entity_id, for_write=True
        )
        self._assert_write_authority(doc.entity_type.value)
        if not rules.can_transition(doc.status.value, DocumentStatus.ARCHIVED.value):
            raise Validation(
                "Only a ready document can be archived.",
                details={"status": doc.status.value},
            )
        doc.status = DocumentStatus.ARCHIVED
        doc.archived_at = datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action="document.archived",
            entity_type="documents",
            entity_id=doc.id,
            context={"parent_entity_id": str(doc.entity_id)},
        )
        return doc

    async def restore(self, *, document_id: uuid.UUID) -> Document:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(
            doc.entity_type.value, doc.entity_id, for_write=True
        )
        self._assert_write_authority(doc.entity_type.value)
        if doc.status != DocumentStatus.ARCHIVED:
            raise Validation(
                "Only an archived document can be restored.",
                details={"status": doc.status.value},
            )
        doc.status = DocumentStatus.READY
        doc.archived_at = None
        await self.session.flush()
        await self.write_audit(
            action="document.restored",
            entity_type="documents",
            entity_id=doc.id,
            context={"parent_entity_id": str(doc.entity_id)},
        )
        return doc

    async def soft_delete(self, *, document_id: uuid.UUID) -> None:
        doc = await self._load_scoped(document_id)
        await self._authorize_parent_read(doc.entity_type.value, doc.entity_id)

        refusal = rules.self_delete_refusal(
            is_uploader=self.actor.user_id
            in (doc.owner_user_id, doc.uploaded_by_user_id),
            role=self.actor.role,
            is_restricted_partner=bool(self.actor.is_restricted_partner),
            write_roles=_WRITE_ROLES.get(doc.entity_type.value, ()),
            category=doc.category,
            status=doc.status.value,
        )
        authorised_by = "self"
        if refusal is not None:
            if self.actor.role not in DELETE_ROLES:
                raise PermissionDenied(refusal, details={"required": list(DELETE_ROLES)})
            authorised_by = "delete_role"

        doc.is_deleted = True
        doc.deleted_at = datetime.now(UTC)
        doc.deleted_by = self.actor.user_id
        await self.session.flush()
        await self.write_audit(
            action="document.deleted",
            entity_type="documents",
            entity_id=doc.id,
            context={
                "parent_entity_type": doc.entity_type.value,
                "parent_entity_id": str(doc.entity_id),
                "soft_delete": True,
                "authorised_by": authorised_by,
                "actor_role": self.actor.role,
            },
        )


    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Document], int]:
        from sqlalchemy import func

        base = (
            select(Document)
            .where(Document.org_id == self.org_id)
            .where(Document.is_deleted.is_(True))
        )
        total = int(
            (
                await self.session.execute(
                    select(func.count(Document.id))
                    .where(Document.org_id == self.org_id)
                    .where(Document.is_deleted.is_(True))
                )
            ).scalar()
            or 0
        )
        rows = list(
            (
                await self.session.execute(
                    base.order_by(Document.deleted_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        return rows, total

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        if not ids:
            return 0
        rows = (
            await self.session.execute(
                select(Document)
                .where(Document.org_id == self.org_id)
                .where(Document.id.in_(ids))
                .where(Document.is_deleted.is_(True))
            )
        ).scalars().all()
        n = 0
        for doc in rows:
            doc.is_deleted = False
            doc.deleted_at = None
            doc.deleted_by = None
            n += 1
            await self.write_audit(
                action="document.restored",
                entity_type="documents",
                entity_id=doc.id,
                context={
                    "by_role": self.actor.role,
                    "parent_entity_type": doc.entity_type.value,
                    "parent_entity_id": str(doc.entity_id),
                },
            )
        await self.session.flush()
        return n

    async def delete_blob(self, doc: Document) -> bool:
        try:
            await self._storage.delete_object(
                container=doc.storage_container,
                object_key=doc.storage_object_key,
            )
            return True
        except Exception:
            return False


    async def sweep_abandoned_uploads(self) -> int:
        from datetime import timedelta

        cutoff = datetime.now(UTC) - timedelta(
            minutes=self._settings.DOCUMENT_ABANDONED_UPLOAD_TTL_MINUTES
        )
        rows = (
            await self.session.execute(
                select(Document)
                .where(Document.org_id == self.org_id)
                .where(Document.status == DocumentStatus.PENDING_UPLOAD)
                .where(Document.is_deleted.is_(False))
                .where(Document.created_at < cutoff)
            )
        ).scalars().all()
        swept = 0
        for doc in rows:
            doc.status = DocumentStatus.FAILED
            doc.failure_reason = "Abandoned upload (never completed)."
            try:
                await self._storage.delete_object(
                    container=doc.storage_container,
                    object_key=doc.storage_object_key,
                )
            except StorageUnavailable:
                pass
            await self.write_audit(
                action="document.upload_failed",
                entity_type="documents",
                entity_id=doc.id,
                context={"reason": "abandoned"},
            )
            swept += 1
        await self.session.flush()
        return swept
