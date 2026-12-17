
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
        result = await self.session.execute(
            delete(SavedView)
            .where(SavedView.org_id == self.org_id)
            .where(SavedView.user_id == self.actor.user_id)
            .where(SavedView.id == view_id)
        )
        return result.rowcount or 0


    _EXTERNAL_ROLES = frozenset({"restricted_partner"})

    def _may_publish_org_wide(self) -> bool:
        return self.actor.role not in self._EXTERNAL_ROLES

    async def _visible_ids(self, entity: str) -> set[uuid.UUID]:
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

        newly_granted = wanted - set(existing)
        if newly_granted:
            from src.models.agent_decision import NotificationChannel
            from src.services.notification_service import NotificationService

            notifier = NotificationService(self.session, self.actor)
            who = await self._actor_display_name()
            grid = view.entity.replace("_", " ")
            for uid in sorted(newly_granted):
                if uid == self.actor.user_id:
                    continue
                await notifier.enqueue(
                    recipient_user_id=uid,
                    channel=NotificationChannel.IN_APP,
                    title=f"{who} shared a {grid} view with you",
                    body=(
                        f"“{view.name}” is now in your saved views on "
                        f"the {grid} list. It filters what you see - the records "
                        f"themselves are still only the ones you have access to."
                    ),
                    linked_entity_type=f"saved_views:{view.entity}",
                    linked_entity_id=view.id,
                )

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
        from src.models.saved_view import SavedViewRecipientPref

        view = await self._get_visible(view_id)
        if view.user_id == self.actor.user_id:
            await self.set_default(view_id)
            return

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
        view = await self._get_visible(view_id)
        if view.user_id == self.actor.user_id:
            raise Validation(
                "This view is yours — delete it rather than hiding it.",
            )
        pref = await self._my_pref(view)
        pref.is_hidden = bool(hidden)
        await self.session.flush()

    async def duplicate(self, view_id: uuid.UUID) -> SavedView:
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
        from sqlalchemy import func

        from src.models.saved_view import SavedViewShare

        view = await self._get_mine(view_id)
        if view.visibility == "org":
            return -1
        return (
            await self.session.execute(
                select(func.count())
                .select_from(SavedViewShare)
                .where(SavedViewShare.org_id == self.org_id)
                .where(SavedViewShare.view_id == view.id)
            )
        ).scalar_one()
