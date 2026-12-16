"""SavedView — a user's named list view (filters + column layout) for a grid.

OWNED by one user, and since 2026-11-18 SHAREABLE — org-wide, or with named
people (migration 0096). The owner-vs-viewer model this file's previous
docstring said it would need is now here, and it is deliberately narrow: a
recipient may USE a shared view, make it their own default, hide it, or copy
it. Renaming, re-saving and deleting stay with the owner, because co-editing a
filter set means merge conflicts over somebody else's work and what people
actually want is "give me that, now let me tweak mine".

A shared view carries FILTERS, NOT ROWS. The recipient's list still runs under
their own org/region/restricted-partner scope and their personal `data_scope`,
so sharing can never widen what someone sees. That property is what makes this
safe, and `test_saved_view_sharing_live.py` asserts it rather than trusting it.

Why a table rather than localStorage (where the grid's sticky column prefs live,
see components/enterprise/gridPrefs.ts): a saved view is meant to survive. Column
stickiness is a convenience that can be rebuilt in a click; "My Q3 commit review"
is work, and losing it to a cleared cache or a second laptop would make the
feature not worth using.

`payload` is JSONB but NOT opaque — `src/schemas/saved_view.py` validates it to a
closed set of keys with bounds. A shared table that accepts arbitrary client JSON
is how one user's saved view becomes everyone's slow query.

Modelled on `src/models/bookmark.py`, which solved the same problem (per-user,
tenant-scoped, idempotent on a natural key) and whose shape is worth matching so
the two read as one family.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

# The grids that support saved views. A plain str set, not a DB enum, so adding
# a grid later is a code change rather than a migration — the same reasoning as
# BOOKMARKABLE_TYPES. These are the `entity` values EntityGrid passes as
# `savedViewsEntity`; keep them identical to the grid keys used for the
# localStorage column prefs so one user's world is described one way.
SAVED_VIEW_ENTITIES = frozenset({
    "opportunities",
    "leads",
    "accounts",
    "contacts",
    # Staffing grids (2026-11-25). Their own names, so a Services view can
    # never be applied to a Staffing grid or the other way round.
    "staffing_accounts",
    "staffing_contacts",
    "staffing_leads",
    "staffing_requirements",
})


class SavedView(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "saved_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    #: Which grid this view belongs to (one of SAVED_VIEW_ENTITIES).
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    #: What the user called it. Unique per (user, entity) so "Save" over an
    #: existing name updates rather than duplicating.
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: The view itself — validated shape, see schemas/saved_view.py.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: Applied automatically when the user opens the grid with no drill-through
    #: in the URL. At most one per (user, entity) — enforced by
    #: SavedViewService.set_default clearing the previous one in the same
    #: transaction, not by a partial index, because "no default" is also valid
    #: and a unique-where-true index cannot express "at most one" as clearly to
    #: the next reader.
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    #: private | org | users. A plain varchar, not a PG enum, so a fourth
    #: visibility later is a code change — and an unrecognised value must not
    #: make the row unreadable. `SavedViewService` resolves anything it does
    #: not know to PRIVATE: a visibility control that fails open is not one.
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default="private", server_default="private",
    )

    __table_args__ = (
        # One view per name per grid per user. Makes save idempotent and makes a
        # duplicate name a clean 409 instead of two rows the picker cannot tell
        # apart.
        UniqueConstraint(
            "org_id", "user_id", "entity", "name", name="uq_saved_view_name",
        ),
        # The only read this table ever does: my views for this grid.
        Index("ix_saved_views_owner_entity", "org_id", "user_id", "entity"),
    )


#: The visibilities a view may carry. `users` means "the rows in
#: saved_view_shares"; `org` needs no rows at all.
SAVED_VIEW_VISIBILITIES = frozenset({"private", "org", "users"})


class SavedViewShare(Base, IdMixin, TenantMixin, TimestampMixin):
    """One person a view has been shared with.

    Rows only exist for `visibility == 'users'`. Org-wide sharing is the
    absence of this table, not a row per employee — otherwise publishing a view
    in a 500-person org would write 500 rows and then have to maintain them as
    people join and leave.
    """

    __tablename__ = "saved_view_shares"

    view_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("saved_views.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    #: Who shared it. NOT always the view's current owner — an admin who
    #: inherits a departed colleague's views did not share them, and the audit
    #: trail should not say they did.
    shared_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("view_id", "user_id", name="uq_saved_view_share"),
        Index("ix_saved_view_shares_recipient", "org_id", "user_id"),
    )


class SavedViewRecipientPref(Base, IdMixin, TenantMixin, TimestampMixin):
    """What a RECIPIENT thinks about a view somebody else owns.

    Exists because two people hold different opinions about one row. The
    owner's `saved_views.is_default` is the owner's; a recipient making the
    same view their default must not change what the owner sees, so it needs a
    row of its own.

    `is_hidden` is the recipient's half of unsharing: "stop showing me this"
    without having to ask the owner to revoke it.
    """

    __tablename__ = "saved_view_recipient_prefs"

    view_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("saved_views.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    is_hidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )

    __table_args__ = (
        UniqueConstraint("view_id", "user_id", name="uq_saved_view_pref"),
        Index("ix_svrp_user", "org_id", "user_id"),
    )
