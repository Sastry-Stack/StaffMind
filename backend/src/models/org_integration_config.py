
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

FALLBACK_PLATFORM = "platform"
FALLBACK_FAIL_CLOSED = "fail_closed"
FALLBACK_MODES = (FALLBACK_FAIL_CLOSED, FALLBACK_PLATFORM)


class OrgIntegrationConfig(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "org_integration_configs"

    connector: Mapped[str] = mapped_column(String(40), nullable=False)

    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    secrets_encrypted: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    secret_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    fallback_mode: Mapped[str] = mapped_column(
        String(16), nullable=False,
        server_default=FALLBACK_FAIL_CLOSED, default=FALLBACK_FAIL_CLOSED,
    )

    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str] = mapped_column(
        String(500), nullable=False, default=""
    )

    __table_args__ = (
        UniqueConstraint("org_id", "connector", name="uq_org_integration_org_connector"),
    )

    def __repr__(self) -> str:
        return f"<OrgIntegrationConfig {self.connector} org={self.org_id}>"


class OrgWebhookEndpoint(Base, IdMixin, TenantMixin, TimestampMixin):

    __tablename__ = "org_webhook_endpoints"

    kind: Mapped[str] = mapped_column(String(40), nullable=False)

    public_token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")

    prev_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prev_secret_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    signature_scheme: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="hmac_sha256", default="hmac_sha256"
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    last_called_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_status: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    last_error: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    call_count: Mapped[int] = mapped_column(
        nullable=False, server_default="0", default=0
    )

    __table_args__ = (
        UniqueConstraint("org_id", "kind", name="uq_org_webhook_org_kind"),
    )

    def __repr__(self) -> str:
        return f"<OrgWebhookEndpoint {self.kind} org={self.org_id}>"
