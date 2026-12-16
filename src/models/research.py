"""Company research: subjects, runs, costs, facts, items, competitors, views.

Spec: docs/superpowers/specs/2026-11-03-company-research-design.md

Research never writes to a record. Everything here is the Researcher's own
work product, scoped by `org_id` like every other business table.

Cascade policy: a subject's facts, items, competitor links and views go with
the subject; runs and cost lines outlive it (SET NULL) so the spend ledger
keeps its history after a person is purged or unfollowed. A person's
AgentDecision rows (no FK: `linked_entity_*` is a loose pair) are deleted with
the person by the trigger in migration 0109.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, TenantMixin, TimestampMixin


def _fk(target: str, ondelete: str, *, nullable: bool) -> Mapped[Any]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable
    )


class ResearchSubject(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_subjects"

    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # company|person
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    website_domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    company_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    registry: Mapped[str | None] = mapped_column(String(20), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    account_id: Mapped[uuid.UUID | None] = _fk("accounts.id", "CASCADE", nullable=True)
    lead_id: Mapped[uuid.UUID | None] = _fk("leads.id", "CASCADE", nullable=True)
    contact_id: Mapped[uuid.UUID | None] = _fk("contacts.id", "CASCADE", nullable=True)
    company_subject_id: Mapped[uuid.UUID | None] = _fk(
        "research_subjects.id", "SET NULL", nullable=True
    )
    origin: Mapped[str] = mapped_column(String(20), nullable=False)  # record|followed|competitor
    followed_by_user_id: Mapped[uuid.UUID | None] = _fk("users.id", "SET NULL", nullable=True)
    followed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    watch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    follow_competitors: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    newsroom_feed_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_sweep_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_research_subjects_account", "org_id", "account_id",
            unique=True, postgresql_where=text("account_id IS NOT NULL"),
        ),
        Index(
            "uq_research_subjects_contact", "org_id", "contact_id",
            unique=True, postgresql_where=text("contact_id IS NOT NULL"),
        ),
        Index(
            "uq_research_subjects_lead_kind", "org_id", "lead_id", "kind",
            unique=True, postgresql_where=text("lead_id IS NOT NULL"),
        ),
        Index("ix_research_subjects_org_domain", "org_id", "website_domain"),
    )


class ResearchRun(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_runs"

    subject_id: Mapped[uuid.UUID | None] = _fk("research_subjects.id", "SET NULL", nullable=True)
    company_subject_id: Mapped[uuid.UUID | None] = _fk(
        "research_subjects.id", "SET NULL", nullable=True
    )
    subject_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    subject_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    agent: Mapped[str] = mapped_column(
        String(40), nullable=False, default="researcher", server_default="researcher"
    )
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sources_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Service codes not connected when THIS run ran (the brief reads them from
    #: the run it shows, never from today's connector config). NULL: older runs.
    missing_services: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    agent_decision_id: Mapped[uuid.UUID | None] = _fk(
        "agent_decisions.id", "SET NULL", nullable=True
    )


class ResearchCost(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_costs"

    run_id: Mapped[uuid.UUID] = _fk("research_runs.id", "CASCADE", nullable=False)
    subject_id: Mapped[uuid.UUID | None] = _fk("research_subjects.id", "SET NULL", nullable=True)
    company_subject_id: Mapped[uuid.UUID | None] = _fk(
        "research_subjects.id", "SET NULL", nullable=True
    )
    agent: Mapped[str] = mapped_column(String(40), nullable=False)
    service: Mapped[str] = mapped_column(String(30), nullable=False)
    units: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_research_costs_org_occurred", "org_id", "occurred_at"),
        Index("ix_research_costs_org_subject_occurred", "org_id", "subject_id", "occurred_at"),
    )


class ResearchFact(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_facts"

    subject_id: Mapped[uuid.UUID] = _fk("research_subjects.id", "CASCADE", nullable=False)
    run_id: Mapped[uuid.UUID] = _fk("research_runs.id", "CASCADE", nullable=False)
    field: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    value_number: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[date] = mapped_column(Date, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service: Mapped[str] = mapped_column(String(30), nullable=False)
    #: published|read — "read" when the page stated no publication date and
    #: `published_at` is the day it was read (owner decision 2026-11-05).
    date_basis: Mapped[str] = mapped_column(
        String(10), nullable=False, default="published", server_default="published"
    )

    __table_args__ = (
        Index("ix_research_facts_org_subject_field", "org_id", "subject_id", "field"),
        CheckConstraint(
            "date_basis IN ('published', 'read')", name="ck_research_facts_date_basis"
        ),
    )


class ResearchItem(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_items"

    subject_id: Mapped[uuid.UUID] = _fk("research_subjects.id", "CASCADE", nullable=False)
    run_id: Mapped[uuid.UUID] = _fk("research_runs.id", "CASCADE", nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    headline: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    tone: Mapped[str] = mapped_column(String(10), nullable=False)
    material: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[date] = mapped_column(Date, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service: Mapped[str] = mapped_column(String(30), nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    extra_sources: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    company_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    __table_args__ = (
        UniqueConstraint("org_id", "subject_id", "fingerprint", name="uq_research_items_fingerprint"),
        Index("ix_research_items_org_subject_published", "org_id", "subject_id", "published_at"),
    )


class ResearchCompetitor(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    __tablename__ = "research_competitors"

    subject_id: Mapped[uuid.UUID] = _fk("research_subjects.id", "CASCADE", nullable=False)
    competitor_subject_id: Mapped[uuid.UUID] = _fk(
        "research_subjects.id", "CASCADE", nullable=False
    )
    snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: published|read — as on `ResearchFact` (the citation is admitted like a fact).
    date_basis: Mapped[str] = mapped_column(
        String(10), nullable=False, default="published", server_default="published"
    )
    added_by: Mapped[str] = mapped_column(String(10), nullable=False)  # research|user
    removed_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id", "subject_id", "competitor_subject_id", name="uq_research_competitors_pair"
        ),
        CheckConstraint(
            "date_basis IN ('published', 'read')", name="ck_research_competitors_date_basis"
        ),
    )


class ResearchView(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    """When a user last looked at a subject's brief; NULL subject = the Following feed."""

    __tablename__ = "research_views"

    user_id: Mapped[uuid.UUID] = _fk("users.id", "CASCADE", nullable=False)
    subject_id: Mapped[uuid.UUID | None] = _fk("research_subjects.id", "CASCADE", nullable=True)
    last_viewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "subject_id", name="uq_research_views_user_subject"),
        Index(
            "uq_research_views_feed", "org_id", "user_id",
            unique=True, postgresql_where=text("subject_id IS NULL"),
        ),
    )
