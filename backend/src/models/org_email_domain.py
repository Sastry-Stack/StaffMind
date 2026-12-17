
from __future__ import annotations

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class OrgEmailDomain(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "org_email_domains"

    domain: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)

    is_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    __table_args__ = (
        UniqueConstraint("domain", name="uq_org_email_domains_domain"),
    )

    def __repr__(self) -> str:
        return f"<OrgEmailDomain {self.domain} org={self.org_id}>"
