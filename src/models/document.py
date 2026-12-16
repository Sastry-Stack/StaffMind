"""Document — a first-class StaffMind object (NOT an Activity).

A Document owns its own metadata, ownership, lifecycle, security identity,
storage identity, record relationship and audit history. It MAY emit timeline
events (uploaded / renamed / archived / deleted), but the document itself is
the system of record — those events are projections of its state, never the
other way round.

Relationship model (Slice-0 decision A): one document belongs to ONE StaffMind
record, expressed as a constrained (`entity_type`, `entity_id`) pair — NOT an
unrestricted polymorphic FK. `entity_type` is a CHECK-constrained enum and the
parent's existence + authorization is validated at the service layer through
the parent entity's scoped `.get()` loader (org + region + restricted-partner,
404 on miss). Storage identity (provider/container/object_key) is server-owned
and NEVER returned to the client.

Migration: 0048_documents.
"""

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
    PENDING_UPLOAD = "pending_upload"  # row created, blob not yet uploaded
    UPLOADED = "uploaded"              # blob verified present + size ok
    SCANNING = "scanning"             # reserved — malware scan in progress (deferred)
    READY = "ready"                   # usable / downloadable
    QUARANTINED = "quarantined"        # reserved — scan failed (deferred)
    FAILED = "failed"                 # upload/verify failed; retryable
    ARCHIVED = "archived"             # soft-hidden but retained


class DocumentStorageProvider(str, enum.Enum):
    AZURE_BLOB = "azure_blob"
    # SHAREPOINT = "sharepoint"  # future optional provider — NOT implemented


class Document(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "documents"
    # Fetch server-side defaults (created_at/updated_at) via RETURNING on BOTH
    # INSERT and UPDATE. Without this, `updated_at` (onupdate=now()) is expired
    # after an UPDATE flush, so reading it in a sync serializer (to_dict) after
    # complete/rename triggers a lazy load → MissingGreenlet in the async app.
    __mapper_args__ = {"eager_defaults": True}

    # --- StaffMind relationship (constrained, one-record) ---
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

    # --- ownership ---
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

    # --- content metadata ---
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Client-declared SHA-256 (hex). Azure exposes MD5 on properties, not
    # SHA-256, without a download — so this is stored as declared and used for
    # tamper-evidence/audit, while completion verifies existence + size.
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # --- storage identity (server-owned, never returned to client) ---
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

    # --- lifecycle ---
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

    # --- labels ---
    # Category is a lowercase key from document_rules.DOCUMENT_CATEGORIES,
    # validated at the service layer (String, not a DB enum, so the list can
    # evolve without a migration). NULL = uncategorised.
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Normalised free-text tags (lowercased/deduped/capped by the rules).
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), nullable=False, server_default="{}", default=list
    )

    __table_args__ = (
        # The hot query: "documents for this record", org-scoped, newest first.
        Index(
            "ix_documents_org_entity",
            "org_id",
            "entity_type",
            "entity_id",
        ),
    )
