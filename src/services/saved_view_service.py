"""SavedViewService — a user's named list views (self-scoped, tenant-scoped).

A saved view is OWNED by one user and, since 2026-11-18, shareable. The write
side is unchanged and stays owner-only: every mutation goes through `_get_mine`,
which pins `user_id`, so "somebody else's view" is not a permission question
that could be got wrong later — the row is simply not in the result set. What
sharing adds is a READ path (`list_visible`, `_get_visible`) and the recipient's
own state (their default, hiding), which lives in its own table because the
owner's `is_default` is the owner's opinion.

A shared view carries FILTERS, NOT ROWS: the recipient's list still runs under
their own scope, so sharing cannot widen anyone's access. There is no role gate for the same reason `BookmarkService` has none — these
are your own shortcuts, and a rep needs them as much as an exec does. Tenant
scope via `org_id` is still enforced on every statement, and every statement also
pins `user_id == self.actor.user_id`, so "another user's view" is not a permission
question that could be got wrong later: the row is simply not in the result set.

Modelled on `src/services/bookmark_service.py`, deliberately closely — the two
solve the same problem (per-user rows, idempotent on a natural key) and reading
alike is worth more than novelty.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select, update

from src.core.exceptions import NotFound, Validation
from src.models.saved_view import SAVED_VIEW_ENTITIES, SavedView
from src.services.base import TenantScopedService


class SavedViewService(TenantScopedService):
    def _entity(self, entity: str) -> str:
        e = (entity or "").strip().lower()
        if e not in SAVED_VIEW_ENTITIES:
            raise Validation(
                f"{entity!r} has no saved views.",
                details={"allowed": sorted(SAVED_VIEW_ENTITIES)},
            )
        return e

    async def list_mine(self, *, entity: str) -> list[SavedView]:
        """My views for one grid. Default first, then alphabetical.

        Default-first because that is the one the picker highlights and the one a
        user reaches for most; alphabetical after, because a list of saved views
        is browsed by name, not by when it happened to be created.
        """
        e = self._entity(entity)
        rows = (
            await self.session.execute(
                select(SavedView)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.user_id == self.actor.user_id)
                .where(SavedView.entity == e)
                .order_by(SavedView.is_default.desc(), SavedView.name.asc())
            )
        ).scalars().all()
        return list(rows)

    async def _get_mine(self, view_id: uuid.UUID) -> SavedView:
        """One of MY views, or 404. The user_id filter is what makes another
        user's id indistinguishable from a nonexistent one — no separate
        permission check to forget."""
        row = (
            await self.session.execute(
                select(SavedView)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.user_id == self.actor.user_id)
                .where(SavedView.id == view_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("Saved view not found.")
        return row

    async def save(
        self,
        *,
        entity: str,
        name: str,
        payload: dict[str, Any],
        is_default: bool = False,
    ) -> SavedView:
        """Create, or overwrite the view of the same name — one call for both.

        Idempotent on (user, entity, name), which is what makes "Save" and "Save
        as" the same request: saving over a name the user already used is what
        they meant, and refusing it would force a delete-then-create dance that
        loses the default flag halfway through.
        """
        e = self._entity(entity)
        clean = (name or "").strip()
        if not clean:
            raise Validation("Give the view a name.")

        existing = (
            await self.session.execute(
                select(SavedView)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.user_id == self.actor.user_id)
                .where(SavedView.entity == e)
                .where(SavedView.name == clean)
            )
        ).scalar_one_or_none()

        if existing is not None:
            existing.payload = payload
            row = existing
            await self.session.flush()
        else:
            # CHECK-THEN-INSERT IS A RACE, and this endpoint loses it in
            # practice: the save dialog fires on Enter, which auto-repeats, so
            # three POSTs arrived 32ms apart on 2026-11-18. All three found no
            # row, all three inserted, and the unique index turned the losers
            # into a 500 - on an operation whose whole contract is "saving over
            # a name you already used is what you meant".
            #
            # The insert runs in a SAVEPOINT so a violation rolls back only
            # this statement and not the caller's transaction, then the row the
            # winner created is re-read and updated. The outcome is the same as
            # if the requests had arrived in sequence, which is what idempotent
            # has to mean under concurrency rather than only in the happy path.
            from sqlalchemy.exc import IntegrityError

            row = SavedView(
                org_id=self.org_id,
                user_id=self.actor.user_id,
                entity=e,
                name=clean,
                payload=payload,
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(row)
                    await self.session.flush()
            except IntegrityError:
                won = (
                    await self.session.execute(
                        select(SavedView)
                        .where(SavedView.org_id == self.org_id)
                        .where(SavedView.user_id == self.actor.user_id)
                        .where(SavedView.entity == e)
                        .where(SavedView.name == clean)
                    )
                ).scalar_one_or_none()
                if won is None:
                    # Not the collision we expected - do not swallow it.
                    raise
                won.payload = payload
                row = won
                await self.session.flush()

        if is_default:
            await self.set_default(row.id)
        return row

    async def update(
        self,
        view_id: uuid.UUID,
        *,
        name: str | None = None,
        payload: dict[str, Any] | None = None,
        is_default: bool | None = None,
    ) -> SavedView:
        """Partial update — rename, re-save, and set/clear default share one path."""
        row = await self._get_mine(view_id)

        if name is not None:
            clean = name.strip()
            if not clean:
                raise Validation("Give the view a name.")
            if clean != row.name:
                clash = (
                    await self.session.execute(
                        select(SavedView.id)
                        .where(SavedView.org_id == self.org_id)
                        .where(SavedView.user_id == self.actor.user_id)
                        .where(SavedView.entity == row.entity)
                        .where(SavedView.name == clean)
                    )
                ).scalar_one_or_none()
                if clash is not None:
                    # Named, not a bare 409: the user needs to know which name.
                    raise Validation(f"You already have a view called {clean!r}.")
            row.name = clean

        if payload is not None:
            row.payload = payload

        await self.session.flush()

        if is_default is True:
            await self.set_default(row.id)
        elif is_default is False and row.is_default:
            row.is_default = False
            await self.session.flush()
        return row

    async def set_default(self, view_id: uuid.UUID) -> SavedView:
        """Make one view the default for its grid, clearing any previous one.

        "At most one default per (user, entity)" is enforced HERE, in the write
        path, rather than by a partial unique index — because "no default at all"
        is equally valid, and a `UNIQUE WHERE is_default` index says that far less
        clearly to the next reader than this does. Both statements run in the
        caller's transaction, so there is no window in which a user has two.
        """
        row = await self._get_mine(view_id)
        await self.session.execute(
            update(SavedView)
            .where(SavedView.org_id == self.org_id)
            .where(SavedView.user_id == self.actor.user_id)
            .where(SavedView.entity == row.entity)
            .where(SavedView.id != row.id)
            .where(SavedView.is_default.is_(True))
            .values(is_default=False)
        )
        row.is_default = True
        await self.session.flush()
        return row

    async def delete(self, view_id: uuid.UUID) -> int:
        """Delete one of my views. Idempotent — returns rows removed (0 or 1).

        A hard delete, and this is the one place in the product where that is
        right: a saved view holds no history, nothing references it, and nothing
        downstream can be orphaned by its removal (rule 13 protects BUSINESS
        records, which this is not). Soft-deleting a personal shortcut would
        leave a row the user believes is gone.
        """
        result = await self.session.execute(
            delete(SavedView)
            .where(SavedView.org_id == self.org_id)
            .where(SavedView.user_id == self.actor.user_id)
            .where(SavedView.id == view_id)
        )
        return result.rowcount or 0

    # ─── Sharing (2026-11-18) ───────────────────────────────────────────────
    #
    # A shared view carries FILTERS, NOT ROWS. Everything below decides who can
    # SEE a saved filter set; it never touches what the resulting list returns,
    # which stays under the reader's own org / region / restricted-partner
    # scope and their personal `data_scope`. Sharing therefore cannot widen
    # anybody's access, and `test_saved_view_sharing_live.py` asserts that
    # rather than leaving it as a claim in a comment.
    #
    # The write side stays narrow on purpose: `_get_mine` already pins
    # `user_id`, so rename / re-save / set-default / delete are owner-only by
    # construction. The risk this work introduces is on the READ side — a
    # recipient must not reach a mutation through a view they can now see.

    #: An external, account-scoped actor does not publish to the org and is not
    #: offered as a share target. The same carve-out import makes, for the same
    #: reason: `restricted_partner` works inside an allow-list of accounts, and
    #: the org's internal saved views are not part of that.
    _EXTERNAL_ROLES = frozenset({"restricted_partner"})

    def _may_publish_org_wide(self) -> bool:
        return self.actor.role not in self._EXTERNAL_ROLES

    async def _visible_ids(self, entity: str) -> set[uuid.UUID]:
        """View ids shared with me — named shares plus org-published.

        Hidden ones are removed here rather than at render time so every
        caller agrees about what "my list" means.
        """
        from src.models.saved_view import SavedViewRecipientPref, SavedViewShare

        named = (
            await self.session.execute(
                select(SavedViewShare.view_id)
                .where(SavedViewShare.org_id == self.org_id)
                .where(SavedViewShare.user_id == self.actor.user_id)
            )
        ).scalars().all()

        published = (
            await self.session.execute(
                select(SavedView.id)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.entity == entity)
                .where(SavedView.visibility == "org")
                .where(SavedView.user_id != self.actor.user_id)
            )
        ).scalars().all()

        hidden = (
            await self.session.execute(
                select(SavedViewRecipientPref.view_id)
                .where(SavedViewRecipientPref.org_id == self.org_id)
                .where(SavedViewRecipientPref.user_id == self.actor.user_id)
                .where(SavedViewRecipientPref.is_hidden.is_(True))
            )
        ).scalars().all()

        return (set(named) | set(published)) - set(hidden)

    async def list_visible(self, *, entity: str) -> list[dict[str, Any]]:
        """My views, plus everything shared with me, as rows the picker reads.

        Replaces `list_mine` at the router. Returns dicts rather than models
        because three facts the picker needs are not columns on `SavedView`:
        whether the row is mine, who owns it if not, and my EFFECTIVE default —
        which for a shared view lives in `saved_view_recipient_prefs`, since
        `saved_views.is_default` belongs to the owner.

        Order: mine first (default first, then alphabetical, exactly as
        before), then shared, alphabetically. The picker groups on `is_mine`.
        """
        from src.models.saved_view import SavedViewRecipientPref
        from src.models.user import User

        e = self._entity(entity)
        shared_ids = await self._visible_ids(e)

        rows = (
            await self.session.execute(
                select(SavedView, User.first_name, User.last_name)
                .join(User, User.id == SavedView.user_id, isouter=True)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.entity == e)
                .where(
                    (SavedView.user_id == self.actor.user_id)
                    | (SavedView.id.in_(shared_ids) if shared_ids else False)
                )
            )
        ).all()

        prefs = {
            p.view_id: p
            for p in (
                await self.session.execute(
                    select(SavedViewRecipientPref)
                    .where(SavedViewRecipientPref.org_id == self.org_id)
                    .where(SavedViewRecipientPref.user_id == self.actor.user_id)
                )
            ).scalars().all()
        }

        out: list[dict[str, Any]] = []
        for view, first, last in rows:
            mine = view.user_id == self.actor.user_id
            # THE effective default. An owner's flag is on the row; a
            # recipient's is in their own prefs. Resolving it here means the
            # picker never has to know there are two places.
            is_default = (
                view.is_default if mine
                else bool(prefs.get(view.id) and prefs[view.id].is_default)
            )
            out.append({
                "id": view.id,
                "entity": view.entity,
                "name": view.name,
                "payload": view.payload,
                "is_default": is_default,
                "visibility": view.visibility,
                "is_mine": mine,
                "owner_name": None if mine else (f"{first or ''} {last or ''}".strip() or None),
            })

        out.sort(key=lambda r: (not r["is_mine"], not r["is_default"], r["name"].lower()))
        return out

    async def set_shares(
        self, view_id: uuid.UUID, *, visibility: str, user_ids: list[uuid.UUID],
    ) -> SavedView:
        """Replace a view's sharing in one call. OWNER ONLY (`_get_mine`).

        Idempotent by design: the dialog sends the state it wants rather than a
        diff, so re-opening it and pressing Share again is a no-op instead of
        stacking duplicate rows.
        """
        from src.models.audit_log import AuditLog
        from src.models.saved_view import (
            SAVED_VIEW_VISIBILITIES,
            SavedViewShare,
        )
        from src.models.user import User

        view = await self._get_mine(view_id)
        vis = (visibility or "private").strip().lower()
        if vis not in SAVED_VIEW_VISIBILITIES:
            raise Validation(
                f"{visibility!r} is not a visibility.",
                details={"allowed": sorted(SAVED_VIEW_VISIBILITIES)},
            )
        if vis == "org" and not self._may_publish_org_wide():
            raise Validation(
                "An external partner account cannot publish a view to the "
                "whole organization. Share it with named people instead.",
            )

        wanted: set[uuid.UUID] = set()
        if vis == "users":
            if not user_ids:
                raise Validation(
                    "Choose at least one person, or share with the whole "
                    "organization instead.",
                )
            # Targets must be real members of THIS org — the id came from a
            # client, and an org_id predicate is what stops a view being
            # shared across the tenant boundary by a crafted request.
            wanted = set(
                (
                    await self.session.execute(
                        select(User.id)
                        .where(User.org_id == self.org_id)
                        .where(User.id.in_(user_ids))
                        .where(User.is_deleted.is_(False))
                    )
                ).scalars().all()
            )
            if not wanted:
                raise NotFound("None of those people are in this organization.")

        existing = {
            r.user_id: r
            for r in (
                await self.session.execute(
                    select(SavedViewShare)
                    .where(SavedViewShare.org_id == self.org_id)
                    .where(SavedViewShare.view_id == view.id)
                )
            ).scalars().all()
        }

        for uid in wanted - set(existing):
            self.session.add(SavedViewShare(
                org_id=self.org_id, view_id=view.id, user_id=uid,
                shared_by_user_id=self.actor.user_id,
            ))
        revoked = set(existing) - wanted
        if revoked:
            await self.session.execute(
                delete(SavedViewShare)
                .where(SavedViewShare.org_id == self.org_id)
                .where(SavedViewShare.view_id == view.id)
                .where(SavedViewShare.user_id.in_(revoked))
            )

        view.visibility = vis

        # Tell the people who just got it. ONLY the newly granted set:
        # `set_shares` is idempotent, so re-opening the dialog and pressing
        # Share again must not re-notify everyone who already had it.
        #
        # NOT on an org-wide publish — that would be a notification per
        # employee for something nobody asked for, which is how a bell becomes
        # noise people stop reading. The view appears under "Shared with me"
        # either way.
        #
        # NOT on revoke either. "Something was taken away" is a worse message
        # than the view quietly no longer being in the list, and the audit row
        # above is what answers "where did it go?" if anybody asks.
        newly_granted = wanted - set(existing)
        if newly_granted:
            from src.models.agent_decision import NotificationChannel
            from src.services.notification_service import NotificationService

            notifier = NotificationService(self.session, self.actor)
            who = await self._actor_display_name()
            grid = view.entity.replace("_", " ")
            for uid in sorted(newly_granted):
                if uid == self.actor.user_id:
                    continue  # sharing with yourself is a no-op, not a message
                await notifier.enqueue(
                    recipient_user_id=uid,
                    channel=NotificationChannel.IN_APP,
                    title=f"{who} shared a {grid} view with you",
                    body=(
                        f"“{view.name}” is now in your saved views on "
                        f"the {grid} list. It filters what you see - the records "
                        f"themselves are still only the ones you have access to."
                    ),
                    # PREFIXED so the bell can route to the GRID. The view id
                    # alone has no page of its own, and a notification that
                    # lands nowhere useful is the dead click the router's own
                    # docstring exists to prevent.
                    linked_entity_type=f"saved_views:{view.entity}",
                    linked_entity_id=view.id,
                )

        # Rule 8. Sharing changes who can see a thing, so it leaves a trail —
        # including the revocations, which are the half somebody will later ask
        # about ("why did this disappear from my list?").
        self.session.add(AuditLog(
            org_id=self.org_id,
            user_id=self.actor.user_id,
            action="saved_view.shared",
            entity_type="saved_views",
            entity_id=view.id,
            context={
                "name": view.name,
                "grid": view.entity,
                "visibility": vis,
                "granted": [str(u) for u in sorted(wanted - set(existing))],
                "revoked": [str(u) for u in sorted(revoked)],
            },
        ))
        await self.session.flush()
        return view

    async def _actor_display_name(self) -> str:
        """Who the notification should say shared it. Falls back to a neutral
        phrase rather than a blank or a UUID."""
        from src.models.user import User

        row = (
            await self.session.execute(
                select(User.first_name, User.last_name)
                .where(User.org_id == self.org_id)
                .where(User.id == self.actor.user_id)
            )
        ).first()
        if not row:
            return "A colleague"
        return f"{row[0] or ''} {row[1] or ''}".strip() or "A colleague"

    async def list_shares(self, view_id: uuid.UUID) -> list[dict[str, Any]]:
        """Who this view is shared with. OWNER ONLY — the recipient list is the
        owner's business, not a fact every reader of a shared view may have."""
        from src.models.saved_view import SavedViewShare
        from src.models.user import User

        view = await self._get_mine(view_id)
        rows = (
            await self.session.execute(
                select(SavedViewShare.user_id, User.first_name, User.last_name)
                .join(User, User.id == SavedViewShare.user_id)
                .where(SavedViewShare.org_id == self.org_id)
                .where(SavedViewShare.view_id == view.id)
            )
        ).all()
        return [
            {"user_id": uid, "name": f"{f or ''} {l or ''}".strip() or "—"}
            for uid, f, l in rows
        ]

    async def _get_visible(self, view_id: uuid.UUID) -> SavedView:
        """A view I may READ — mine, or one shared with me. Never a door to a
        mutation: every write path keeps using `_get_mine`."""
        row = (
            await self.session.execute(
                select(SavedView)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.id == view_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("Saved view not found.")
        if row.user_id == self.actor.user_id:
            return row
        if row.id not in await self._visible_ids(row.entity):
            raise NotFound("Saved view not found.")
        return row

    async def _my_pref(self, view: SavedView):
        from src.models.saved_view import SavedViewRecipientPref

        pref = (
            await self.session.execute(
                select(SavedViewRecipientPref)
                .where(SavedViewRecipientPref.org_id == self.org_id)
                .where(SavedViewRecipientPref.view_id == view.id)
                .where(SavedViewRecipientPref.user_id == self.actor.user_id)
            )
        ).scalar_one_or_none()
        if pref is None:
            pref = SavedViewRecipientPref(
                org_id=self.org_id, view_id=view.id,
                user_id=self.actor.user_id,
            )
            self.session.add(pref)
        return pref

    async def set_my_default(self, view_id: uuid.UUID, *, on: bool) -> None:
        """Make a view MY default, including one somebody else owns.

        Writes to my own prefs row, never the owner's `is_default` — otherwise
        choosing a colleague's view as my default would change what THEY see
        when they open the grid.

        At most one default per grid, like the owner-side rule: clearing the
        others here keeps "the picker auto-applies one view" true whichever
        table that view's default lives in.
        """
        from src.models.saved_view import SavedViewRecipientPref

        view = await self._get_visible(view_id)
        if view.user_id == self.actor.user_id:
            await self.set_default(view_id)
            return

        # Clear my other defaults on this grid — both halves, because they can
        # live in either place.
        await self.session.execute(
            update(SavedView)
            .where(SavedView.org_id == self.org_id)
            .where(SavedView.user_id == self.actor.user_id)
            .where(SavedView.entity == view.entity)
            .values(is_default=False)
        )
        mine_on_grid = (
            await self.session.execute(
                select(SavedView.id)
                .where(SavedView.org_id == self.org_id)
                .where(SavedView.entity == view.entity)
            )
        ).scalars().all()
        await self.session.execute(
            update(SavedViewRecipientPref)
            .where(SavedViewRecipientPref.org_id == self.org_id)
            .where(SavedViewRecipientPref.user_id == self.actor.user_id)
            .where(SavedViewRecipientPref.view_id.in_(mine_on_grid))
            .values(is_default=False)
        )

        pref = await self._my_pref(view)
        pref.is_default = bool(on)
        await self.session.flush()

    async def hide(self, view_id: uuid.UUID, *, hidden: bool = True) -> None:
        """Remove a shared view from MY list without asking the owner to
        revoke it. Refuses on my own view — that is what delete is for, and
        hiding your own work would be a way to lose it silently."""
        view = await self._get_visible(view_id)
        if view.user_id == self.actor.user_id:
            raise Validation(
                "This view is yours — delete it rather than hiding it.",
            )
        pref = await self._my_pref(view)
        pref.is_hidden = bool(hidden)
        await self.session.flush()

    async def duplicate(self, view_id: uuid.UUID) -> SavedView:
        """Copy a view I can see into one I own.

        The name is suffixed on collision rather than 409'd: the natural key is
        (org, user, entity, name), and a recipient duplicating "Q3 Commit" when
        they already have one of their own would otherwise be refused for a
        clash with a row they cannot see the other side of.
        """
        source = await self._get_visible(view_id)
        base = f"{source.name} (copy)"[:120]
        taken = set(
            (
                await self.session.execute(
                    select(SavedView.name)
                    .where(SavedView.org_id == self.org_id)
                    .where(SavedView.user_id == self.actor.user_id)
                    .where(SavedView.entity == source.entity)
                )
            ).scalars().all()
        )
        name = base
        n = 2
        while name in taken:
            suffix = f" ({n})"
            name = base[: 120 - len(suffix)] + suffix
            n += 1

        copy = SavedView(
            org_id=self.org_id, user_id=self.actor.user_id,
            entity=source.entity, name=name, payload=dict(source.payload),
            is_default=False, visibility="private",
        )
        self.session.add(copy)
        await self.session.flush()
        return copy

    async def shared_with_count(self, view_id: uuid.UUID) -> int:
        """How many people hold this view — so deleting it can SAY so.

        An owner deleting a view shared with four colleagues takes it out of
        four lists via ON DELETE CASCADE. That is the right behaviour and the
        wrong surprise.
        """
        from sqlalchemy import func

        from src.models.saved_view import SavedViewShare

        view = await self._get_mine(view_id)
        if view.visibility == "org":
            return -1  # "everyone" — the caller words it, this does not guess
        return (
            await self.session.execute(
                select(func.count())
                .select_from(SavedViewShare)
                .where(SavedViewShare.org_id == self.org_id)
                .where(SavedViewShare.view_id == view.id)
            )
        ).scalar_one()
