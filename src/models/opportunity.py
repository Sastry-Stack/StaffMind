"""Opportunity — the qualified pursuit. Spec: §03.3 opportunities."""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class OppStage(str, enum.Enum):
    QUALIFYING = "qualifying"
    DEVELOPING = "developing"
    PROPOSING = "proposing"
    CLOSING = "closing"


class OppSubStatus(str, enum.Enum):
    NEGOTIATION = "negotiation"
    BAFO = "bafo"


class OppHeat(str, enum.Enum):
    SIZZLING = "sizzling"
    HOT = "hot"
    WARM = "warm"
    COLD = "cold"
    COMATOSE = "comatose"


class EngagementType(str, enum.Enum):
    T_AND_M = "t_and_m"
    FIXED_BID = "fixed_bid"
    MANAGED_SERVICES = "managed_services"
    MIXED = "mixed"


class CloseOutcome(str, enum.Enum):
    WON = "won"
    WON_PROVISIONAL = "won_provisional"
    LOST = "lost"


class ClosedLostReason(str, enum.Enum):
    PRICE = "price"
    BUDGET = "budget"
    COMPETITION = "competition"
    PROJECT_CANCELLED = "project_cancelled"
    DECISION_MAKER_CHANGE = "decision_maker_change"
    LACK_OF_FUNDING = "lack_of_funding"
    CUSTOMER_DISLIKE = "customer_dislike"
    OTHER = "other"
    # V&R Closure §3.2 SC #8 — expanded taxonomy so seed/UX no longer
    # remap "Lost to Incumbent" → COMPETITION (which lost fidelity).
    # Each new value is migrated via alembic/versions/0006_closed_lost_expansion.py
    # using Postgres `ALTER TYPE ... ADD VALUE IF NOT EXISTS`.
    LOST_TO_INCUMBENT = "lost_to_incumbent"
    BUDGET_CUT = "budget_cut"
    PROJECT_DEFERRED = "project_deferred"
    TIMING_MISALIGNED = "timing_misaligned"
    INTERNAL_BUILD = "internal_build"
    NO_DECISION = "no_decision"
    CHAMPION_LEFT = "champion_left"


class PartnerType(str, enum.Enum):
    SOLUTION = "solution"
    TECHNOLOGY = "technology"


class Opportunity(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "opportunities"

    short_id: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    #: NULLABLE since 0076, for IMPORTS ONLY. A deal that already exists in
    #: Dynamics whose account has not been migrated yet is still a real deal
    #: with a real value; refusing it lost it. `source_account_name` below
    #: carries the company the file named so the record is unlinked, not
    #: anonymous. `OpportunityCreate` still requires it — a human creating a
    #: deal knows the customer.
    #:
    #: An account-less deal is ABSENT from every account-anchored read (Book of
    #: Business, forecast-by-account, the customer workspace) because they join
    #: through this column, and invisible to `restricted_partner`, whose scope
    #: is `account_id IN (allow-list)`. Fail-closed by design.
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    #: The company the IMPORT file named when we could not match it. Kept on
    #: the record rather than only in an audit row: somebody has to link this
    #: deal, and they cannot do that if the only clue is in a log.
    source_account_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    primary_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )
    originating_lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True
    )

    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    pre_sales_lead_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    service_offering_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("service_offerings.id", ondelete="RESTRICT"), nullable=False
    )

    stage: Mapped[OppStage] = mapped_column(
        ENUM(OppStage, values_callable=lambda x: [e.value for e in x], name="opp_stage_enum", create_type=True),
        nullable=False,
        server_default=OppStage.QUALIFYING.value,
        default=OppStage.QUALIFYING,
    )
    stage_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    sub_status: Mapped[OppSubStatus | None] = mapped_column(
        ENUM(OppSubStatus, values_callable=lambda x: [e.value for e in x], name="opp_sub_status_enum", create_type=True), nullable=True
    )
    heat: Mapped[OppHeat] = mapped_column(
        ENUM(OppHeat, values_callable=lambda x: [e.value for e in x], name="opp_heat_enum", create_type=True),
        nullable=False,
        server_default=OppHeat.COLD.value,
        default=OppHeat.COLD,
    )
    probability_pct: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
    )
    has_promise: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    tcv_amount: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    tcv_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    expected_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    engagement_type: Mapped[EngagementType | None] = mapped_column(
        ENUM(EngagementType, values_callable=lambda x: [e.value for e in x], name="engagement_type_enum", create_type=True), nullable=True
    )
    rfp_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    poc_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)

    #: NULLABLE since 0076, for IMPORTS ONLY: a deal whose account is unknown
    #: or itself region-less has no territory to inherit, and guessing one
    #: files real revenue under a region that never worked it. NULL is
    #: invisible to region-scoped roles (fail-closed).
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="RESTRICT"), nullable=True
    )

    close_outcome: Mapped[CloseOutcome | None] = mapped_column(
        ENUM(CloseOutcome, values_callable=lambda x: [e.value for e in x], name="close_outcome_enum", create_type=True), nullable=True
    )
    close_outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The FINAL amount, captured at close (migration 0071). Distinct from
    # `tcv_amount`, which is the PURSUIT ESTIMATE and must survive the close
    # unchanged — overwriting it (as SisterCompanyService used to) destroys the
    # estimate the forecast was built on, so "what did we think" and "what did
    # we win" can never be compared again.
    #
    # NULL means "not captured" and is the state of every deal won before this
    # landed; `booked_amount()` (src/services/booked_amount.py) is the ONE place
    # that resolves NULL back to `tcv_amount`. Never read these three directly
    # in a won-revenue path — the tripwire in tests/test_booked_amount.py
    # enforces that, because a single consumer reading `tcv_amount` while the
    # rest read the resolver is how the product ends up reporting two different
    # won-revenue figures.
    won_amount: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    # Its own currency: a deal pursued in USD can contract in EUR, and the won
    # aggregates GROUP BY currency. DB check constraint: set with won_amount or
    # not at all.
    won_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    # 'rep_entry' | 'clm_contract' | 'd365_import' — provenance is what makes
    # this field RETIRABLE once CLM is the authority: without it you cannot tell
    # a typed estimate from a contracted figure, so you cannot know which rows
    # to trust when you stop capturing it.
    won_amount_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_lost_reason: Mapped[ClosedLostReason | None] = mapped_column(
        ENUM(ClosedLostReason, values_callable=lambda x: [e.value for e in x], name="closed_lost_reason_enum", create_type=True), nullable=True
    )
    closed_lost_competitor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    closed_lost_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Mirror of the closed_lost_* trio, but for wins. Free-text values (not an
    # enum) because win reasons are less analytically categorised than losses,
    # and MULTI-VALUED since 2026-08-13 (migration 0058): a deal is rarely won
    # for one reason, and the old scalar column forced the seller to pick one
    # and discard the rest. An ARRAY rather than a delimited string so each
    # reason stays atomic and queryable (`= ANY`, `&&`, GIN-indexed) — a joined
    # string would make "Pricing, Speed" a different value from "Speed,
    # Pricing" and count orderings instead of reasons.
    # Empty list = no reason recorded; there is no NULL state to disambiguate.
    closed_won_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String(255)), nullable=False, server_default="{}", default=list
    )
    closed_won_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Slice E (migration 0015) — general deal notes editable during the
    # active lifecycle. Separate from closed_lost_notes, which is scoped
    # to closed-lost audit context.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Live competitor intelligence captured during the sales cycle.
    # Distinct from closed_lost_competitor (single name, set at close):
    # this is multi-line narrative for ongoing deals (who's competing,
    # their positioning, BAFO pressure, etc.). Migration 0023.
    competitor_intel: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_pass_through: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    pass_through_sister_company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    # Phase 5 — FR-OP-05: stable URL to the latest proposal artefact.
    proposal_url: Mapped[str | None] = mapped_column(
        String(2048), nullable=True
    )
    # Phase 5 — FR-OC-08: when the closed-won handoff was pushed to the
    # Delivery PMO MIS. Used to dedup the push + drive retry logic.
    handoff_pushed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # MVP-1 — CLM sync fields (RD §B.6). StaffMind stores ONLY these sync fields;
    # CLM ("Claim") owns contract creation/execution. Set by the outbound
    # request intent (clm_request_id + contract_status=requested) and by the
    # inbound contract-executed webhook (contract_id/number, dates, value,
    # contract_status=executed). NEVER rebuild contracting here.
    clm_request_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contract_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contract_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contract_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    contract_value: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    contract_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    contract_effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_expiration_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_renewal_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_last_sync_ts: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Import provenance + idempotency key (migration 0055). Set ONLY by an
    # import path; NULL for everything created through the UI. The pair
    # (org_id, source_system, source_record_id) carries a partial UNIQUE index.
    # This matters more here than anywhere else: a duplicated opportunity
    # double-counts weighted pipeline, gap and coverage, so an import that is
    # not idempotent is a revenue-reporting defect, not just untidy data.
    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "short_id", name="uq_opportunities_org_id_short_id"),
    )


class OpportunityPartner(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "opportunity_partners"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    partner_name: Mapped[str] = mapped_column(String(255), nullable=False)
    partner_type: Mapped[PartnerType] = mapped_column(
        ENUM(PartnerType, values_callable=lambda x: [e.value for e in x], name="partner_type_enum", create_type=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("opportunity_id", "partner_name", "partner_type",
                         name="uq_opportunity_partners_unique"),
    )


class OpportunityServiceOffering(Base, IdMixin, TenantMixin, TimestampMixin):
    """ADDITIONAL (non-primary) service offerings on a deal that spans several
    Pinacca services. The PRIMARY offering stays on
    ``opportunities.service_offering_id`` — it alone owns TCV / Book-of-Business
    / forecast attribution (unchanged). These rows are INFORMATIONAL only, so
    revenue is never split or double-counted across offerings (RD §H)."""

    __tablename__ = "opportunity_service_offerings"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    service_offering_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("service_offerings.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )

    __table_args__ = (
        UniqueConstraint("opportunity_id", "service_offering_id",
                         name="uq_opportunity_service_offerings_unique"),
    )
