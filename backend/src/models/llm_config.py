
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LlmConfig(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "llm_configs"

    provider_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="default", server_default="default"
    )
    base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    routes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str] = mapped_column(
        String(500), nullable=False, default=""
    )
