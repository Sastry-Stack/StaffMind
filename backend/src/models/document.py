
from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, ENUM, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class DocumentEntityType(str, enum.Enum):
    ACCOUNT = "account"
    CONTACT = "contact"
    LEAD = "lead"
    OPPORTUNITY = "opportunity"


class DocumentStatus(str, enum.Enum):
    PENDING_UPLOAD = "pending_upload"
    UPLOADED = "uploaded"
    SCANNING = "scanning"
    READY = "ready"
    QUARANTINED = "quarantined"
    FAILED = "failed"
    ARCHIVED = "archived"


class DocumentStorageProvider(str, enum.Enum):
    AZURE_BLOB = "azure_blob"


class Document(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "documents"
    __mapper_args__ = {"eager_defaults": True}

    entity_type: Mapped[DocumentEntityType] = mapped_column(
        ENUM(
            DocumentEntityType,
            values_callable=lambda x: [e.value for e in x],
            name="document_entity_type_enum",
            create_type=True,
        ),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    storage_provider: Mapped[DocumentStorageProvider] = mapped_column(
        ENUM(
            DocumentStorageProvider,
            values_callable=lambda x: [e.value for e in x],
            name="document_storage_provider_enum",
            create_type=True,
        ),
        nullable=False,
        server_default=DocumentStorageProvider.AZURE_BLOB.value,
    )
    storage_container: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_object_key: Mapped[str] = mapped_column(String(1024), nullable=False)

    status: Mapped[DocumentStatus] = mapped_column(
        ENUM(
            DocumentStatus,
            values_callable=lambda x: [e.value for e in x],
            name="document_status_enum",
            create_type=True,
        ),
        nullable=False,
        server_default=DocumentStatus.PENDING_UPLOAD.value,
        default=DocumentStatus.PENDING_UPLOAD,
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), nullable=False, server_default="{}", default=list
    )

    __table_args__ = (
        Index(
            "ix_documents_org_entity",
            "org_id",
            "entity_type",
            "entity_id",
        ),
    )
