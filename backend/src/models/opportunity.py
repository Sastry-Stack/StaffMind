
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
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True, index=True
    )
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

    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="RESTRICT"), nullable=True
    )

    close_outcome: Mapped[CloseOutcome | None] = mapped_column(
        ENUM(CloseOutcome, values_callable=lambda x: [e.value for e in x], name="close_outcome_enum", create_type=True), nullable=True
    )
    close_outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    won_amount: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    won_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    won_amount_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_lost_reason: Mapped[ClosedLostReason | None] = mapped_column(
        ENUM(ClosedLostReason, values_callable=lambda x: [e.value for e in x], name="closed_lost_reason_enum", create_type=True), nullable=True
    )
    closed_lost_competitor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    closed_lost_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_won_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(String(255)), nullable=False, server_default="{}", default=list
    )
    closed_won_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    competitor_intel: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_pass_through: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    pass_through_sister_company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    proposal_url: Mapped[str | None] = mapped_column(
        String(2048), nullable=True
    )
    handoff_pushed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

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
