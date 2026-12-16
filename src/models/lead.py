"""Lead — pre-opportunity record. Spec: §03.2 leads."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CHAR, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class SourceChannel(str, enum.Enum):
    INBOUND_MARKETING = "inbound_marketing"
    OUTBOUND_MARKETING = "outbound_marketing"
    SISTER_COMPANY_REFERRAL = "sister_company_referral"
    SALESPERSON_CONTACTS = "salesperson_contacts"
    PARTNER_REFERRAL = "partner_referral"
    INTERNAL_REFERRAL = "internal_referral"
    ACCOUNT_FARMING = "account_farming"
    RFP_RFI_INBOUND = "rfp_rfi_inbound"


class LeadStatus(str, enum.Enum):
    NEW = "new"
    ATTEMPTING_CONTACT = "attempting_contact"
    ENGAGED = "engaged"
    QUALIFIED = "qualified"
    CONVERTED = "converted"
    DISQUALIFIED = "disqualified"


class MqlStatus(str, enum.Enum):
    PENDING = "pending"
    AGENT_RECOMMENDED = "agent_recommended"
    APPROVED = "approved"
    REJECTED = "rejected"
    NOT_APPLICABLE = "not_applicable"


class SqlStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Lead(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "leads"

    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    primary_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )

    # Free-text reference to lead_sources.code for the actor's org. Was a
    # locked Postgres enum until 0020_source_channel_to_string; admins can
    # now add/disable codes via Settings → Lead Sources. The SourceChannel
    # Python enum remains as a constants alias for the seeded system codes.
    # NULLABLE since 0073: a lead may arrive with no Source at all.
    #
    # The D365 export's Lead Source column is mostly empty, and NOT NULL left
    # the importer choosing between losing the lead and inventing a channel.
    # NULL is how this schema states a fact it does not have — the same as
    # `currency` below ("inherit the region default at convert time") and
    # `contacts.account_id` since 0065.
    #
    # A source that IS given is still validated and must be registered and
    # active; only ABSENCE is legal. Note a source-less lead is absent from
    # every source-based filter and count, because NULL equals nothing in SQL.
    source_channel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_sub_channel: Mapped[str | None] = mapped_column(String(100), nullable=True)

    status: Mapped[LeadStatus] = mapped_column(
        ENUM(LeadStatus, values_callable=lambda x: [e.value for e in x], name="lead_status_enum", create_type=True),
        nullable=False,
        server_default=LeadStatus.NEW.value,
        default=LeadStatus.NEW,
    )

    mql_status: Mapped[MqlStatus] = mapped_column(
        ENUM(MqlStatus, values_callable=lambda x: [e.value for e in x], name="mql_status_enum", create_type=True),
        nullable=False,
        server_default=MqlStatus.PENDING.value,
        default=MqlStatus.PENDING,
    )
    mql_score: Mapped[float | None] = mapped_column(NUMERIC(5, 2), nullable=True)
    #: When a SCORE was recorded — NOT when the gate was decided. A score can be
    #: set without approving anything (`set_mql_score`, and AGT-03 writes it
    #: advisory-only), so this must not be read as an approval timestamp.
    mql_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Who decided the MQL gate, and when (migration 0059). NULL for leads
    #: approved before the columns existed — rendered as "—", never guessed.
    mql_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mql_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    sql_status: Mapped[SqlStatus] = mapped_column(
        ENUM(SqlStatus, values_callable=lambda x: [e.value for e in x], name="sql_status_enum", create_type=True),
        nullable=False,
        server_default=SqlStatus.PENDING.value,
        default=SqlStatus.PENDING,
    )
    #: Who decided the SQL gate, and when (migration 0059).
    sql_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sql_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    has_promise: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)

    first_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    #: NULLABLE since 0076, for IMPORTS ONLY. This supersedes the 2026-08-20
    #: "region default US" ruling on the import path: a default was better than
    #: refusing a file, but it put 803 migrated leads in a territory nobody
    #: chose. A lead with no account, or whose account has no region, now
    #: carries no region — invisible to region-scoped roles (fail-closed),
    #: which is the honest answer for a record whose territory is unknown.
    #: `LeadCreate` still requires one.
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="RESTRICT"), nullable=True
    )

    converted_opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    close_without_conversion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Admin cascade removal (0054). SoftDeleteMixin's is_deleted cannot carry
    # this: conversion already sets it (the lead lives on as its opportunity),
    # and the Leads list still shows those rows via include_terminal so pipeline
    # counts stay honest. This marker is set ONLY by the governed admin action
    # (LeadService.remove_converted), which also soft-deletes the opportunity the
    # lead became — so the terminal-history view can hide it while the recycle
    # bin keeps it recoverable.
    admin_removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    admin_removed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    # Import provenance + idempotency key (migration 0055). Set ONLY by an
    # import path; NULL for everything created through the UI. The pair
    # (org_id, source_system, source_record_id) carries a partial UNIQUE index,
    # so re-running the same import cannot create a second copy of a row —
    # enforced by the database, not by a Python pre-check that two concurrent
    # uploads could both pass.
    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Estimated value captured at lead time (rep's gut estimate before the
    # opportunity TCV is hammered out). NULL means "no estimate yet" — the
    # convert path will surface it as the default tcv_amount when present.
    # Spec: gap closed after Step 1 review of the Lead module.
    estimated_value: Mapped[Decimal | None] = mapped_column(NUMERIC(18, 2), nullable=True)
    # ISO 4217 currency code (USD/EUR/etc). NULL means "inherit region
    # default at convert time".
    currency: Mapped[str | None] = mapped_column(CHAR(3), nullable=True)

    # V&R §3.2 SC #3 — Teams-first capture timing. Milliseconds from POST
    # request start to lead-row persisted (commit/flush). NULL for leads not
    # captured via the Teams-bot path (email-inbound, manual, etc.). Used by
    # /reports/sales-leader-dashboard to compute p50/p95 vs the 30s target.
    capture_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Per-lead BANT qualification checklist (advisory). The SQL approval is
    # the formal qualification gate; BANT informs the approver and gives
    # sales-ops/leadership a visible coverage signal. JSONB so the criteria
    # set can evolve without a schema migration each time. Shape:
    # { "budget": bool, "authority": bool, "need": bool, "timeline": bool,
    #   "competitive": bool }. NULL = no ticks recorded (treat as all false).
    bant_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Inline capture of the person + company (migration 0043). A real inbound
    # lead arrives as "who + where + what" BEFORE any Contact/Account exists;
    # these let a rep log it in one step. On convert_lead they seed the Contact
    # (person fields) and find-or-create the Account (company_name) so nothing
    # is re-keyed. All nullable — a lead linked to an existing contact/account
    # simply leaves them empty.
    contact_first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    contact_title: Mapped[str | None] = mapped_column(String(150), nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Company details for a NEW-company lead (0097): carried onto the account
    # on conversion; never set on a lead against an existing account.
    company_website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    company_industry_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("industry_types.id", ondelete="SET NULL"), nullable=True
    )
    company_employee_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    company_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    company_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── Staffing division (0098) ──────────────────────────────────────────
    # NULL on every Services lead. See `src/services/staffing_rules.py` for the
    # vocabularies; the lifecycle of a Staffing lead reuses `status`
    # (new → engaged ["Working"] → converted | disqualified).
    staffing_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    hiring_manager_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )
    #: Where the need came from: `sales_outreach` (we found it) or
    #: `hiring_manager` (they came to us).
    lead_origin: Mapped[str | None] = mapped_column(String(30), nullable=True)
    #: Where the lead STARTED (0115): `account` · `contact` · `account_hm` ·
    #: `new_company` (staffing_rules.LEAD_STARTS). Null on older leads.
    lead_start: Mapped[str | None] = mapped_column(String(20), nullable=True)
    estimated_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Staffing estimates (0101) — optional, per type (staffing_rules
    #: .LEAD_MONEY_FIELDS); they pre-fill the requirements on conversion.
    est_bill_rate: Mapped[Decimal | None] = mapped_column(NUMERIC(12, 2), nullable=True)
    est_pay_rate: Mapped[Decimal | None] = mapped_column(NUMERIC(12, 2), nullable=True)
    est_salary: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    est_fee_pct: Mapped[Decimal | None] = mapped_column(NUMERIC(5, 2), nullable=True)
    est_project_value: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    est_project_cost: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
