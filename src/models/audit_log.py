"""AuditLog — append-only BY CONVENTION, not by enforcement.

Spec: docs/03-data-model.md §3.1 audit_logs, docs/05-feature-specs/05.23-audit-trail.md.
NFR-06: every mutation + agent decision logged.

This docstring used to claim "DB role permissions deny UPDATE/DELETE on this
table". That was false and is corrected here rather than left to reassure a
reader who checks the model instead of the grants: the application role holds
UPDATE, DELETE and TRUNCATE on `audit_logs` and is in fact a superuser. Nothing
in the schema or the grants stops a row being rewritten.

What IS true: no code path in this repo updates or deletes an audit row — the
service layer only inserts, and the trail deliberately survives a recycle-bin
purge (`audit_logs` carries no FK to the business tables, and the purge row is
written before the delete). So the trail is complete and correct in practice.
It is not tamper-EVIDENT, and must not be described as such to an auditor.

Hardening (a dedicated append-only role, REVOKE UPDATE/DELETE, or a trigger)
is its own change with its own migration — do not infer it from this comment.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin


class AuditLog(Base, IdMixin):
    """Append-only. No SoftDeleteMixin, no TimestampMixin (only created_at)."""

    __tablename__ = "audit_logs"

    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    def __repr__(self) -> str:
        return f"<AuditLog {self.action} {self.entity_type}:{self.entity_id}>"
