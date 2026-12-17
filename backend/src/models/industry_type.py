
from __future__ import annotations

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TimestampMixin


class IndustryType(Base, IdMixin, TimestampMixin):
    __tablename__ = "industry_types"

    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    def __repr__(self) -> str:
        return f"<IndustryType {self.name}>"
