"""Region — a sales territory, owned by ONE organization.

NOT a reference table, despite having looked like one until Phase 11.

ISO-09 allows a globally shared catalogue only where it is READ-ONLY to
tenants. `regions` failed that three ways: a tenant admin could create, rename
and deactivate rows; and — the one that decides it — a region is an
ACCESS-CONTROL dimension. `TenantScopedService.apply_region_scope` filters what
a `pre_sales` or `restricted_partner` user may see by comparing their
`actor.region_id` against a row's `region_id`.

A shared, mutable, access-control catalogue between two customers is not
reference data. It is a shared control plane. That was finding C-9; C-10 was
its write half, where a region resolved BY CODE with no org predicate let an
inbound lead be filed under another tenant's territory.

The database now refuses that outright: migration 0086 adds composite foreign
keys `(org_id, region_id) -> regions (org_id, id)` on all five referring
columns, so a cross-tenant region reference is rejected by the store rather
than merely discouraged by a service.

`code` is unique PER ORG, not globally — two customers may both operate a "US".
"""

from __future__ import annotations

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class Region(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "regions"

    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    default_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # Hidden from create-pickers when False; existing leads / opps / accounts
    # that already reference the region continue to display normally.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_regions_org_code"),
    )

    def __repr__(self) -> str:
        return f"<Region {self.code} org={self.org_id}>"
