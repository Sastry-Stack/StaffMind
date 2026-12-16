"""LlmConfig — per-org AI model configuration (ADR-010 Phase 2).

One row per org. Absent row = "inherit the platform default", which is why
`provider_kind` defaults to `default` rather than to a concrete provider: an
org that has never opened the screen must behave exactly as it did before this
table existed.

The API key is stored **encrypted** via `src.core.secret_box` (the same box
that protects SMTP relay passwords — one canonical secret path, rule 12) and
is NEVER returned by a read: the service hands out a mask.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LlmConfig(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "llm_configs"

    #: "default" (inherit env) | "claude" | "openai_compat"
    provider_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="default", server_default="default"
    )
    #: OpenAI-compatible base URL, including the version segment.
    base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    #: Fernet ciphertext — never plaintext, never returned to a client.
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Model used when no per-agent/class route matches.
    default_model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    #: {"extraction": "gpt-4o-mini", "AGT-RC": "claude-3-5-sonnet", ...}
    routes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    #: Off = ignore this row entirely and use the platform default. Lets an
    #: admin park a configuration without deleting its credentials.
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    #: Result of the last "Test connection" — so the screen can show truth
    #: rather than hope. Never contains the key.
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str] = mapped_column(
        String(500), nullable=False, default=""
    )
