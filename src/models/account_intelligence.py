"""AccountIntelligence — the market intelligence an enrichment run produced.

AGT-01 already searches the web and comes back with employee counts, named
decision-makers, recent news and the source URLs behind each. Until now only
`industry` and `revenue_band` survived approval: everything else was rendered
once in the drawer and thrown away the moment the panel closed. This is where
the rest lives.

Deliberately NOT columns on `accounts`:
  * These are OBSERVATIONS about a company at a point in time, not attributes
    of our sales relationship with it. They go stale, they carry provenance,
    and they are only as good as the run that produced them — none of which is
    true of the account's own fields.
  * They are lists, not scalars. Modelling "the three people we think decide"
    as account columns would be a schema change every time the shape moved.

Deliberately NOT Contacts either: a decision-maker found by a web search is a
LEAD on who to talk to, not a person we have a relationship with. Auto-creating
contacts from search results would put unverified names into the StaffMind's own
address book and into every picker that reads it. Promoting one to a real
Contact stays a human act.

ONE ROW PER ACCOUNT — the current picture, upserted on each approved run. Run
history is not lost: every run is an `AgentDecision` with its full output, and
`agent_decision_id` below points at the one this row came from.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class AccountIntelligence(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "account_intelligence"
    __table_args__ = (
        # One current picture per account. The upsert target.
        UniqueConstraint("account_id", name="uq_account_intelligence_account"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: [{name, title, source_url}] — who the research thinks decides.
    decision_makers: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    #: [{headline, source, date, url}] — what has happened recently.
    recent_news: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    #: Every URL the run searched or cited. The reason a reader can check us.
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    #: False when the model fell back to training data — the difference between
    #: "we looked this up" and "we remembered it", which changes how much a
    #: seller should trust the row. Never hidden.
    web_search_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: When the intelligence was gathered — NOT when the row was written. The
    #: distinction matters once a refresh cadence exists.
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Which agent produced it (AGT-01 today; a licensed provider later).
    source_agent: Mapped[str | None] = mapped_column(String(40), nullable=True)
    #: The governed decision a human approved to put this here. SET NULL rather
    #: than CASCADE: if the decision is ever purged the intelligence is still
    #: true, it just loses its receipt.
    agent_decision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
