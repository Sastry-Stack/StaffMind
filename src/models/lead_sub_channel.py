"""LeadSubChannel — admin-managed catalog of second-level lead sources.

FR-L-06 in the Vision & Requirements doc calls out a 2-level taxonomy:
  Level 1: SourceChannel enum (Inbound Marketing, Outbound Marketing, …)
           — stored on Lead.source_channel and displayed via lead_sources.
  Level 2: Sub-channel — the specific origin under the channel
           (LinkedIn, Google Ads, Webinar, Cold Email, …).

Before this slice, the sub-channel was free-text on every lead row. That
let marketing teams invent campaign-specific tags on the fly (good for
expressiveness) but also let typos fragment the data (e.g. "LinkedIn"
vs "Linkedin" reporting as separate buckets).

This table introduces an OPTIONAL catalog: admins can pre-seed common
sub-channels per source channel, and the lead-creation form offers them
as autocomplete suggestions via HTML <datalist>. Free-text typing is
still allowed (preserves FR-L-06 expressiveness) — the catalog only
narrows typos, it doesn't constrain the input.

Scoping: each row is parented by `source_channel` (string FK to the
SourceChannel enum). "LinkedIn" under Inbound Marketing is a distinct
row from "LinkedIn" under Outbound Marketing because the engagement
semantics differ.

Spec: docs/lead-redesign.md §3 (config foundation), FR-L-06.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LeadSubChannel(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "lead_sub_channels"

    # Parent channel — references SourceChannel enum values (stored as
    # string for forward compatibility with admin-added channels in the
    # future Phase 2 refactor).
    source_channel: Mapped[str] = mapped_column(String(40), nullable=False)
    # The display label admins see in Settings and users see in the
    # Create-Lead combobox. Also the value that lands in
    # Lead.source_sub_channel.
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    # Optional emoji / glyph for consistency with LeadSource.
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
    )
    # is_active=false hides from the combobox but keeps the value readable
    # on any leads already tagged with it (Iron Rule: never break
    # referential reads).
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        # An admin can't create two "LinkedIn" rows under the same channel
        # within the same org. Different channels (Inbound vs Outbound)
        # CAN both have a "LinkedIn" row — the unique key spans channel.
        UniqueConstraint(
            "org_id", "source_channel", "label",
            name="uq_lead_sub_channels_org_channel_label",
        ),
    )

    def __repr__(self) -> str:
        return f"<LeadSubChannel {self.source_channel}::{self.label}>"
