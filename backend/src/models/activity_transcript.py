
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, TenantMixin, TimestampMixin


class ActivityType(str, enum.Enum):
    CALL = "call"
    MEETING = "meeting"
    EMAIL = "email"
    CHAT = "chat"
    TASK = "task"
    NOTE = "note"
    OTHER = "other"


class ActionItemStatus(str, enum.Enum):
    OPEN = "open"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class RecordingProvider(str, enum.Enum):
    TEAMS_NATIVE = "teams_native"
    FIREFLIES = "fireflies"
    NOTION = "notion"
    MANUAL_UPLOAD = "manual_upload"


class TranscriptProcessed(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class TagType(str, enum.Enum):
    DECISION = "decision"
    LESSON = "lesson"
    ACTION_ITEM = "action_item"
    MENTION = "mention"
    SENTIMENT = "sentiment"


class TagApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Activity(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "activities"

    activity_type: Mapped[ActivityType] = mapped_column(
        ENUM(ActivityType, values_callable=lambda x: [e.value for e in x], name="activity_type_enum", create_type=True), nullable=False
    )
    subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    call_outcome: Mapped[str | None] = mapped_column(String(20), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=True
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leads.id", ondelete="CASCADE"), nullable=True
    )
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True
    )
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requirements.id", ondelete="CASCADE"), nullable=True
    )
    meeting_source: Mapped[str | None] = mapped_column(String(30), nullable=True)
    pain_points: Mapped[str | None] = mapped_column(Text, nullable=True)
    upcoming_projects: Mapped[str | None] = mapped_column(Text, nullable=True)

    participants: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    transcript_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    extracted_by_agent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    owner_role: Mapped[str | None] = mapped_column(String(50), nullable=True)

    hitl_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hitl_approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ActionItem(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "action_items"

    source_activity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("activities.id", ondelete="SET NULL"), nullable=True
    )
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=True
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leads.id", ondelete="CASCADE"), nullable=True
    )
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requirements.id", ondelete="CASCADE"), nullable=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=True
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    owner_role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[ActionItemStatus] = mapped_column(
        ENUM(ActionItemStatus, values_callable=lambda x: [e.value for e in x], name="action_item_status_enum", create_type=True),
        nullable=False,
        server_default=ActionItemStatus.OPEN.value,
        default=ActionItemStatus.OPEN,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MeetingTranscript(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "meeting_transcripts"

    meeting_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider: Mapped[RecordingProvider] = mapped_column(
        ENUM(RecordingProvider, values_callable=lambda x: [e.value for e in x], name="recording_provider_enum", create_type=True), nullable=False
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    participants: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    transcript_text: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_captured: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    consent_evidence_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_status: Mapped[TranscriptProcessed] = mapped_column(
        ENUM(TranscriptProcessed, values_callable=lambda x: [e.value for e in x], name="transcript_processed_enum", create_type=True),
        nullable=False,
        server_default=TranscriptProcessed.PENDING.value,
        default=TranscriptProcessed.PENDING,
    )
    summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class TranscriptTag(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "transcript_tags"

    transcript_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meeting_transcripts.id", ondelete="CASCADE"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tag_type: Mapped[TagType] = mapped_column(
        ENUM(TagType, values_callable=lambda x: [e.value for e in x], name="tag_type_enum", create_type=True), nullable=False
    )
    tag_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(NUMERIC(4, 3), nullable=False)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval_status: Mapped[TagApprovalStatus] = mapped_column(
        ENUM(TagApprovalStatus, values_callable=lambda x: [e.value for e in x], name="tag_approval_status_enum", create_type=True),
        nullable=False,
        server_default=TagApprovalStatus.PENDING.value,
        default=TagApprovalStatus.PENDING,
    )
