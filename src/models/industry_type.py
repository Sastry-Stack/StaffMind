"""Industry Type — a shared, global catalog (UAT fix 2026-08-25).

Deliberately global, not per-org (unlike Region / Service Offering): an
industry is a standard taxonomy (Financial Services, Healthcare, ...), not a
fact specific to one org's own business. One shared list — with self-serve
"add new" open to the same roles who could type anything into the old
free-text field — avoids every org re-typing the same ~30 industries from
scratch. Mirrors the Region model shape (global reference table, `is_active`
hides it from new pickers without breaking accounts that already reference
it).
"""

from __future__ import annotations

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TimestampMixin


class IndustryType(Base, IdMixin, TimestampMixin):
    __tablename__ = "industry_types"

    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    # Hidden from create-pickers when False; existing accounts that already
    # reference it continue to display normally (same convention as Region).
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    def __repr__(self) -> str:
        return f"<IndustryType {self.name}>"
