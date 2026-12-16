"""Contact — person within an account. Spec: §03.2 contacts."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class Contact(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "contacts"

    #: The employing account. OPTIONAL since 0065: a migrated contact may
    #: carry an email but no company (event scans, cold lists), and refusing
    #: those loses real people. Manual creation still requires one.
    #:
    #: Consequence to remember: contacts have no region column and inherit
    #: region scope through this account, so an unparented contact is invisible
    #: to region-scoped actors (pre_sales, restricted_partner) by design —
    #: there is no region to check. See 0065 and `ContactService.list`.
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    #: NULLABLE since 0075. Dynamics requires only a last name, so a real
    #: export carries rows with the first name blank; a badge scan can arrive
    #: with neither, just an address. NULL means "nobody recorded it" — never
    #: "", which would make every nameless contact compare EQUAL, the same
    #: hazard the address fields below document. At least one of first name,
    #: last name or email is still required (`ContactService.create`): a row
    #: with none of the three is not a person.
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: OPTIONAL since 0066: 305 migrated people have a name and a job but no
    #: address (badge scans, phone-only relationships). NULL means "unknown" —
    #: never '' , which would make every address-less contact compare equal and
    #: collapse them into one during dedup. A contact with no email cannot be
    #: sent to; the recipient guard and EmailService.send both refuse it.
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    title: Mapped[str | None] = mapped_column(String(150), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Standing context about the person (migration 0096) — what is true until
    #: someone changes it, not an event. Deliberately NOT an Activity: a NOTE
    #: activity is dated evidence that contact happened, and writing a note to
    #: yourself is not contact. Nothing in `contact_relationship_rules` reads
    #: this, so a well-documented contact never scores as a well-worked one.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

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
    # This is what `0066_contact_email_optional` asked for and left undone.
    # Contact dedup ran on EMAIL, and 0066 made email optional, so an
    # address-less contact fell back to (first_name, last_name, account_id) —
    # which collapses two genuinely different "John Smith" at one account into
    # a single row. Every D365 export carries the contact GUID in column 1, so
    # the key was in the file all along; only the column was missing.
    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    is_decision_maker: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    is_influencer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    in_buying_committee: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # HubSpot-style contact properties — added in migration 0026. All
    # nullable; semantics live with the frontend redesign:
    #   lifecycle_stage  : subscriber / lead / mql / sql / opportunity /
    #                      customer / evangelist / other (free-text;
    #                      org-customisable later)
    #   lead_status      : user-set status — distinct from the derived
    #                      `latest_lead_status` denorm on the list endpoint,
    #                      which reads from related leads
    #   preferred_channel: email / phone / sms / whatsapp / teams / slack
    #   last_interaction_at: user-settable date of last touchpoint; complements
    #                      the derived `last_activity_at` from activities
    lifecycle_stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    lead_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    preferred_channel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_interaction_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── Staffing division (0098) ──────────────────────────────────────────
    # A HIRING MANAGER is a client person who owns open roles and decides who
    # is hired — the person Staffing leads are raised against. Everyone else at
    # the client is an ordinary contact. `contact_department` is the CLIENT's
    # department ("Mainframe Platforms"), not a Pinacca one.
    is_hiring_manager: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    contact_department: Mapped[str | None] = mapped_column(String(150), nullable=True)
    # Staffing "Contact details" card + follow-up (0099). All optional.
    reports_to: Mapped[str | None] = mapped_column(String(150), nullable=True)
    team_size: Mapped[str | None] = mapped_column(String(50), nullable=True)
    hires_for: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_source: Mapped[str | None] = mapped_column(String(100), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    next_follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_follow_up_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
