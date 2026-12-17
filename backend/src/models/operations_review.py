
from __future__ import annotations

from typing import Any

from sqlalchemy import Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class OperationsReview(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "operations_reviews"

    trigger: Mapped[str] = mapped_column(String(40), nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    escalations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    changed_since_prev: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
