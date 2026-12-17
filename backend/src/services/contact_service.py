
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from src.core.exceptions import NotFound, Validation
from src.models.account import Account
from src.models.activity_transcript import (
    ActionItem,
    ActionItemStatus,
    Activity,
    ActivityType,
)
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.lead_status_display import LeadStatusDisplay
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.models.user import User
from src.services import contact_relationship_rules as rules
from src.services.base import CONTACT_WRITE_ROLES, DELETE_ROLES, TenantScopedService
from src.services.name_search import person_name_predicate

_NOT_SET: Any = object()


def _as_list(v):
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


class ContactService(TenantScopedService):

    _SORT_COLUMNS: ClassVar[dict[str, Any]] = {
        "name": Contact.last_name,
        "created": Contact.created_at,
        "email": Contact.email,
        "title": Contact.title,
    }
    _SORT_JOINS: ClassVar[tuple[str, ...]] = ("account",)

    async def list(
        self,
        *,
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        q: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        date_from: str | None = None,
        date_to: str | None = None,
        name_contains: str | None = None,
        email_contains: str | None = None,
        account_contains: str | None = None,
        is_hiring_manager: bool | None = None,
        contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        last_activity_subq = (
            select(func.max(Activity.occurred_at))
            .where(Activity.contact_id == Contact.id)
            .where(Activity.org_id == self.org_id)
            .correlate(Contact)
            .scalar_subquery()
        )
        latest_lead_status_subq = (
            select(Lead.status)
            .where(Lead.primary_contact_id == Contact.id)
            .where(Lead.org_id == self.org_id)
            .where(Lead.is_deleted.is_(False))
            .order_by(Lead.created_at.desc())
            .limit(1)
            .correlate(Contact)
            .scalar_subquery()
        )

        acct = aliased(Account)
        owner = aliased(User)
        rgn = aliased(Region)

        stmt = (
            select(
                Contact,
                acct.name.label("account_name"),
                rgn.name.label("region_name"),
                owner.first_name.label("owner_first_name"),
                owner.last_name.label("owner_last_name"),
                last_activity_subq.label("last_activity_at"),
                latest_lead_status_subq.label("latest_lead_status"),
            )
            .outerjoin(acct, acct.id == Contact.account_id)
            .outerjoin(rgn, rgn.id == acct.region_id)
            .outerjoin(owner, owner.id == Contact.owner_user_id)
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
        if self.is_region_scoped:
            stmt = stmt.where(self.region_predicate(acct.region_id))
        stmt = await self.apply_restricted_partner_scope(stmt, Contact.account_id)
        stmt = self.apply_ownership_scope(stmt, Contact.owner_user_id)
        if account_id is not None:
            stmt = stmt.where(Contact.account_id.in_(_as_list(account_id)))
        if owner_user_id is not None:
            stmt = stmt.where(Contact.owner_user_id.in_(_as_list(owner_user_id)))

        conds = []
        if is_hiring_manager is not None:
            conds.append(Contact.is_hiring_manager.is_(bool(is_hiring_manager)))
        if q and q.strip():
            like = f"%{q.strip()}%"
            name_cond = person_name_predicate(
                Contact.first_name, Contact.last_name, q
            )
            conds.append(
                name_cond | Contact.email.ilike(like) | Contact.title.ilike(like)
            )
        if name_contains and name_contains.strip():
            conds.append(
                person_name_predicate(
                    Contact.first_name, Contact.last_name, name_contains
                )
            )
        if email_contains and email_contains.strip():
            conds.append(Contact.email.ilike(f"%{email_contains.strip()}%"))
        if contact_id is not None:
            conds.append(Contact.id.in_(_as_list(contact_id)))
        if region_id is not None:
            from src.models.account import Account as _AcctRgn

            conds.append(
                select(_AcctRgn.id)
                .where(_AcctRgn.id == Contact.account_id)
                .where(_AcctRgn.region_id.in_(_as_list(region_id)))
                .exists()
            )
        if account_contains and account_contains.strip():
            from src.models.account import Account as _AcctCol

            conds.append(
                select(_AcctCol.id)
                .where(_AcctCol.id == Contact.account_id)
                .where(_AcctCol.name.ilike(f"%{account_contains.strip()}%"))
                .exists()
            )
        from src.services.timezone import parse_utc_bound
        _from = parse_utc_bound(date_from, end_of_day=False)
        _to = parse_utc_bound(date_to, end_of_day=True)
        if _from is not None:
            conds.append(Contact.created_at >= _from)
        if _to is not None:
            conds.append(Contact.created_at <= _to)
        for c in conds:
            stmt = stmt.where(c)

        _sort_map = self._SORT_COLUMNS
        key = (sort or "").strip().lower()
        sort_col = acct.name if key == "account" else _sort_map.get(key, Contact.created_at)
        asc = str(order).lower() == "asc"
        sort_col = sort_col.asc() if asc else sort_col.desc()
        if key == "name":
            tiebreak = Contact.first_name.asc() if asc else Contact.first_name.desc()
            stmt = stmt.order_by(sort_col, tiebreak, Contact.id)
        else:
            stmt = stmt.order_by(sort_col, Contact.id)
        stmt = stmt.limit(limit).offset(offset)

        rows = (await self.session.execute(stmt)).all()

        status_codes: set[str] = set()
        for r in rows:
            sv = r.latest_lead_status
            if sv is not None:
                code = sv.value if hasattr(sv, "value") else str(sv)
                status_codes.add(code)
        status_labels: dict[str, str] = {}
        if status_codes:
            label_stmt = (
                select(LeadStatusDisplay.code, LeadStatusDisplay.label)
                .where(LeadStatusDisplay.org_id == self.org_id)
                .where(LeadStatusDisplay.code.in_(status_codes))
            )
            status_labels = {
                code: label
                for code, label in (await self.session.execute(label_stmt)).all()
            }

        from src.models.opportunity import Opportunity

        page_acct_ids = {r[0].account_id for r in rows if r[0].account_id}
        deal_tallies: dict[uuid.UUID, dict[str, int]] = {}
        if page_acct_ids:
            tally_rows = (
                await self.session.execute(
                    select(
                        Opportunity.account_id,
                        Opportunity.close_outcome,
                        func.count(Opportunity.id),
                    )
                    .where(Opportunity.account_id.in_(page_acct_ids))
                    .where(Opportunity.is_deleted.is_(False))
                    .group_by(Opportunity.account_id, Opportunity.close_outcome)
                )
            ).all()
            for acct_id_, outcome, n in tally_rows:
                t = deal_tallies.setdefault(
                    acct_id_, {"open": 0, "won": 0, "lost": 0}
                )
                key = (
                    outcome.value if hasattr(outcome, "value") else str(outcome)
                ) if outcome is not None else "open"
                t[key if key in t else "open"] = int(n)

        items: list[dict[str, Any]] = []
        for r in rows:
            c: Contact = r[0]
            owner_name: str | None = None
            if r.owner_first_name:
                owner_name = f"{r.owner_first_name} {r.owner_last_name}".strip()
            status_code: str | None = None
            if r.latest_lead_status is not None:
                status_code = (
                    r.latest_lead_status.value
                    if hasattr(r.latest_lead_status, "value")
                    else str(r.latest_lead_status)
                )
            items.append({
                "id": c.id,
                "account_id": c.account_id,
                "first_name": c.first_name,
                "last_name": c.last_name,
                "email": c.email,
                "phone": c.phone,
                "title": c.title,
                "linkedin_url": c.linkedin_url,
                "is_primary": c.is_primary,
                "is_decision_maker": c.is_decision_maker,
                "is_influencer": c.is_influencer,
                "created_at": c.created_at,
                "owner_user_id": c.owner_user_id,
                "owner_name": owner_name,
                "account_name": r.account_name,
                "region_name": r.region_name,
                "account_open_opps": deal_tallies.get(c.account_id, {}).get("open", 0),
                "account_won_opps": deal_tallies.get(c.account_id, {}).get("won", 0),
                "account_lost_opps": deal_tallies.get(c.account_id, {}).get("lost", 0),
                "last_activity_at": r.last_activity_at,
                "latest_lead_status": status_code,
                "latest_lead_status_label": status_labels.get(status_code) if status_code else None,
                "lifecycle_stage":     c.lifecycle_stage,
                "lead_status":         c.lead_status,
                "preferred_channel":   c.preferred_channel,
                "last_interaction_at": c.last_interaction_at,
                "notes": c.notes,
                "is_hiring_manager": c.is_hiring_manager,
                "contact_department": c.contact_department,
                "reports_to": c.reports_to,
                "team_size": c.team_size,
                "hires_for": c.hires_for,
                "contact_source": c.contact_source,
                "location": c.location,
                "next_follow_up_on": c.next_follow_up_on,
                "next_follow_up_note": c.next_follow_up_note,
            })

        cnt = (
            select(func.count(Contact.id))
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
        if self.is_region_scoped:
            acct2 = aliased(Account)
            cnt = cnt.outerjoin(acct2, acct2.id == Contact.account_id).where(
                self.region_predicate(acct2.region_id)
            )
        cnt = await self.apply_restricted_partner_scope(cnt, Contact.account_id)
        cnt = self.apply_ownership_scope(cnt, Contact.owner_user_id)
        if account_id is not None:
            cnt = cnt.where(Contact.account_id.in_(_as_list(account_id)))
        if owner_user_id is not None:
            cnt = cnt.where(Contact.owner_user_id.in_(_as_list(owner_user_id)))
        for c in conds:
            cnt = cnt.where(c)
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return items, total

    async def create(
        self,
        *,
        account_id: uuid.UUID | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        title: str | None = None,
        linkedin_url: str | None = None,
        is_primary: bool = False,
        is_decision_maker: bool = False,
        is_influencer: bool = False,
        owner_user_id: uuid.UUID | None = None,
        lifecycle_stage: str | None = None,
        lead_status: str | None = None,
        preferred_channel: str | None = None,
        last_interaction_at: datetime | None = None,
        notes: str | None = None,
        is_hiring_manager: bool = False,
        contact_department: str | None = None,
        reports_to: str | None = None,
        team_size: str | None = None,
        hires_for: str | None = None,
        contact_source: str | None = None,
        location: str | None = None,
        next_follow_up_on: Any = None,
        next_follow_up_note: str | None = None,
    ) -> Contact:
        self.require_role(*CONTACT_WRITE_ROLES)
        first_name = (first_name or "").strip() or None
        last_name = (last_name or "").strip() or None
        if not (first_name or last_name or (email or "").strip()):
            raise Validation(
                "A contact needs a first name, a last name or an email "
                "address — a record with none of the three cannot be "
                "identified by anyone.",
            )
        if account_id is not None:
            await self.assert_account_visible(account_id)
        if owner_user_id is not None and owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")
            await self.assert_assignable_owner(owner_user_id)
        resolved_owner = owner_user_id if owner_user_id is not None else self.actor.user_id
        contact = Contact(
            org_id=self.org_id,
            account_id=account_id,
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone,
            title=title,
            linkedin_url=linkedin_url,
            is_primary=is_primary,
            is_decision_maker=is_decision_maker,
            is_influencer=is_influencer,
            owner_user_id=resolved_owner,
            lifecycle_stage=lifecycle_stage,
            lead_status=lead_status,
            preferred_channel=preferred_channel,
            last_interaction_at=last_interaction_at,
            notes=notes,
            is_hiring_manager=is_hiring_manager,
            contact_department=(contact_department or "").strip() or None,
            reports_to=(reports_to or "").strip() or None,
            team_size=(team_size or "").strip() or None,
            hires_for=(hires_for or "").strip() or None,
            contact_source=(contact_source or "").strip() or None,
            location=(location or "").strip() or None,
            next_follow_up_on=next_follow_up_on,
            next_follow_up_note=(next_follow_up_note or "").strip() or None,
        )
        self.session.add(contact)
        await self.session.flush()
        await self.write_audit(
            action="contact.created",
            entity_type="contacts",
            entity_id=contact.id,
            context={
                "email": email,
                "account_id": str(account_id) if account_id else None,
            },
        )
        return contact

    async def update(
        self,
        contact_id: uuid.UUID,
        *,
        account_id: Any = _NOT_SET,
        first_name: Any = _NOT_SET,
        last_name: Any = _NOT_SET,
        email: Any = _NOT_SET,
        phone: Any = _NOT_SET,
        title: Any = _NOT_SET,
        linkedin_url: Any = _NOT_SET,
        is_primary: Any = _NOT_SET,
        is_decision_maker: Any = _NOT_SET,
        is_influencer: Any = _NOT_SET,
        owner_user_id: Any = _NOT_SET,
        lifecycle_stage: Any = _NOT_SET,
        lead_status: Any = _NOT_SET,
        preferred_channel: Any = _NOT_SET,
        last_interaction_at: Any = _NOT_SET,
        notes: Any = _NOT_SET,
        is_hiring_manager: Any = _NOT_SET,
        contact_department: Any = _NOT_SET,
        reports_to: Any = _NOT_SET,
        team_size: Any = _NOT_SET,
        hires_for: Any = _NOT_SET,
        contact_source: Any = _NOT_SET,
        location: Any = _NOT_SET,
        next_follow_up_on: Any = _NOT_SET,
        next_follow_up_note: Any = _NOT_SET,
    ) -> Contact:
        contact = await self.get(contact_id)

        self.require_role(*CONTACT_WRITE_ROLES)

        if owner_user_id is not _NOT_SET and owner_user_id != contact.owner_user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")

        from src.core.division import STAFFING, STAFFING_ROLES

        shared_staffing = self.division == STAFFING and self.actor.role in STAFFING_ROLES
        if contact.owner_user_id != self.actor.user_id and not shared_staffing:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")

        prior: dict[str, Any] = {}
        if account_id is not _NOT_SET and account_id != contact.account_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")
            if account_id is not None:
                await self.assert_account_visible(account_id)
            prior["account_id"] = (
                str(contact.account_id) if contact.account_id else None
            )
            contact.account_id = account_id

        if first_name is not _NOT_SET and first_name != contact.first_name:
            prior["first_name"] = contact.first_name
            contact.first_name = first_name
        if last_name is not _NOT_SET and last_name != contact.last_name:
            prior["last_name"] = contact.last_name
            contact.last_name = last_name
        if email is not _NOT_SET and email != contact.email:
            prior["email"] = contact.email
            contact.email = email
        if phone is not _NOT_SET and phone != contact.phone:
            prior["phone"] = contact.phone
            contact.phone = phone
        if title is not _NOT_SET and title != contact.title:
            prior["title"] = contact.title
            contact.title = title
        if linkedin_url is not _NOT_SET and linkedin_url != contact.linkedin_url:
            prior["linkedin_url"] = contact.linkedin_url
            contact.linkedin_url = linkedin_url
        if is_primary is not _NOT_SET and is_primary != contact.is_primary:
            prior["is_primary"] = contact.is_primary
            contact.is_primary = is_primary
        if is_decision_maker is not _NOT_SET and is_decision_maker != contact.is_decision_maker:
            prior["is_decision_maker"] = contact.is_decision_maker
            contact.is_decision_maker = is_decision_maker
        if is_influencer is not _NOT_SET and is_influencer != contact.is_influencer:
            prior["is_influencer"] = contact.is_influencer
            contact.is_influencer = is_influencer
        if owner_user_id is not _NOT_SET and owner_user_id != contact.owner_user_id:
            if owner_user_id is not None:
                await self.assert_assignable_owner(owner_user_id)
            prior["owner_user_id"] = (
                str(contact.owner_user_id) if contact.owner_user_id else None
            )
            contact.owner_user_id = owner_user_id
        if lifecycle_stage is not _NOT_SET and lifecycle_stage != contact.lifecycle_stage:
            prior["lifecycle_stage"] = contact.lifecycle_stage
            contact.lifecycle_stage = lifecycle_stage
        if lead_status is not _NOT_SET and lead_status != contact.lead_status:
            prior["lead_status"] = contact.lead_status
            contact.lead_status = lead_status
        if preferred_channel is not _NOT_SET and preferred_channel != contact.preferred_channel:
            prior["preferred_channel"] = contact.preferred_channel
            contact.preferred_channel = preferred_channel
        if reports_to is not _NOT_SET:
            _v = (reports_to or "").strip() or None
            if _v != contact.reports_to:
                prior["reports_to"] = contact.reports_to
                contact.reports_to = _v
        if team_size is not _NOT_SET:
            _v = (team_size or "").strip() or None
            if _v != contact.team_size:
                prior["team_size"] = contact.team_size
                contact.team_size = _v
        if hires_for is not _NOT_SET:
            _v = (hires_for or "").strip() or None
            if _v != contact.hires_for:
                prior["hires_for"] = contact.hires_for
                contact.hires_for = _v
        if contact_source is not _NOT_SET:
            _v = (contact_source or "").strip() or None
            if _v != contact.contact_source:
                prior["contact_source"] = contact.contact_source
                contact.contact_source = _v
        if location is not _NOT_SET:
            _v = (location or "").strip() or None
            if _v != contact.location:
                prior["location"] = contact.location
                contact.location = _v
        if next_follow_up_on is not _NOT_SET and next_follow_up_on != contact.next_follow_up_on:
            prior["next_follow_up_on"] = str(contact.next_follow_up_on) if contact.next_follow_up_on else None
            contact.next_follow_up_on = next_follow_up_on
        if next_follow_up_note is not _NOT_SET:
            _v = (next_follow_up_note or "").strip() or None
            if _v != contact.next_follow_up_note:
                prior["next_follow_up_note"] = contact.next_follow_up_note
                contact.next_follow_up_note = _v
        if is_hiring_manager is not _NOT_SET and bool(is_hiring_manager) != contact.is_hiring_manager:
            prior["is_hiring_manager"] = contact.is_hiring_manager
            contact.is_hiring_manager = bool(is_hiring_manager)
        if contact_department is not _NOT_SET:
            dept = (contact_department or "").strip() or None
            if dept != contact.contact_department:
                prior["contact_department"] = contact.contact_department
                contact.contact_department = dept
        if notes is not _NOT_SET and notes != contact.notes:
            prior["notes"] = contact.notes
            contact.notes = notes
        if last_interaction_at is not _NOT_SET and last_interaction_at != contact.last_interaction_at:
            prior["last_interaction_at"] = (
                contact.last_interaction_at.isoformat()
                if contact.last_interaction_at else None
            )
            contact.last_interaction_at = last_interaction_at

        if prior:
            await self.write_audit(
                action="contact.updated",
                entity_type="contacts",
                entity_id=contact.id,
                context={
                    "prior": prior,
                    "changed": {k: self._audit_new(getattr(contact, k)) for k in prior},
                },
            )
        return contact

    @staticmethod
    def _audit_new(value: Any) -> Any:
        if isinstance(value, uuid.UUID):
            return str(value)
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return value

    async def bulk_assign_owner(
        self, assignments: list[tuple[uuid.UUID, uuid.UUID | None]]
    ) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
        self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")
        if not assignments:
            return []

        ids = [a[0] for a in assignments]
        target_by_id = {a[0]: a[1] for a in assignments}

        await self.assert_all_in_org(Contact, ids, label="contacts")

        contacts = await self._scoped_contacts(ids)

        prior: list[tuple[uuid.UUID, uuid.UUID | None]] = []
        distinct_targets = {
            t for _cid, t in assignments if t is not None
        }
        for target in distinct_targets:
            await self.assert_assignable_owner(target)
        for c in contacts:
            new_owner = target_by_id.get(c.id, _NOT_SET)
            if new_owner is _NOT_SET or new_owner == c.owner_user_id:
                continue
            prior.append((c.id, c.owner_user_id))
            old = c.owner_user_id
            c.owner_user_id = new_owner
            await self.write_audit(
                action="contact.owner_assigned",
                entity_type="contacts",
                entity_id=c.id,
                context={
                    "prior_owner_user_id": str(old) if old else None,
                    "new_owner_user_id": str(new_owner) if new_owner else None,
                },
            )
        return prior

    async def bulk_delete(self, contact_ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not contact_ids:
            return 0
        await self.assert_all_in_org(Contact, contact_ids, label="contacts")
        contacts = await self._scoped_contacts(contact_ids)
        now = datetime.now(UTC)
        n = 0
        for c in contacts:
            if c.is_deleted:
                continue
            c.is_deleted = True
            c.deleted_at = now
            c.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="contact.deleted",
                entity_type="contacts",
                entity_id=c.id,
                context={"by_role": self.actor.role},
            )
        return n

    async def bulk_restore(self, contact_ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not contact_ids:
            return 0
        await self.assert_all_in_org(Contact, contact_ids, label="contacts")
        contacts = await self._scoped_contacts(contact_ids, include_deleted=True)
        n = 0
        for c in contacts:
            if not c.is_deleted:
                continue
            c.is_deleted = False
            c.deleted_at = None
            c.deleted_by = None
            n += 1
            await self.write_audit(
                action="contact.restored",
                entity_type="contacts",
                entity_id=c.id,
                context={"by_role": self.actor.role},
            )
        return n

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Contact], int]:
        from sqlalchemy import func

        def scoped(stmt):
            stmt = stmt.where(Contact.org_id == self.org_id).where(
                Contact.is_deleted.is_(True)
            )
            if self.is_region_scoped:
                acct = aliased(Account)
                stmt = stmt.outerjoin(acct, acct.id == Contact.account_id).where(
                    self.region_predicate(acct.region_id)
                )
            return stmt

        items = await self.apply_restricted_partner_scope(
            scoped(select(Contact)), Contact.account_id
        )
        total_stmt = await self.apply_restricted_partner_scope(
            scoped(select(func.count(Contact.id))), Contact.account_id
        )
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Contact.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_contacts(
        self,
        contact_ids: list[uuid.UUID],
        *,
        include_deleted: bool = False,
    ) -> list[Contact]:
        stmt = (
            select(Contact)
            .where(Contact.org_id == self.org_id)
            .where(Contact.id.in_(contact_ids))
        )
        if not include_deleted:
            stmt = stmt.where(Contact.is_deleted.is_(False))
        if self.is_region_scoped:
            acct = aliased(Account)
            stmt = stmt.outerjoin(acct, acct.id == Contact.account_id).where(
                self.region_predicate(acct.region_id)
            )
        stmt = await self.apply_restricted_partner_scope(stmt, Contact.account_id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, contact_id: uuid.UUID) -> Contact:
        stmt = (
            select(Contact)
            .where(Contact.org_id == self.org_id)
            .where(Contact.id == contact_id)
            .where(Contact.is_deleted.is_(False))
        )
        if self.is_region_scoped:
            acct = aliased(Account)
            stmt = stmt.outerjoin(acct, acct.id == Contact.account_id).where(
                self.region_predicate(acct.region_id)
            )
        stmt = await self.apply_restricted_partner_scope(stmt, Contact.account_id)
        contact = (await self.session.execute(stmt)).scalar_one_or_none()
        if contact is None:
            raise NotFound("Contact not found.")
        return contact

    async def relationship_health(self, contact_id: uuid.UUID) -> dict[str, Any]:
        c = await self.get(contact_id)
        now = datetime.now(UTC)
        cadence_since = now - timedelta(days=rules.CADENCE_WINDOW_DAYS)
        depth_since = now - timedelta(days=rules.DEPTH_WINDOW_DAYS)

        recent = Activity.occurred_at >= cadence_since
        is_call = Activity.activity_type == ActivityType.CALL
        is_meeting = Activity.activity_type == ActivityType.MEETING

        agg = (
            await self.session.execute(
                select(
                    func.count(Activity.id),
                    func.max(Activity.occurred_at),
                    func.count(Activity.id).filter(recent),
                    func.count(Activity.id).filter(
                        Activity.occurred_at >= depth_since,
                        or_(is_call, is_meeting),
                    ),
                    func.count(Activity.id).filter(
                        Activity.occurred_at >= depth_since,
                        Activity.activity_type == ActivityType.EMAIL,
                    ),
                    func.count(Activity.id).filter(
                        recent,
                        or_(
                            and_(is_call, Activity.call_outcome == "connected"),
                            and_(is_meeting, or_(Activity.call_outcome.is_(None),
                                                 Activity.call_outcome != "no_show")),
                        ),
                    ),
                    func.count(Activity.id).filter(
                        recent,
                        Activity.call_outcome.in_(("voicemail", "left_message", "no_show")),
                    ),
                )
                .where(Activity.org_id == self.org_id)
                .where(Activity.contact_id == c.id)
            )
        ).one()
        (total, last_at, in_90d, conversations, emails,
         connected, unanswered) = agg

        overdue = (
            await self.session.execute(
                select(func.count(ActionItem.id))
                .join(Activity, Activity.id == ActionItem.source_activity_id)
                .where(ActionItem.org_id == self.org_id)
                .where(Activity.contact_id == c.id)
                .where(ActionItem.status == ActionItemStatus.OPEN)
                .where(ActionItem.due_date.is_not(None))
                .where(ActionItem.due_date < now.date())
            )
        ).scalar_one()

        open_opps = (
            await self.session.execute(
                select(func.count(Opportunity.id))
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.primary_contact_id == c.id)
                .where(Opportunity.close_outcome.is_(None))
                .where(Opportunity.is_deleted.is_(False))
            )
        ).scalar_one()

        days_since = (now - last_at).days if last_at is not None else None
        signals = {
            "days_since_last_interaction": days_since,
            "total_interactions": int(total or 0),
            "interactions_90d": int(in_90d or 0),
            "conversations_180d": int(conversations or 0),
            "emails_180d": int(emails or 0),
            "connected_touches_90d": int(connected or 0),
            "unanswered_attempts_90d": int(unanswered or 0),
            "overdue_commitments": int(overdue or 0),
            "open_opportunities": int(open_opps or 0),
        }
        return {
            "contact_id": c.id,
            "as_of": now,
            "last_interaction_at": last_at,
            "signals": signals,
            **rules.compute_relationship_health(signals),
        }

    async def get_detail(self, contact_id: uuid.UUID) -> dict[str, Any]:
        c = await self.get(contact_id)

        account_name: str | None = None
        region_name: str | None = None
        if c.account_id is not None:
            row = (
                await self.session.execute(
                    select(Account.name, Region.name)
                    .outerjoin(Region, Region.id == Account.region_id)
                    .where(Account.id == c.account_id)
                    .where(Account.org_id == self.org_id)
                )
            ).first()
            if row is not None:
                account_name, region_name = row[0], row[1]

        owner_name: str | None = None
        if c.owner_user_id is not None:
            row = (
                await self.session.execute(
                    select(User.first_name, User.last_name).where(User.id == c.owner_user_id)
                )
            ).first()
            if row is not None:
                owner_name = f"{row[0] or ''} {row[1] or ''}".strip() or None

        last_activity_at = (
            await self.session.execute(
                select(func.max(Activity.occurred_at))
                .where(Activity.contact_id == c.id)
                .where(Activity.org_id == self.org_id)
            )
        ).scalar_one_or_none()

        latest = (
            await self.session.execute(
                select(Lead.status)
                .where(Lead.primary_contact_id == c.id)
                .where(Lead.org_id == self.org_id)
                .where(Lead.is_deleted.is_(False))
                .order_by(Lead.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        status_code = (
            (latest.value if hasattr(latest, "value") else str(latest))
            if latest is not None else None
        )
        status_label: str | None = None
        if status_code:
            status_label = (
                await self.session.execute(
                    select(LeadStatusDisplay.label)
                    .where(LeadStatusDisplay.org_id == self.org_id)
                    .where(LeadStatusDisplay.code == status_code)
                )
            ).scalar_one_or_none()

        opportunities_count = (
            await self.session.execute(
                select(func.count(Opportunity.id))
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.primary_contact_id == c.id)
                .where(Opportunity.close_outcome.is_(None))
                .where(Opportunity.is_deleted.is_(False))
            )
        ).scalar_one()

        return {
            "id": c.id,
            "account_id": c.account_id,
            "first_name": c.first_name,
            "last_name": c.last_name,
            "email": c.email,
            "phone": c.phone,
            "title": c.title,
            "linkedin_url": c.linkedin_url,
            "is_primary": c.is_primary,
            "is_decision_maker": c.is_decision_maker,
            "is_influencer": c.is_influencer,
            "created_at": c.created_at,
            "owner_user_id": c.owner_user_id,
            "owner_name": owner_name,
            "account_name": account_name,
            "region_name": region_name,
            "last_activity_at": last_activity_at,
            "latest_lead_status": status_code,
            "latest_lead_status_label": status_label,
            "lifecycle_stage": c.lifecycle_stage,
            "lead_status": c.lead_status,
            "preferred_channel": c.preferred_channel,
            "last_interaction_at": c.last_interaction_at,
            "notes": c.notes,
            "is_hiring_manager": c.is_hiring_manager,
            "contact_department": c.contact_department,
            "reports_to": c.reports_to,
            "team_size": c.team_size,
            "hires_for": c.hires_for,
            "contact_source": c.contact_source,
            "location": c.location,
            "next_follow_up_on": c.next_follow_up_on,
            "next_follow_up_note": c.next_follow_up_note,
            "opportunities_count": opportunities_count,
        }
