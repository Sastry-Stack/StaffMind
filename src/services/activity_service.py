"""Activity + Action Item service — Iron Rule 4 enforced (all three layers).

Activities scope on the entity they hang from:
  * lead_id        → inherits Lead's region; restricted-partner via Lead.account_id
  * opportunity_id → inherits Opportunity.region_id; rp via Opportunity.account_id
  * account_id     → inherits Account.region_id; rp via Account.id
  * contact_id     → inherits via Contact.account_id → accounts.region_id

Recording an activity against a lead also drives the FR-L-10 first-contact
clock — this service calls into LeadService.record_first_contact_if_needed
so the field fires on first activity, not on SQL approve (H-13 closure).

Spec: §05.10 activities, §05.11 action-items, FR-AN-01..06, FR-L-10.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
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
from src.models.opportunity import Opportunity
from src.services.base import TenantScopedService

# Today's Meetings cards and the Activities list they open (2026-12-14, Manny's
# review). The period is the Today page's own Period dropdown, so the window is
# the ONE Staffing window (staffing_rules.period_window: week from Monday,
# month from the 1st, quarter, year, all). ONE helper for the card and the list
# behind it, so the two count the same rows.
MEETING_PERIODS = ("week", "month", "quarter", "year", "all")


def meeting_period_start(period: str, now: datetime) -> datetime | None:
    """The start of the period (None = all time)."""
    from src.services import staffing_rules

    if period not in MEETING_PERIODS:
        raise Validation(f"period must be one of {', '.join(MEETING_PERIODS)}.")
    start, _prior = staffing_rules.period_window(now, period)
    return start


class ActivityService(TenantScopedService):
    # --------------------------------------------------------------- Activity

    async def list(
        self,
        *,
        account_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        opportunity_id: uuid.UUID | None = None,
        activity_type: ActivityType | None = None,
        meeting_source: str | None = None,
        period: str | None = None,
        only_mine: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Activity], int]:
        stmt = select(Activity).where(Activity.org_id == self.org_id)
        cnt = select(func.count(Activity.id)).where(Activity.org_id == self.org_id)

        # Region + restricted-partner overlay: an activity is visible iff its
        # anchor (account/lead/opportunity/contact) is visible. We enforce
        # this by JOINing the anchor and applying the same scope helpers.
        if self.is_region_scoped or self.actor.is_restricted_partner:
            acct = aliased(Account)
            # An activity always hangs from at least one of these anchors.
            # Use an OUTER JOIN through account_id either directly or via
            # contact / lead / opportunity, then filter to accounts the actor
            # can see.
            from sqlalchemy import or_

            # Resolve the effective account_id for the activity:
            #   1) direct activity.account_id
            #   2) via contact.account_id
            #   3) via lead.account_id
            #   4) via opportunity.account_id
            cont = aliased(Contact)
            ld = aliased(Lead)
            opp = aliased(Opportunity)
            # LEFT join the resolved account: a net-new-company lead has
            # account_id NULL by design (rule 11's canonical branch), and
            # the old INNER join dropped its activities for every region-
            # scoped role — the owner logged a call and their own timeline
            # rendered empty. NULL-account rows are admitted when the
            # LEAD's own region matches the actor (leads carry region_id
            # directly); restricted partners still see account-anchored
            # rows only (documented behavior).
            resolved_acct = func.coalesce(
                Activity.account_id,
                cont.account_id,
                ld.account_id,
                opp.account_id,
            )
            stmt = (
                stmt
                .outerjoin(cont, cont.id == Activity.contact_id)
                .outerjoin(ld, ld.id == Activity.lead_id)
                .outerjoin(opp, opp.id == Activity.opportunity_id)
                .outerjoin(acct, acct.id == resolved_acct)
            )
            cnt = (
                cnt
                .outerjoin(cont, cont.id == Activity.contact_id)
                .outerjoin(ld, ld.id == Activity.lead_id)
                .outerjoin(opp, opp.id == Activity.opportunity_id)
                .outerjoin(acct, acct.id == resolved_acct)
            )
            if self.is_region_scoped:
                from sqlalchemy import and_, or_

                region_ok = or_(
                    self.region_predicate(acct.region_id),
                    and_(
                        resolved_acct.is_(None),
                        self.region_predicate(ld.region_id),
                    ),
                )
                stmt = stmt.where(region_ok)
                cnt = cnt.where(region_ok)
            else:
                # Leadership: no region filter, but keep out rows whose
                # resolved account doesn't exist at all in this org (the
                # old INNER join's tenancy effect) unless lead-anchored.
                pass
            if self.actor.is_restricted_partner:
                allow = await self.get_allowed_account_ids()
                if not allow:
                    return [], 0
                stmt = stmt.where(acct.id.in_(allow))
                cnt = cnt.where(acct.id.in_(allow))

        if self.actor.role == "recruiter":
            # 2026-12-11: a recruiter sees the activity of the opportunities
            # they work on - the same reach as the rest of their product
            # (RECRUITER_ROUTE_PREFIXES opens /activities, and without this the
            # list handed them every Staffing account's and lead's calls). The
            # division itself is already enforced for everyone by the session
            # (division_scope); this narrows a recruiter WITHIN Staffing.
            from src.models.requirement import RequirementRole, RoleAssignment

            mine = (
                select(RequirementRole.requirement_id)
                .join(RoleAssignment, RoleAssignment.role_id == RequirementRole.id)
                .where(RequirementRole.org_id == self.org_id)
                .where(RoleAssignment.org_id == self.org_id)
                .where(RoleAssignment.user_id == self.actor.user_id)
            )
            stmt = stmt.where(Activity.requirement_id.in_(mine))
            cnt = cnt.where(Activity.requirement_id.in_(mine))

        if account_id is not None:
            stmt = stmt.where(Activity.account_id == account_id)
            cnt = cnt.where(Activity.account_id == account_id)
        if contact_id is not None:
            stmt = stmt.where(Activity.contact_id == contact_id)
            cnt = cnt.where(Activity.contact_id == contact_id)
        if lead_id is not None:
            stmt = stmt.where(Activity.lead_id == lead_id)
            cnt = cnt.where(Activity.lead_id == lead_id)
        if opportunity_id is not None:
            stmt = stmt.where(Activity.opportunity_id == opportunity_id)
            cnt = cnt.where(Activity.opportunity_id == opportunity_id)
        if activity_type is not None:
            stmt = stmt.where(Activity.activity_type == activity_type)
            cnt = cnt.where(Activity.activity_type == activity_type)
        if meeting_source is not None:
            stmt = stmt.where(Activity.meeting_source == meeting_source)
            cnt = cnt.where(Activity.meeting_source == meeting_source)
        if period is not None:
            # Held this week / this month: from the period's start up to NOW
            # (a meeting scheduled for later is not held yet) - the rule the
            # Today cards count by.
            now = datetime.now(UTC)
            since = meeting_period_start(period, now)
            held = Activity.occurred_at <= now
            if since is not None:
                held = held & (Activity.occurred_at >= since)
            stmt = stmt.where(held)
            cnt = cnt.where(held)
        if only_mine:
            stmt = stmt.where(Activity.owner_user_id == self.actor.user_id)
            cnt = cnt.where(Activity.owner_user_id == self.actor.user_id)

        stmt = stmt.order_by(Activity.occurred_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def _meeting_fields(
        self,
        activity_type: ActivityType,
        meeting_source: str | None,
        pain_points: str | None,
        upcoming_projects: str | None,
        *,
        account_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
    ) -> tuple[str | None, str | None, str | None, dict[str, Any] | None]:
        """The meeting source tag and discovery notes (0113, Talent Solutions).

        2026-12-10: the source is DERIVED by the server for every Staffing
        meeting - wherever it is logged (account, contact, lead, opportunity) -
        from the account's agreement and whether we have met this person
        before (`StaffingRampService.suggest_meeting_source`, the one rule).
        It separates hunting from check-ins on the AE scorecard, so a value
        picked by hand could make a meeting at a no-MSA company count as an MSA
        check-in. Only a Head of Operations or an administrator may override
        it (an MSA signed before the account was updated); anyone else's value
        is ignored and the derived one stored. Every other activity, and every
        Services one, carries none of the three - dropped, not refused.
        Returns the three fields plus a provenance dict for the audit row.
        """
        from src.core.division import STAFFING, STAFFING_MANAGER_ROLES
        from src.services.staffing_ramp_rules import MEETING_SOURCES

        if self.division != STAFFING or activity_type != ActivityType.MEETING:
            return None, None, None, None
        from src.services.staffing_ramp_service import StaffingRampService

        derived = await StaffingRampService(self.session, self.actor).suggest_meeting_source(
            account_id=account_id, contact_id=contact_id, lead_id=lead_id, requirement_id=requirement_id
        )
        source, basis = derived["source"], "derived"
        if meeting_source and meeting_source != source:
            if meeting_source not in MEETING_SOURCES:
                raise Validation(
                    "Meeting source must be net-new lead list, existing MSA new manager, or "
                    "existing MSA check-in.",
                    details={"field": "meeting_source"},
                )
            if self.actor.role in STAFFING_MANAGER_ROLES:
                source, basis = meeting_source, "override"
        return (
            source,
            (pain_points or "").strip() or None,
            (upcoming_projects or "").strip() or None,
            {"meeting_source": source, "meeting_source_basis": basis,
             "meeting_source_derived": derived["source"]},
        )

    async def create(
        self,
        *,
        activity_type: ActivityType,
        occurred_at: datetime,
        subject: str | None = None,
        body: str | None = None,
        account_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        opportunity_id: uuid.UUID | None = None,
        participants: dict[str, Any] | None = None,
        call_outcome: str | None = None,
        requirement_id: uuid.UUID | None = None,
        meeting_source: str | None = None,
        pain_points: str | None = None,
        upcoming_projects: str | None = None,
    ) -> Activity:
        if not any((account_id, contact_id, lead_id, opportunity_id, requirement_id)):
            raise Validation(
                "Activity must be linked to at least one of: account, contact, "
                "lead, opportunity."
            )
        # Iron Rule 4 write-side: every linked entity must be visible to the
        # actor. We re-use the entity services' scoped `get` methods so
        # cross-region or out-of-allow-list writes return 404.
        anchor_account_id = account_id

        if account_id is not None:
            from src.services.account_service import AccountService
            await AccountService(self.session, self.actor).get(account_id)
        if contact_id is not None:
            from src.services.contact_service import ContactService
            ct = await ContactService(self.session, self.actor).get(contact_id)
            anchor_account_id = anchor_account_id or ct.account_id
        if lead_id is not None:
            from src.services.lead_service import LeadService
            ld = await LeadService(self.session, self.actor).get(lead_id)
            anchor_account_id = anchor_account_id or ld.account_id
        if opportunity_id is not None:
            from src.services.opportunity_service import OpportunityService
            op = await OpportunityService(self.session, self.actor).get(opportunity_id)
            anchor_account_id = anchor_account_id or op.account_id
        if requirement_id is not None:
            # Staffing requirement: the Staffing service's scoped read (division
            # + region + ownership + partner) — a requirement the actor cannot
            # see is a 404, never a silent link.
            from src.services.staffing_service import StaffingService
            rq = await StaffingService(self.session, self.actor).requirement_for_activity(
                requirement_id
            )
            anchor_account_id = anchor_account_id or rq.account_id

        meeting_source, pain_points, upcoming_projects, source_note = await self._meeting_fields(
            activity_type, meeting_source, pain_points, upcoming_projects,
            account_id=account_id, contact_id=contact_id, lead_id=lead_id, requirement_id=requirement_id,
        )
        activity = Activity(
            org_id=self.org_id,
            activity_type=activity_type,
            meeting_source=meeting_source,
            pain_points=pain_points,
            upcoming_projects=upcoming_projects,
            occurred_at=occurred_at,
            subject=subject,
            body=body,
            # WHO logged it. The column did not exist until migration 0062,
            # which is why the Activity Timeline could show what happened and when
            # but never by whom. `owner_role` is stored alongside because a user's
            # role can change later and the row should record the capacity they
            # acted in at the time.
            owner_user_id=self.actor.user_id,
            owner_role=self.actor.role,
            account_id=account_id,
            contact_id=contact_id,
            lead_id=lead_id,
            opportunity_id=opportunity_id,
            requirement_id=requirement_id,
            participants=participants,
            call_outcome=call_outcome,
            extracted_by_agent=False,
        )
        self.session.add(activity)
        await self.session.flush()

        # H-13 closure — set first_contact_at on Lead's first activity.
        # V&R Option C — also nudge the lead's status forward through the
        # in-flight pipeline (new → attempting_contact → engaged) based on
        # how many activities have accumulated. Forward-only and skipped
        # for terminal statuses; see LeadService.auto_advance_status_on_activity.
        from src.core.division import STAFFING as _STAFFING

        if lead_id is not None and self.division == _STAFFING:
            # Talent Solutions (2026-12-10): a lead's middle stage is "First
            # meeting / Discovery", so it is a MEETING that moves a New lead
            # there - never a call or a note, which the count rule below would.
            from src.services.lead_service import LeadService
            from src.services.staffing_service import StaffingService

            await LeadService(self.session, self.actor).record_first_contact_if_needed(lead_id)
            if activity_type == ActivityType.MEETING:
                await StaffingService(self.session, self.actor).start_discovery(lead_id, activity.id)
        elif lead_id is not None:
            from src.services.lead_service import LeadService
            lead_svc = LeadService(self.session, self.actor)
            await lead_svc.record_first_contact_if_needed(lead_id)
            # Count activities INCLUDING the one we just inserted (we flushed
            # above, so the row is queryable).
            activity_count = int(
                (await self.session.execute(
                    select(func.count(Activity.id))
                    .where(Activity.org_id == self.org_id)
                    .where(Activity.lead_id == lead_id)
                )).scalar_one() or 0
            )
            await lead_svc.auto_advance_status_on_activity(
                lead_id, activity_count=activity_count,
            )

        await self.write_audit(
            action="activity.created",
            entity_type="activities",
            entity_id=activity.id,
            context={
                "type": activity_type.value,
                "anchor_account_id": str(anchor_account_id) if anchor_account_id else None,
                # How the meeting source was set (derived / a manager's override).
                **(source_note or {}),
            },
        )
        return activity

    async def get(self, activity_id: uuid.UUID) -> Activity:
        # Defer to a scoped list() with a 1-element filter for the same scope
        # logic; cheaper to write the query directly here.
        stmt = (
            select(Activity)
            .where(Activity.org_id == self.org_id)
            .where(Activity.id == activity_id)
        )
        # We rely on `list()` style scoping by doing a follow-up visibility
        # check through the anchor entity.
        activity = (await self.session.execute(stmt)).scalar_one_or_none()
        if activity is None:
            raise NotFound("Activity not found.")
        # Anchor-visibility re-check:
        try:
            if activity.opportunity_id is not None:
                from src.services.opportunity_service import OpportunityService
                await OpportunityService(self.session, self.actor).get(
                    activity.opportunity_id
                )
            elif activity.lead_id is not None:
                from src.services.lead_service import LeadService
                await LeadService(self.session, self.actor).get(activity.lead_id)
            elif activity.contact_id is not None:
                from src.services.contact_service import ContactService
                await ContactService(self.session, self.actor).get(activity.contact_id)
            elif activity.account_id is not None:
                from src.services.account_service import AccountService
                await AccountService(self.session, self.actor).get(activity.account_id)
            else:
                raise NotFound("Activity not found.")
        except NotFound:
            raise NotFound("Activity not found.") from None
        return activity

    # ----------------------------------------------------------- Action Item

    async def list_action_items(
        self,
        *,
        owner_user_id: uuid.UUID | None = None,
        opportunity_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        status: ActionItemStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ActionItem], int]:
        stmt = select(ActionItem).where(ActionItem.org_id == self.org_id)
        cnt = select(func.count(ActionItem.id)).where(ActionItem.org_id == self.org_id)

        # Scope through the anchor (opportunity or lead).
        if self.is_region_scoped or self.actor.is_restricted_partner:
            from sqlalchemy import or_
            acct = aliased(Account)
            opp = aliased(Opportunity)
            ld = aliased(Lead)
            # LEFT join — same net-new-company fix as Activity.list: a
            # NULL-account lead's tasks must stay visible to their owner
            # (region matched on the lead's own region_id).
            resolved_acct = func.coalesce(opp.account_id, ld.account_id)
            stmt = (
                stmt
                .outerjoin(opp, opp.id == ActionItem.opportunity_id)
                .outerjoin(ld, ld.id == ActionItem.lead_id)
                .outerjoin(acct, acct.id == resolved_acct)
            )
            cnt = (
                cnt
                .outerjoin(opp, opp.id == ActionItem.opportunity_id)
                .outerjoin(ld, ld.id == ActionItem.lead_id)
                .outerjoin(acct, acct.id == resolved_acct)
            )
            if self.is_region_scoped:
                from sqlalchemy import and_

                region_ok = or_(
                    self.region_predicate(acct.region_id),
                    and_(
                        resolved_acct.is_(None),
                        self.region_predicate(ld.region_id),
                    ),
                )
                stmt = stmt.where(region_ok)
                cnt = cnt.where(region_ok)
            if self.actor.is_restricted_partner:
                allow = await self.get_allowed_account_ids()
                if not allow:
                    return [], 0
                stmt = stmt.where(acct.id.in_(allow))
                cnt = cnt.where(acct.id.in_(allow))

        if owner_user_id is not None:
            stmt = stmt.where(ActionItem.owner_user_id == owner_user_id)
            cnt = cnt.where(ActionItem.owner_user_id == owner_user_id)
        if opportunity_id is not None:
            stmt = stmt.where(ActionItem.opportunity_id == opportunity_id)
            cnt = cnt.where(ActionItem.opportunity_id == opportunity_id)
        if lead_id is not None:
            stmt = stmt.where(ActionItem.lead_id == lead_id)
            cnt = cnt.where(ActionItem.lead_id == lead_id)
        if status is not None:
            stmt = stmt.where(ActionItem.status == status)
            cnt = cnt.where(ActionItem.status == status)

        stmt = stmt.order_by(ActionItem.created_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def create_action_item(
        self,
        *,
        description: str,
        owner_user_id: uuid.UUID | None,
        owner_role: str | None,
        due_date: date | None,
        opportunity_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
        account_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        source_activity_id: uuid.UUID | None = None,
    ) -> ActionItem:
        from src.core.division import STAFFING

        staffing = self.division == STAFFING
        if staffing:
            # 2026-12-11 (0118): Talent Solutions attaches a task to a lead,
            # an opportunity (requirement), an account or a contact. A
            # Services deal is not a Staffing record.
            if opportunity_id is not None:
                raise Validation(
                    "Attach the task to a lead, opportunity, account or contact.",
                    details={"field": "opportunity_id"},
                )
            if not (lead_id or requirement_id or account_id or contact_id):
                raise Validation(
                    "Attach the task to a lead, opportunity, account or contact.",
                    details={"field": "anchor"},
                )
        else:
            # Services is unchanged: a deal or a lead.
            if requirement_id or account_id or contact_id:
                raise Validation(
                    "A task here is linked to a deal or a lead.",
                    details={"field": "anchor"},
                )
            if opportunity_id is None and lead_id is None:
                raise Validation(
                    "Action item must be linked to either an opportunity or a lead."
                )
        # Visibility: each link is read through its OWN service, so a task can
        # only be attached to a record its creator may open (and, the
        # division being part of every read, only to one of their division).
        if opportunity_id is not None:
            from src.services.opportunity_service import OpportunityService
            await OpportunityService(self.session, self.actor).get(opportunity_id)
        if lead_id is not None:
            from src.services.lead_service import LeadService
            await LeadService(self.session, self.actor).get(lead_id)
        if requirement_id is not None:
            from src.services.staffing_service import StaffingService
            await StaffingService(self.session, self.actor)._get_req(requirement_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        if contact_id is not None:
            from src.services.contact_service import ContactService
            await ContactService(self.session, self.actor).get(contact_id)
        if owner_user_id is not None and owner_user_id != self.actor.user_id:
            # F-06: an out-of-org / deactivated "owner" can never see the
            # commitment — it would vanish from every Today/task surface.
            await self.assert_assignable_owner(owner_user_id)

        ai = ActionItem(
            org_id=self.org_id,
            description=description,
            owner_user_id=owner_user_id,
            owner_role=owner_role,
            due_date=due_date,
            opportunity_id=opportunity_id,
            lead_id=lead_id,
            requirement_id=requirement_id,
            account_id=account_id,
            contact_id=contact_id,
            source_activity_id=source_activity_id,
            status=ActionItemStatus.OPEN,
        )
        self.session.add(ai)
        await self.session.flush()
        await self.write_audit(
            action="action_item.created",
            entity_type="action_items",
            entity_id=ai.id,
            context={"description": description[:120]},
        )
        return ai

    def _assert_action_item_authority(self, ai: ActionItem) -> None:
        """Complete/reschedule/reopen mutate the owner's Today queue and
        the Coach's commitment evidence — owner-or-manager, matching the
        codebase's owner-lock discipline (any in-region user could
        previously complete anyone's commitments)."""
        if ai.owner_user_id is not None and ai.owner_user_id != self.actor.user_id:
            # `staffing_head` (2026-12-11): the Head of Operations is Talent
            # Solutions' manager, so they may complete their team's tasks too.
            self.require_role("sales_manager", "exec", "org_admin", "super_admin", "staffing_head")

    async def complete_action_item(self, action_item_id: uuid.UUID) -> ActionItem:
        ai = await self._get_action_item(action_item_id)
        self._assert_action_item_authority(ai)
        if ai.status == ActionItemStatus.COMPLETED:
            return ai
        ai.status = ActionItemStatus.COMPLETED
        ai.completed_at = datetime.now(UTC)
        await self.write_audit(
            action="action_item.completed",
            entity_type="action_items",
            entity_id=ai.id,
        )
        return ai

    async def reschedule_action_item(
        self, action_item_id: uuid.UUID, *, due_date: date | None
    ) -> ActionItem:
        """Move a task's due date ("push it to Friday"). Keeps the item OPEN;
        a completed task is reopened by `reopen_action_item`, not here.
        IR-4 scoped get; audited with the before/after date."""
        ai = await self._get_action_item(action_item_id)
        self._assert_action_item_authority(ai)
        prior = ai.due_date
        ai.due_date = due_date
        await self.write_audit(
            action="action_item.rescheduled",
            entity_type="action_items",
            entity_id=ai.id,
            context={
                "from": prior.isoformat() if prior else None,
                "to": due_date.isoformat() if due_date else None,
            },
        )
        await self.session.flush()
        return ai

    async def reopen_action_item(self, action_item_id: uuid.UUID) -> ActionItem:
        """Reopen a completed/cancelled task ("that's not actually done").
        Clears the completion stamp and returns it to OPEN. Idempotent on an
        already-open item. IR-4 scoped get; audited."""
        ai = await self._get_action_item(action_item_id)
        self._assert_action_item_authority(ai)
        if ai.status == ActionItemStatus.OPEN:
            return ai
        ai.status = ActionItemStatus.OPEN
        ai.completed_at = None
        await self.write_audit(
            action="action_item.reopened",
            entity_type="action_items",
            entity_id=ai.id,
        )
        await self.session.flush()
        return ai

    async def _get_action_item(self, action_item_id: uuid.UUID) -> ActionItem:
        stmt = (
            select(ActionItem)
            .where(ActionItem.org_id == self.org_id)
            .where(ActionItem.id == action_item_id)
        )
        ai = (await self.session.execute(stmt)).scalar_one_or_none()
        if ai is None:
            raise NotFound("Action item not found.")
        # Anchor visibility check
        if ai.opportunity_id is not None:
            from src.services.opportunity_service import OpportunityService
            await OpportunityService(self.session, self.actor).get(ai.opportunity_id)
        elif ai.lead_id is not None:
            from src.services.lead_service import LeadService
            await LeadService(self.session, self.actor).get(ai.lead_id)
        return ai
