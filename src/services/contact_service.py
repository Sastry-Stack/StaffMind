"""Contact service — CRUD + per-account listing. Iron Rule 4 enforced
at all three layers (tenancy + region + restricted-partner allow-list).

Spec: §05.02, §05.18, §05.19, §04.3.
"""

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

# Sentinel for partial-update parameters. `None` is a legitimate value
# meaning "set to NULL" (e.g. unassign owner); we need a separate "no
# change requested" marker so callers can distinguish the two intents.
_NOT_SET: Any = object()


def _as_list(v):
    """Normalize a single value or list into a list (for ``col.in_([...])``).
    A single value stays byte-equivalent to the old ``col == value`` path."""
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


class ContactService(TenantScopedService):
    """Contacts inherit region scope through their owning account (contacts
    table has no region column). The region filter is therefore applied via
    a JOIN to `accounts.region_id` for non-leadership actors. The
    restricted-partner allow-list filters directly on `contacts.account_id`.
    """

    # Sort allowlist -- a safe public key to a real column. A ClassVar rather
    # than a local so the ONE place that knows what a contact may be sorted by
    # is the code that sorts it: the agent query surface reads this table
    # instead of restating it. While it was a local, that surface saw an EMPTY
    # sort list and refused every sort the model tried -- which reached the
    # user as "contacts aren't returning results", when listing them worked.
    _SORT_COLUMNS: ClassVar[dict[str, Any]] = {
        "name": Contact.last_name,
        "created": Contact.created_at,
        "email": Contact.email,
        "title": Contact.title,
    }
    # Sorts by another table's NAME, so they need a JOIN (see `list`).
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
        #: Per-COLUMN text filters (the header funnels). Each narrows ONE
        #: column, unlike `q` which spans first name, last name, email and
        #: title at once.
        name_contains: str | None = None,
        email_contains: str | None = None,
        account_contains: str | None = None,
        #: Staffing (0098): only hiring managers (True) or only others (False).
        is_hiring_manager: bool | None = None,
        #: Specific contacts, BY ID. Mirrors the accounts list's `id` filter
        #: and exists for the same reason: it is how a restored saved view
        #: turns the ids it stored back into the NAMES the Contact funnel
        #: shows. Without it a saved contact filter reloads as bare uuids.
        contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        #: Specific regions, BY ID (multi-select). A contact has NO region of
        #: its own -- this narrows on the OWNING ACCOUNT's region, which is the
        #: same region the grid already shows in its Region column.
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return enriched contact rows for the redesigned Contacts list.

        Each row is a dict carrying every Contact column plus denormalized
        owner_name, account_name, last_activity_at, latest_lead_status, and
        latest_lead_status_label. The router maps this dict directly into
        `ContactResponse`. The pure-Contact list shape used by older callers
        is gone — there were no other in-tree callers (see git history of
        this file) and the integration tests don't exercise this method.
        """
        # Correlated scalar subqueries — one row per contact, executed per
        # outer row. With ~200 contacts and an FK index on contact_id this
        # is well under 50ms. If the page grows we can move these into a
        # CTE-with-windows later.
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
                # Resolved through the account, because a contact has no region
                # of its own. OUTER for the same reason the account join is:
                # an unparented contact, or an account with no region, must
                # still appear — with no region, not with a made-up one.
                rgn.name.label("region_name"),
                owner.first_name.label("owner_first_name"),
                owner.last_name.label("owner_last_name"),
                last_activity_subq.label("last_activity_at"),
                latest_lead_status_subq.label("latest_lead_status"),
            )
            # OUTER join since 0065: the account is optional, and an INNER
            # join here silently dropped every unparented contact from the
            # list — imported, counted, and invisible.
            .outerjoin(acct, acct.id == Contact.account_id)
            .outerjoin(rgn, rgn.id == acct.region_id)
            .outerjoin(owner, owner.id == Contact.owner_user_id)
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
        if self.is_region_scoped:
            # `NULL == region` is NULL → false, so an unparented contact is
            # excluded here. Deliberate (0065): it has no region to check, and
            # fail-closed beats showing a record the scope rules can't place.
            stmt = stmt.where(self.region_predicate(acct.region_id))
        stmt = await self.apply_restricted_partner_scope(stmt, Contact.account_id)
        stmt = self.apply_ownership_scope(stmt, Contact.owner_user_id)
        # Categorical filters accept a single value or a list (multi-value);
        # a single value → `col.in_([one])` ≡ the old `col == value`.
        if account_id is not None:
            stmt = stmt.where(Contact.account_id.in_(_as_list(account_id)))
        if owner_user_id is not None:
            stmt = stmt.where(Contact.owner_user_id.in_(_as_list(owner_user_id)))

        # Keyword + created date-range — Contact-only conditions so they apply
        # identically to the count query below (no join cardinality surprises).
        conds = []
        if is_hiring_manager is not None:
            conds.append(Contact.is_hiring_manager.is_(bool(is_hiring_manager)))
        if q and q.strip():
            like = f"%{q.strip()}%"
            # The NAME arms go through the shared rule (`name_search`), which
            # also matches the FULL name. Spelled out per column here, this
            # predicate could not match "Mark Marsh" at all — the import had
            # correctly split the name across two columns, so no single column
            # contained the string. Reported from prod 2026-12-09; the global
            # ⌘K search had concatenated all along, so the same person was
            # findable there and not here.
            # Email and title keep the RAW term: a comma is a separator in a
            # name and a character in a title ("CEO, MSMNET Security").
            name_cond = person_name_predicate(
                Contact.first_name, Contact.last_name, q
            )
            conds.append(
                name_cond | Contact.email.ilike(like) | Contact.title.ilike(like)
            )
        # PER-COLUMN text filters. The Name funnel matches the name the grid
        # SHOWS — first or last or both — and not the email or title, which `q`
        # also covers; a funnel in the Name header that matched an email would
        # be lying about which column it narrows. It uses the SAME rule as `q`
        # above, because a funnel that found fewer people than the search box
        # is the same bug wearing a different hat.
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

            # A contact carries no region column (0065) -- it inherits the
            # OWNING ACCOUNT's, which is exactly what the grid's Region column
            # displays, so the funnel narrows the column it sits in.
            # EXISTS for the same reason `account_contains` below uses one: the
            # caller adds its own sort joins and a second join could duplicate
            # rows. Being a Contact-only condition it also lands on the COUNT
            # query unchanged, so the total cannot disagree with the page.
            # Consequence, stated rather than hidden: an UNPARENTED contact has
            # no region and therefore matches no region filter -- the same
            # fail-closed rule region SCOPE already applies to it above.
            conds.append(
                select(_AcctRgn.id)
                .where(_AcctRgn.id == Contact.account_id)
                .where(_AcctRgn.region_id.in_(_as_list(region_id)))
                .exists()
            )
        if account_contains and account_contains.strip():
            from src.models.account import Account as _AcctCol

            # EXISTS rather than a join: the caller adds its own sort joins,
            # and a second join here could duplicate rows.
            conds.append(
                select(_AcctCol.id)
                .where(_AcctCol.id == Contact.account_id)
                .where(_AcctCol.name.ilike(f"%{account_contains.strip()}%"))
                .exists()
            )
        # created_at is an INSTANT — bounds are UTC instants from the user's
        # local day (raw timestamptz compare, never a UTC-day cast). See
        # account_service for the rationale.
        from src.services.timezone import parse_utc_bound
        _from = parse_utc_bound(date_from, end_of_day=False)
        _to = parse_utc_bound(date_to, end_of_day=True)
        if _from is not None:
            conds.append(Contact.created_at >= _from)
        if _to is not None:
            conds.append(Contact.created_at <= _to)
        for c in conds:
            stmt = stmt.where(c)

        # Sort allowlist (always includes a date). Unknown → created_at.
        _sort_map = self._SORT_COLUMNS
        key = (sort or "").strip().lower()
        sort_col = acct.name if key == "account" else _sort_map.get(key, Contact.created_at)
        asc = str(order).lower() == "asc"
        sort_col = sort_col.asc() if asc else sort_col.desc()
        # `Contact.id` last: rows sharing the sort value (bulk imports have
        # identical created_at) otherwise paginate non-deterministically.
        if key == "name":
            tiebreak = Contact.first_name.asc() if asc else Contact.first_name.desc()
            stmt = stmt.order_by(sort_col, tiebreak, Contact.id)
        else:
            stmt = stmt.order_by(sort_col, Contact.id)
        stmt = stmt.limit(limit).offset(offset)

        rows = (await self.session.execute(stmt)).all()

        # Resolve latest_lead_status codes → display labels in a single
        # follow-up query so we don't do N round-trips.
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

        # Per-account deal tallies (2026-08-04) — one grouped query over the
        # page's accounts so the grid can show open/won/lost next to each
        # contact without N+1 (mirrors the accounts router's aggregate).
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
                # Migration 0026 fields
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

        # Count is a plain Contact-only query — joins for denorm aren't
        # needed and would change the row cardinality if a contact had
        # multiple matching join rows (it doesn't, since acct join is 1:1).
        cnt = (
            select(func.count(Contact.id))
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
        if self.is_region_scoped:
            acct2 = aliased(Account)
            # Same join KIND as the list query (outer), same region rule, or
            # the total disagrees with the rows on the page.
            cnt = cnt.outerjoin(acct2, acct2.id == Contact.account_id).where(
                self.region_predicate(acct2.region_id)
            )
        cnt = await self.apply_restricted_partner_scope(cnt, Contact.account_id)
        # Same rule as the page above, or the total disagrees with the rows.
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
        # Both are nullable on the COLUMN -- account since 0065, email since
        # 0066 -- and these annotations said otherwise, which is why the
        # importer refused every contact arriving without a company. That is
        # 58% of a real Dynamics export (1,771 of 3,044): people who exist,
        # whose phone number the org has, dropped because a type hint
        # disagreed with the schema.
        #
        # An unparented contact is a real record with a real limitation, and
        # `list()` already handles it: region-scoped actors cannot see one,
        # deliberately, because it has no account and so no region to check
        # (fail-closed beats showing a record the scope rules cannot place).
        account_id: uuid.UUID | None = None,
        # Nullable on the COLUMN since 0075 (Dynamics requires only a last
        # name, and a badge scan can carry neither). Same shape as the two
        # above: absence is legal here, `ContactCreate` still demands a value
        # from a human. The guard below is what stops absence becoming an
        # empty record.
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
        # RBAC (2026-07-16): creating a contact is a write action — sales roles
        # + Marketing (campaign contacts) + Pre-Sales (deal support). Delivery
        # PMO is excluded.
        self.require_role(*CONTACT_WRITE_ROLES)
        # A contact needs ONE handle, and 0075 is why this is explicit now.
        # With both names nullable and email nullable since 0066, all three
        # could be absent at once — and a row with no name, no address and no
        # company is not a person, it is an id. Refused HERE rather than in the
        # importer so every caller gets the rule, and refused as `Validation`
        # so an import reports it as a readable row error.
        #
        # Blanks are normalised to None on the way in: a caller sending "" for
        # a name meant "there isn't one", and storing the empty string makes
        # every nameless contact compare equal (the dedup hazard the model
        # documents for its address fields).
        first_name = (first_name or "").strip() or None
        last_name = (last_name or "").strip() or None
        if not (first_name or last_name or (email or "").strip()):
            raise Validation(
                "A contact needs a first name, a last name or an email "
                "address — a record with none of the three cannot be "
                "identified by anyone.",
            )
        # Iron Rule 4 write-side: org + region + partner allow-list, all
        # enforced inside the shared guard (this used to be the one service
        # with its own region check — that logic now lives in
        # TenantScopedService.assert_account_visible for every caller).
        # Only when there IS one. There is no FK to guard on a NULL, and
        # calling the guard with None would 404 a legitimate record.
        if account_id is not None:
            await self.assert_account_visible(account_id)
        # Explicit owner_user_id wins; otherwise default to the actor.
        # Assigning someone ELSE on create is manager+ (the old comment
        # claimed the router checked this — it never did), and the target
        # must be an active in-org user (F-06: an out-of-org "owner" can
        # never see the record).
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
                # `str(None)` would write the literal "None" into the audit
                # trail, which reads as a value rather than as an absence.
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
        """PATCH semantics — only fields explicitly provided (i.e. not
        `_NOT_SET`) are changed. `None` is a legitimate value meaning
        "clear this nullable field" (e.g. unassign owner).

        Role policy: the contact's owner can edit it; any other rep must
        be sales_manager+. Owner reassignment (`owner_user_id` provided)
        always requires sales_manager+ — reps can't transfer ownership
        away from themselves.

        Iron Rule 4 visibility enforced via `self.get`.
        """
        contact = await self.get(contact_id)

        # RBAC: editing a contact is a write action (same set as create); the
        # owner-vs-manager rules below still apply on top.
        self.require_role(*CONTACT_WRITE_ROLES)

        # Reassignment is privileged regardless of who owns the row — but it
        # is the CHANGE that is privileged, not the field being present.
        #
        # This gated on presence until 2026-10-28, and the edit drawer sends
        # the whole record back including the owner it just displayed. So a
        # rep who opened their own contact, corrected the phone number and hit
        # Save was refused with "The Sales Rep role isn't permitted for this
        # action" — for a reassignment they had not made. Reported from
        # production; the same user could edit the identical field from the
        # grid's inline cell, which sends one key and never tripped this.
        if owner_user_id is not _NOT_SET and owner_user_id != contact.owner_user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")

        # All other edits: owner-locked unless manager+.
        #
        # EXCEPT in Staffing (2026-11-25): contacts there are a SHARED list,
        # like the accounts they belong to ("not assigned to anyone"), so any
        # Staffing role may keep a hiring manager's details current. Services
        # keeps the owner lock unchanged — this branch is unreachable for a
        # Services actor, whose division is never "staffing".
        from src.core.division import STAFFING, STAFFING_ROLES

        shared_staffing = self.division == STAFFING and self.actor.role in STAFFING_ROLES
        if contact.owner_user_id != self.actor.user_id and not shared_staffing:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")

        prior: dict[str, Any] = {}
        # Re-parent to a different account. Added 2026-08-31: create took an
        # account_id but update never did, so a contact filed under the WRONG
        # company could not be corrected from anywhere — not the UI, not an
        # import repair. The D365 load surfaced it: a source batch had the
        # account column zipped onto unrelated people (a @usbank.com director
        # filed under Accenture) and nothing in the product could move them.
        # Manager+ because re-parenting moves a person between books of
        # business; Iron Rule 4 via assert_account_visible (org 404 + region +
        # restricted-partner overlay), the same guard create uses.
        #
        # Gated on the CHANGE, not on the field being present — same fix and
        # same reason as the owner gate above (2026-10-28). The drawer always
        # posts `account_id`, so presence-gating refused every non-manager
        # edit of a contact's email or phone.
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
        # Staffing contact details + follow-up (0099).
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
        # Staffing (0098).
        if is_hiring_manager is not _NOT_SET and bool(is_hiring_manager) != contact.is_hiring_manager:
            prior["is_hiring_manager"] = contact.is_hiring_manager
            contact.is_hiring_manager = bool(is_hiring_manager)
        if contact_department is not _NOT_SET:
            dept = (contact_department or "").strip() or None
            if dept != contact.contact_department:
                prior["contact_department"] = contact.contact_department
                contact.contact_department = dept
        if notes is not _NOT_SET and notes != contact.notes:
            # The PRIOR text goes in the audit row, not just "notes changed" —
            # overwriting a colleague's note is the loss worth being able to
            # undo, and a diff you cannot read is not a record of it.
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
                    # The new values, so the trail says what it became and not
                    # only what it was (the lead audit's shape).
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
        """Apply per-contact owner assignments in one transaction.
        Returns the prior owner of each touched contact so the caller
        can build a one-click Undo by replaying the prior assignments.

        Role: sales_manager / exec / org_admin / super_admin.
        Iron Rule 4 visibility: contacts the actor cannot see are silently
        dropped (no leak via row count). Symmetric with single PATCH.
        """
        self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")
        if not assignments:
            return []

        ids = [a[0] for a in assignments]
        target_by_id = {a[0]: a[1] for a in assignments}

        # ISO-06. Runs BEFORE `assert_assignable_owner` below so a batch
        # naming another tenant's contact is refused on the contact, not on
        # whichever owner happens to be validated first.
        await self.assert_all_in_org(Contact, ids, label="contacts")

        contacts = await self._scoped_contacts(ids)

        prior: list[tuple[uuid.UUID, uuid.UUID | None]] = []
        # Validate every distinct target ONCE (active, in-org) before any write.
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
        """Soft-delete many contacts (is_deleted = true).
        Role: org_admin / super_admin.
        IR-4 visibility applied — out-of-scope IDs are silently skipped.
        Returns count of rows actually flipped (a row already deleted is
        not double-counted).
        """
        self.require_role(*DELETE_ROLES)
        if not contact_ids:
            return 0
        await self.assert_all_in_org(Contact, contact_ids, label="contacts")  # ISO-06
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
        """Undo a bulk_delete — flip is_deleted back to False for the
        given contact IDs. Role: org_admin / super_admin. IR-4 applied via
        a soft-delete-included scoped query (we can't reach a deleted row
        with the normal `is_deleted = false` predicate).
        """
        self.require_role(*DELETE_ROLES)
        if not contact_ids:
            return 0
        await self.assert_all_in_org(Contact, contact_ids, label="contacts")  # ISO-06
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

    # 0065 — every region-scope join to `accounts` below is an OUTER join.
    # A contact's account is optional, and an INNER join silently dropped
    # unparented contacts from lists, recycle bin, search and reads. The region
    # predicate still excludes them for region-scoped actors (NULL == region is
    # false), which is the intended fail-closed behaviour: a contact with no
    # account has no region to check.
    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Contact], int]:
        """Soft-deleted contacts this actor may see — the recycle-bin read.

        Contacts carry no region_id, so region scope joins the owning account —
        the same shape `_scoped_contacts` uses. Role gating belongs to the
        caller (RecycleBinService).
        """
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
        """Helper used by all bulk endpoints. Returns the Contact rows the
        actor is allowed to see among the given IDs. Iron Rule 4 — all
        three layers (tenancy + region + restricted-partner) applied."""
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
        # Iron Rule 4 — all three layers. Out-of-scope returns 404 (§05.18 AC).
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
        """Explained relationship health for ONE contact.

        Gathers the interaction signals `contact_relationship_rules` consumes
        and returns its explained score. This service does the SQL; the scoring
        lives in the pure rules module (one home, same law as coach_rules) —
        never add a weight or threshold here.

        Scoped + 404 via `get()` (Iron Rule 4, all three layers). Read-only:
        there is no write path to a health score, and nothing is cached, so it
        can never go stale against the rows it explains.

        Note on evidence: only LOGGED activity rows count. `last_interaction_at`
        is a hand-editable field with no row behind it, so it is deliberately
        not scored — a typed date is not an interaction.
        """
        c = await self.get(contact_id)
        now = datetime.now(UTC)
        cadence_since = now - timedelta(days=rules.CADENCE_WINDOW_DAYS)
        depth_since = now - timedelta(days=rules.DEPTH_WINDOW_DAYS)

        recent = Activity.occurred_at >= cadence_since
        is_call = Activity.activity_type == ActivityType.CALL
        is_meeting = Activity.activity_type == ActivityType.MEETING

        # One pass over this contact's activity rows for every count the
        # scorer needs (full population — no row caps, no sampling).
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
                    # They answered / showed up: a connected call, or a meeting
                    # that was not recorded as a no-show.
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

        # Commitments made in a meeting with THIS contact, still open and past
        # due — the one factor about our reliability, not theirs. ActionItem has
        # no contact column, so it joins through its source activity.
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
        """Enriched single-contact read for the detail page.

        The plain `get()` returns a bare Contact, so the detail page showed a
        blank Account section, no last-interaction, and Opportunities stuck at 0.
        This returns the SAME denormalized shape as `list()` (account name,
        owner, last activity, latest lead status) PLUS an open-opportunities
        count (Opportunity.primary_contact_id). Scoped + 404 via `get()`.
        """
        c = await self.get(contact_id)

        account_name: str | None = None
        region_name: str | None = None
        if c.account_id is not None:
            # One row, both values. Read together rather than in two queries
            # so the detail page cannot disagree with the list about which
            # company a contact belongs to and which region that company is in.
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

        # Open opportunities where this contact is the primary — the real
        # source for the "Opportunities" stat that was hardcoded to 0.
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
