"""Account — customer / prospect logo. Dedup via normalized_name + pg_trgm.

Spec: §03.2 accounts.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class RevenueBand(str, enum.Enum):
    UNKNOWN = "unknown"
    UNDER_50M = "under_50m"
    FROM_50M_TO_250M = "from_50m_to_250m"
    FROM_250M_TO_1B = "from_250m_to_1b"
    OVER_1B = "over_1b"


class AccountStatus(str, enum.Enum):
    PROSPECT = "prospect"
    ACTIVE_CUSTOMER = "active_customer"
    INACTIVE = "inactive"
    LOST = "lost"
    DO_NOT_PURSUE = "do_not_pursue"


class Account(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "accounts"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Dedup key — populated by trigger / app (lowercased, stripped Inc/LLC/...)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)

    # Import provenance + idempotency key (migration 0072 — the other half of
    # 0055, which gave leads and opportunities the same pair). Set ONLY by an
    # import path; NULL for everything created through the UI. The pair
    # (org_id, source_system, source_record_id) carries a partial UNIQUE index,
    # so re-running the same import cannot create a second copy of a row —
    # enforced by the database, not by a Python pre-check two concurrent
    # uploads could both pass.
    #
    # The index does NOT exclude soft-deleted rows, deliberately: a deleted
    # imported record keeps its key CLAIMED, so a re-import reports "already
    # imported" and the operator restores it from the recycle bin instead of
    # silently gaining a live twin of a row they removed.
    #
    # Until this existed, the only account-dedup was a `normalized_name` probe
    # that filtered `is_deleted = FALSE` — so a soft-deleted account did not
    # even block a re-create.
    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    revenue_band: Mapped[RevenueBand | None] = mapped_column(
        ENUM(RevenueBand, values_callable=lambda x: [e.value for e in x], name="revenue_band_enum", create_type=True),
        nullable=True,
    )
    #: The country NAME, not a code, since 0074 — "United States", not "US"
    #: (org, 2026-09-09). Normalised on every write by
    #: `countries.canonical_country`, so one country has one spelling here.
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: NULLABLE since 0077, for IMPORTS ONLY (org: "the blank region of
    #: accounts is being autopopulated by the system, i asked to leave it
    #: blank"). A migrated account whose territory the file does not state
    #: carries none, rather than the importing admin's — 1,001 accounts landed
    #: in one region, which reads as a statement about the whole book.
    #:
    #: The cost, and the reason this held out until asked twice: a region-less
    #: account is invisible to region-scoped roles, and so are its CONTACTS,
    #: which inherit scope through it. `AccountCreate` still requires one.
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    # UAT fix 2026-08-25: was a free-text string; is now a catalog FK so the
    # create/edit forms offer a searchable dropdown instead of an open text
    # box. SET NULL (not RESTRICT, unlike region_id) — industry is a
    # descriptive attribute, not structurally load-bearing, so deactivating
    # or removing an unused industry type must never block on an account.
    industry_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("industry_types.id", ondelete="SET NULL"),
        nullable=True,
    )
    employee_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_revenue_usd: Mapped[float | None] = mapped_column(
        NUMERIC(18, 2),
        nullable=True,
    )

    parent_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_sister_company: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    # Account fundamentals (migration 0044) — the enterprise field set a real
    # user expects (D365-parity), all optional. Contact/phone/web + one mailing
    # address + a designated primary contact + ownership + free-text about.
    # Deliberately no ERP fields (credit/payment terms, shipping) — those are
    # ERP/logistics-owned, not ours.
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # public/private/subsidiary/government/nonprofit — free string (no locked
    # enum, mirrors source_channel) so admins/enrichment can extend it.
    ownership: Mapped[str | None] = mapped_column(String(30), nullable=True)
    address_street1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_street2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address_state: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address_postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The account's designated primary contact (FK). NULL until one is set.
    primary_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("contacts.id", ondelete="SET NULL"),
        nullable=True,
    )

    account_status: Mapped[AccountStatus] = mapped_column(
        ENUM(AccountStatus, values_callable=lambda x: [e.value for e in x], name="account_status_enum", create_type=True),
        nullable=False,
        server_default=AccountStatus.PROSPECT.value,
        default=AccountStatus.PROSPECT,
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # ── Staffing division (0098) ──────────────────────────────────────────
    # Does Pinacca hold a signed staffing agreement (MSA) with this client?
    # `none` | `msa_signed`. Only Staffing screens show or write it; on a
    # Services account it stays NULL. DORMANCY is deliberately NOT a column —
    # it is "no activity in 30 days", derived at read time from `activities`,
    # so it can never disagree with the timeline it summarises.
    agreement_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    agreement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: When the MSA ends (0099). "MSA · active until Mar 2028", or "expires
    #: Jan 31" inside the warning window — see staffing_rules.agreement_state.
    agreement_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
