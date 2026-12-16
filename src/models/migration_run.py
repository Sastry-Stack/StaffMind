"""Migration run ledger — the history of credential-based pulls.

AMENDED 2026-08-20 at the org's request: "we can make them flexible, not strict
to one pull — establish the connection, whenever they want they can pull using
Run pull." This table was the one-time guardrail; it is now the run HISTORY,
and the pull is repeatable.

The original fear was real — "a live pull that can be re-run at will would
quietly re-import the book every time someone pressed the button" — but the
one-time constraint was never what prevented that. Per-ROW idempotency was, and
it is untouched:

    accounts       matched by normalized_name (AccountService dedup)
    contacts       matched by account + name/email
    leads          UNIQUE (org_id, source_system, source_record_id)   ← 0055
    opportunities  UNIQUE (org_id, source_system, source_record_id)   ← 0055

A second pull therefore re-reads the same Dynamics rows and SKIPS what is
already here. That is what makes "pull whenever you like" a refresh rather than
a duplication.

The DATABASE is still the policy (the rule-13 pattern), for the one thing that
genuinely needs fencing: CONCURRENCY. A partial unique index over in-flight runs
(`completed_at IS NULL`) means two people cannot pull the same entity at the
same time — the second fails at the constraint, not just in Python. The row is
claimed at the START of a pull inside the request transaction, so a pull that
fails mid-stream rolls back its claim along with everything it created, and
cannot leave an entity blocked forever.

006-INTEGRATIONS §6 ("migrate and cut over") still holds in spirit: this is a
button someone presses, never a schedule. Nothing subscribes to it, and
`tests/test_dynamics_read_only.py` asserts only the migration service and its
router can reach the connector at all.

CSV migration endpoints remain ungated — they are the corrections path, and now
also the offline alternative when no credentials are configured.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

# Connector identifiers (the `connector` column).
ODATA_CONNECTOR = "d365_odata"


class MigrationRun(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "migration_runs"

    # e.g. "d365_odata"
    connector: Mapped[str] = mapped_column(String(32), nullable=False)
    # "accounts" | "contacts" | "opportunities"
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    # Set when the pull finishes; a claimed-but-unfinished row only ever
    # exists inside the running transaction (rollback removes it).
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    run_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        # REPEATABLE since 0064, at the org's request: many completed runs per
        # org × connector × entity are allowed, because duplicates are prevented
        # per ROW (normalized-name dedup for accounts/contacts, the
        # source_record_id unique index for leads/opportunities) rather than by
        # rationing the pull.
        #
        # What stays fenced is CONCURRENCY: a partial unique index over in-flight
        # runs means two people cannot pull the same entity at once. The claim
        # and the pull share a transaction, so a crashed pull rolls its claim
        # back rather than blocking the entity forever.
        Index(
            "uq_migration_runs_inflight",
            "org_id", "connector", "entity",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index(
            "ix_migration_runs_recent",
            "org_id", "connector", "entity", "completed_at",
        ),
    )
