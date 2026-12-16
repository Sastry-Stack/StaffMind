"""AE ramp & recency — the composer behind the client's "StaffMind Dashboard Outline".

Talent Solutions only. COMPOSITION: every figure here is read from records
that already exist — meetings (activities), seats (requirement positions),
submittals and interviews (requirement role events), leads — scoped exactly
like the Staffing lists (`StaffingService._reqs_q` / `_leads_q`), so a number
on Today always equals the list its click opens. The rules (cohorts, verdict,
alerts) are `staffing_ramp_rules`; the money is `revenue_formulas`. This file
gathers and counts; it decides nothing on its own.

Who sees what:
  * Staffing Head and administrators — every Account Executive, the whole
    pipeline, every alert ("Team: everyone" or "my team" via reports-to).
  * An Account Executive (the `account_manager` role) — their OWN row, their
    own pipeline and their own alerts. Never a colleague's.
  * A recruiter — refused with a reason: this is AE performance, and the
    Today blocks are not offered to them.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from src.core.division import ACCOUNT_MANAGER, RECRUITER, STAFFING, STAFFING_MANAGER_ROLES
from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.account import Account
from src.models.activity_transcript import Activity, ActivityType
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus
from src.models.requirement import (
    Requirement,
    RequirementPosition,
    RequirementRole,
    RequirementRoleEvent,
    RoleAssignment,
    StaffingBenchmark,
)
from src.models.user import User, UserRole
from src.services import revenue_formulas as rf
from src.services import staffing_ramp_rules as ramp
from src.services import staffing_rules as srules
from src.services.base import TenantScopedService
from src.services.staffing_service import STAFFING_WRITE_ROLES, StaffingService

_OPEN_LEAD = (
    LeadStatus.NEW,
    LeadStatus.ATTEMPTING_CONTACT,
    LeadStatus.ENGAGED,
    LeadStatus.QUALIFIED,
)
_HOURLY = rf.HOURLY_TYPES


def _f(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def _name(first: str | None, last: str | None) -> str:
    return " ".join(p for p in (first, last) if p) or "—"


def _day(v: datetime | date | None) -> date | None:
    if v is None:
        return None
    return v.astimezone(UTC).date() if isinstance(v, datetime) else v


def _days(a: date | None, today: date) -> int | None:
    return None if a is None else (today - a).days


#: The fixed next step for each alert. Fixed text, labelled a rule — not AI.
_STEP = {
    "role_aging": "Review the bill rate against the pay rate with the recruiting lead.",
    "feedback_stall": "Call the hiring manager for a decision.",
    "rolloff": "Ask the client for an extension or a new PO.",
}


class StaffingRampService(TenantScopedService):
    def __init__(self, session: Any, actor: Any) -> None:
        super().__init__(session, actor)
        self.st = StaffingService(session, actor)

    # ------------------------------------------------------------ guards

    def _assert_staffing(self) -> None:
        self.st._assert_staffing()

    @property
    def _is_manager(self) -> bool:
        return self.actor.role in STAFFING_MANAGER_ROLES

    def _assert_ramp_reader(self) -> None:
        """AE performance is for Account Executives (their own) and the
        Staffing Head (everyone). A recruiter carries roles, not a book."""
        self._assert_staffing()
        if self.actor.role == RECRUITER:
            raise PermissionDenied(
                "AE performance is for Account Executives and the Head of Operations.",
                details={"code": "ramp_not_for_recruiters"},
            )

    def _owner_filter(self) -> uuid.UUID | None:
        """The one owner whose records an Account Executive may see here;
        None = everyone in scope (managers)."""
        return None if self._is_manager else self.actor.user_id

    async def _today(self) -> tuple[date, int]:
        from src.services.org_settings_service import OrgSettingsService

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        return datetime.now(UTC).date(), int(settings.fiscal_year_start_month or 1)

    # ------------------------------------------------------------ benchmarks

    async def _benchmark_row(self) -> StaffingBenchmark | None:
        return (
            await self.session.execute(
                select(StaffingBenchmark).where(StaffingBenchmark.org_id == self.org_id)
            )
        ).scalar_one_or_none()

    async def config(self) -> dict[str, Any]:
        row = await self._benchmark_row()
        try:
            return ramp.normalize_benchmarks(row.config if row else None)
        except ramp.BenchmarkError:
            # A stored config this code can no longer read must not take the
            # dashboard down; the defaults stand in and the editor shows them.
            return ramp.normalize_benchmarks(None)

    async def benchmarks(self) -> dict[str, Any]:
        self._assert_staffing()
        row = await self._benchmark_row()
        names = await self.st._user_names({row.updated_by_user_id} if row else set())
        return {
            "config": await self.config(),
            "defaults": ramp.normalize_benchmarks(None),
            "is_default": row is None,
            "updated_at": row.updated_at if row else None,
            "updated_by_name": names.get(row.updated_by_user_id) if row else None,
            "cohorts": [{"key": k, "label": label} for k, label, _lo, _hi in ramp.COHORTS],
            "can_edit": self._is_manager,
        }

    async def save_benchmarks(self, config: dict[str, Any]) -> dict[str, Any]:
        self._assert_staffing()
        if not self._is_manager:
            raise PermissionDenied(
                "Only the Head of Operations or an administrator can change the benchmarks.",
                details={"code": "benchmarks_manager_only"},
            )
        try:
            clean = ramp.normalize_benchmarks(config)
        except ramp.BenchmarkError as e:
            raise Validation(str(e), details={"field": e.field}) from None
        row = await self._benchmark_row()
        previous = await self.config()
        if row is None:
            row = StaffingBenchmark(org_id=self.org_id, config=clean, updated_by_user_id=self.actor.user_id)
            self.session.add(row)
        else:
            row.config = clean
            row.updated_by_user_id = self.actor.user_id
        await self.session.flush()
        await self.write_audit(
            action="staffing.benchmarks_changed",
            entity_type="staffing_benchmarks",
            entity_id=row.id,
            context={"previous": previous, "new": clean},
        )
        await self.session.refresh(row)
        return await self.benchmarks()

    # ------------------------------------------------------------ submittals & interviews

    async def _role_of(self, req: Requirement, role_id: uuid.UUID) -> RequirementRole:
        return await self.st._get_role(req, role_id)

    async def _assert_may_log(self, req: Requirement, role_id: uuid.UUID) -> None:
        """The requirement's owner, the Head of Operations, or a recruiter
        assigned to THIS role — the person who sent the profiles."""
        self._assert_staffing()
        self.require_role(*STAFFING_WRITE_ROLES)
        if self._is_manager or req.owner_user_id == self.actor.user_id:
            return
        assigned = (
            await self.session.execute(
                select(func.count(RoleAssignment.id))
                .where(RoleAssignment.org_id == self.org_id)
                .where(RoleAssignment.role_id == role_id)
                .where(RoleAssignment.user_id == self.actor.user_id)
            )
        ).scalar_one()
        if not assigned:
            raise PermissionDenied(
                "Only the opportunity's owner, a recruiter on this requirement, or the Head of "
                "Operations can log submittals and interviews.",
                details={"code": "events_owner_or_team"},
            )

    def _event_row(self, e: RequirementRoleEvent, names: dict[uuid.UUID, str]) -> dict[str, Any]:
        return {
            "id": e.id,
            "role_id": e.role_id,
            "kind": e.kind,
            "kind_label": ramp.EVENT_KINDS.get(e.kind, e.kind),
            "occurred_on": e.occurred_on,
            "candidates": e.candidates,
            "interview_round": e.interview_round,
            "interview_round_label": ramp.ROUNDS.get(e.interview_round or "", None),
            "note": e.note,
            "position_id": e.position_id,
            "progress_label": ramp.progress_label(e.kind, e.interview_round),
            "logged_by_user_id": e.logged_by_user_id,
            "logged_by_name": names.get(e.logged_by_user_id),
            "created_at": e.created_at,
        }

    async def role_events(self, req_id: uuid.UUID) -> list[dict[str, Any]]:
        """Every submittal and interview on a requirement, newest first."""
        self._assert_staffing()
        req = await self.st._get_req(req_id)
        rows = (
            (
                await self.session.execute(
                    select(RequirementRoleEvent)
                    .where(RequirementRoleEvent.org_id == self.org_id)
                    .where(RequirementRoleEvent.requirement_id == req.id)
                    .order_by(RequirementRoleEvent.occurred_on.desc(), RequirementRoleEvent.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        names = await self.st._user_names({e.logged_by_user_id for e in rows})
        return [self._event_row(e, names) for e in rows]

    async def log_event(
        self,
        req_id: uuid.UUID,
        role_id: uuid.UUID,
        *,
        kind: str,
        occurred_on: date,
        candidates: int,
        interview_round: str | None = None,
        note: str | None = None,
        position_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        req = await self.st._get_req(req_id)
        role = await self._role_of(req, role_id)
        await self._assert_may_log(req, role.id)
        if position_id is not None:
            # The seat must be THIS role's, and still open: a won or lost seat
            # has no interview left to have (reopen it first).
            pos = (
                await self.session.execute(
                    select(RequirementPosition)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.requirement_id == req.id)
                    .where(RequirementPosition.role_id == role.id)
                    .where(RequirementPosition.id == position_id)
                )
            ).scalar_one_or_none()
            if pos is None:
                raise NotFound("That position is not on this requirement.")
            if pos.outcome != "open":
                raise Conflict(
                    f"{await self.st._position_label(pos)} is already {pos.outcome}. Reopen it to log more.",
                    details={"code": "position_decided", "field": "position_id"},
                )
        if kind not in ramp.EVENT_KINDS:
            raise Validation("Choose sourcing, submitted, interview or offer.", details={"field": "kind"})
        if kind in ("sourcing", "offer") and position_id is None:
            raise Validation("Sourcing and Offer are steps of one position - pick the position.",
                             details={"field": "position_id"})
        if not isinstance(candidates, int) or candidates < 1 or candidates > ramp.MAX_CANDIDATES:
            raise Validation(
                f"Candidates must be between 1 and {ramp.MAX_CANDIDATES}.", details={"field": "candidates"}
            )
        today = datetime.now(UTC).date()
        # Something that already happened cannot be dated tomorrow; a
        # SCHEDULED interview is the one event that may sit in the future.
        if kind != "interview_scheduled" and occurred_on > today:
            raise Validation("That date is in the future.", details={"field": "occurred_on"})
        rnd = (interview_round or None) if kind in ramp.INTERVIEW_KINDS else None
        if rnd is not None and rnd not in ramp.ROUNDS:
            raise Validation("Choose the first, second or third round.", details={"field": "interview_round"})
        ev = RequirementRoleEvent(
            org_id=self.org_id,
            requirement_id=req.id,
            role_id=role.id,
            kind=kind,
            occurred_on=occurred_on,
            candidates=candidates,
            interview_round=rnd,
            note=(note or "").strip() or None,
            logged_by_user_id=self.actor.user_id,
            position_id=position_id,
        )
        self.session.add(ev)
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_event_logged",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "event_id": str(ev.id),
                "role_id": str(role.id),
                "kind": kind,
                "occurred_on": occurred_on.isoformat(),
                "candidates": candidates,
                "position_id": str(position_id) if position_id else None,
            },
        )
        if position_id is not None:
            # A position's step: the role shows where its open positions ARE
            # now - forward or back (`role_stage_from_positions`). Forward-only
            # left a role at Offer after its one offered position was put back
            # to Interview.
            await self._sync_role_stage(req, role, reason=kind)
        else:
            # A role-level entry names no position, so it can only bring the
            # role forward - the same rule a won seat uses (`stage_after_won`).
            target = ramp.STAGE_FOR_KIND[kind]
            order = list(srules.REQUIREMENT_STAGES)
            current = role.stage if role.stage in order else "open"
            if role.status == "open" and order.index(current) < order.index(target):
                await self._set_role_stage(req, role, target, reason=kind)
        return await self.st.get_requirement(req.id)

    async def delete_event(self, req_id: uuid.UUID, event_id: uuid.UUID) -> dict[str, Any]:
        """Remove a mistaken entry. Whoever logged it, the owner or the Head of
        Operations. The audit row keeps what it said."""
        req = await self.st._get_req(req_id)
        ev = (
            await self.session.execute(
                select(RequirementRoleEvent)
                .where(RequirementRoleEvent.org_id == self.org_id)
                .where(RequirementRoleEvent.requirement_id == req.id)
                .where(RequirementRoleEvent.id == event_id)
            )
        ).scalar_one_or_none()
        if ev is None:
            raise NotFound("Entry not found.")
        if ev.logged_by_user_id != self.actor.user_id:
            await self._assert_may_log(req, ev.role_id)
            if not (self._is_manager or req.owner_user_id == self.actor.user_id):
                raise PermissionDenied(
                    "Only whoever logged this, the opportunity's owner or the Head of "
                    "Operations can remove it.",
                    details={"code": "events_delete_refused"},
                )
        else:
            self._assert_staffing()
            self.require_role(*STAFFING_WRITE_ROLES)
        ctx = {
            "event_id": str(ev.id),
            "role_id": str(ev.role_id),
            "kind": ev.kind,
            "occurred_on": ev.occurred_on.isoformat(),
            "candidates": ev.candidates,
        }
        await self.write_audit(
            action="staffing.role_event_removed", entity_type="requirements", entity_id=req.id, context=ctx
        )
        removed_position, removed_role = ev.position_id, ev.role_id
        await self.session.delete(ev)
        await self.session.flush()
        if removed_position is not None:
            # Removing a position's step can move where that position is, so
            # the role's stage is read again from its positions.
            await self._sync_role_stage(req, await self._role_of(req, removed_role), reason="step_removed")
        return await self.st.get_requirement(req.id)

    async def _set_role_stage(self, req: Requirement, role: RequirementRole, to: str, *, reason: str) -> None:
        prior = role.stage if role.stage in srules.REQUIREMENT_STAGES else "open"
        role.stage = to
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_stage_changed",
            entity_type="requirements",
            entity_id=req.id,
            context={"role_id": str(role.id), "from": prior, "to": to, "reason": reason},
        )
        await self.st._refresh_status(req)

    async def _sync_role_stage(self, req: Requirement, role: RequirementRole, *, reason: str) -> None:
        """Set the role's stage to the furthest step any OPEN position is at
        now (each position's latest step: by date, then by entry - the same
        order the Positions table reads)."""
        if role.status != "open":
            return
        open_ids = (
            (
                await self.session.execute(
                    select(RequirementPosition.id)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.role_id == role.id)
                    .where(RequirementPosition.outcome == "open")
                )
            )
            .scalars()
            .all()
        )
        if not open_ids:
            return
        events = (
            await self.session.execute(
                select(RequirementRoleEvent.position_id, RequirementRoleEvent.kind)
                .where(RequirementRoleEvent.org_id == self.org_id)
                .where(RequirementRoleEvent.position_id.in_(open_ids))
                .order_by(RequirementRoleEvent.occurred_on.desc(), RequirementRoleEvent.created_at.desc())
            )
        ).all()
        latest: dict[uuid.UUID, str] = {}
        for pid, kind in events:
            latest.setdefault(pid, kind)
        to = ramp.role_stage_from_positions([latest.get(pid) for pid in open_ids])
        if to is not None and to != role.stage:
            await self._set_role_stage(req, role, to, reason=reason)

    async def role_event_summary(self, req_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any]]:
        """role_id → submittals, interviews, last dates. For the role card."""
        rows = (
            await self.session.execute(
                select(
                    RequirementRoleEvent.role_id,
                    RequirementRoleEvent.kind,
                    func.sum(RequirementRoleEvent.candidates),
                    func.count(RequirementRoleEvent.id),
                    func.max(RequirementRoleEvent.occurred_on),
                )
                .where(RequirementRoleEvent.org_id == self.org_id)
                .where(RequirementRoleEvent.requirement_id == req_id)
                .group_by(RequirementRoleEvent.role_id, RequirementRoleEvent.kind)
            )
        ).all()
        out: dict[uuid.UUID, dict[str, Any]] = {}
        for rid, kind, cand, n, last in rows:
            d = out.setdefault(
                rid,
                {
                    "submittals": 0,
                    "interviews": 0,
                    "interviews_scheduled": 0,
                    "last_submittal_on": None,
                    "last_interview_on": None,
                },
            )
            if kind == "submittal":
                d["submittals"] += int(cand or 0)
                d["last_submittal_on"] = last
            elif kind == "interview_completed":
                d["interviews"] += int(n or 0)
                d["last_interview_on"] = last
            else:
                d["interviews_scheduled"] += int(n or 0)
        return out

    # ------------------------------------------------------------ meeting source

    async def _agreement_state(self, account_id: uuid.UUID) -> str | None:
        row = (
            await self.session.execute(
                select(Account.agreement_status, Account.agreement_end_date)
                .where(Account.org_id == self.org_id)
                .where(Account.id == account_id)
            )
        ).first()
        if row is None:
            return None
        return srules.agreement_state(row[0], row[1], datetime.now(UTC).date())

    async def _prior_requirements(self, account_id: uuid.UUID, before: datetime | None) -> int:
        stmt = (
            select(func.count(Requirement.id))
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.account_id == account_id)
            .where(Requirement.is_deleted.is_(False))
        )
        if before is not None:
            stmt = stmt.where(Requirement.created_at < before)
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def suggest_meeting_source(
        self,
        *,
        account_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        requirement_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """The meeting source for a meeting about to be logged, and why.
        Since 2026-12-10 this IS the source the server stores for every
        Talent Solutions meeting (ActivityService._meeting_fields); only a Head
        of Operations or an administrator may override it."""
        self._assert_staffing()
        acct = account_id
        before: datetime | None = None
        if lead_id is not None:
            lead = await self.st._get_lead(lead_id)
            acct = acct or lead.account_id
            before = lead.created_at
            contact_id = contact_id or lead.hiring_manager_contact_id
        if requirement_id is not None:
            rq = await self.st._get_req(requirement_id)
            acct = acct or rq.account_id
            contact_id = contact_id or rq.hiring_manager_contact_id
        if contact_id is not None and acct is None:
            ct = (
                await self.session.execute(
                    select(Contact.account_id).where(Contact.org_id == self.org_id).where(Contact.id == contact_id)
                )
            ).scalar_one_or_none()
            acct = ct
        if acct is None:
            return {"source": ramp.NET_NEW_SOURCE, "label": ramp.MEETING_SOURCES[ramp.NET_NEW_SOURCE], "why": "No account yet."}
        await self.assert_account_visible(acct)
        state = await self._agreement_state(acct)
        market = ramp.lead_market(state, await self._prior_requirements(acct, before))
        # Without a person there is no "first meeting with them" to detect, so
        # the honest default inside an MSA is a check-in — the AE switches to
        # "new manager" when they met someone new.
        first = False
        if contact_id is not None:
            met = (
                await self.session.execute(
                    select(func.count(Activity.id))
                    .where(Activity.org_id == self.org_id)
                    .where(Activity.contact_id == contact_id)
                    .where(Activity.activity_type == ActivityType.MEETING)
                )
            ).scalar_one()
            first = not met
        source = ramp.suggest_meeting_source(market, first)
        if source == ramp.NET_NEW_SOURCE:
            why = "This account has no MSA with us."
        elif source == "msa_new_manager":
            why = "MSA in place, and this is the first meeting with this person."
        elif contact_id is None:
            why = "MSA in place and no contact named, so it counts as a check-in. Pick the contact if you met someone new."
        else:
            why = "MSA in place, and you have met this person before."
        return {"source": source, "label": ramp.MEETING_SOURCES[source], "why": why}

    # ------------------------------------------------------------ the shared gather

    async def _role_rows(self, owner: uuid.UUID | None, staffing_type: str | None = None) -> list[dict[str, Any]]:
        """Every role in scope with its requirement's owner and account, its
        rates and its seat counts. One query; scoped like the Requirements list."""
        cols = (
            Requirement.id,
            Requirement.short_id,
            Requirement.title,
            Requirement.owner_user_id,
            Requirement.account_id,
            RequirementRole.id,
            RequirementRole.title,
            RequirementRole.staffing_type,
            RequirementRole.stage,
            RequirementRole.status,
            RequirementRole.created_at,
            RequirementRole.duration_months,
            RequirementRole.bill_rate,
            RequirementRole.pay_rate,
            RequirementRole.vms_fee_pct,
            RequirementRole.salary,
            RequirementRole.fee_pct,
            RequirementRole.project_value,
            RequirementRole.project_cost,
        )
        stmt = (await self.st._reqs_q(*cols)).join(
            RequirementRole,
            (RequirementRole.requirement_id == Requirement.id) & (RequirementRole.org_id == self.org_id),
        )
        if owner is not None:
            stmt = stmt.where(Requirement.owner_user_id == owner)
        if staffing_type:
            stmt = stmt.where(RequirementRole.staffing_type == staffing_type)
        rows = (await self.session.execute(stmt)).all()
        keys = (
            "req_id short_id req_title owner_user_id account_id role_id role_title staffing_type stage "
            "status role_created_at duration_months bill_rate pay_rate vms_fee_pct salary fee_pct "
            "project_value project_cost"
        ).split()
        return [dict(zip(keys, r, strict=True)) for r in rows]

    async def _seats(self, role_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
        if not role_ids:
            return []
        rows = (
            await self.session.execute(
                select(
                    RequirementPosition.role_id,
                    RequirementPosition.outcome,
                    RequirementPosition.decided_at,
                    RequirementPosition.start_date,
                    RequirementPosition.end_date,
                    RequirementPosition.loss_reason,
                    RequirementPosition.id,
                )
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.role_id.in_(role_ids))
            )
        ).all()
        return [
            {"role_id": r[0], "outcome": r[1], "decided_on": _day(r[2]), "start_date": r[3], "end_date": r[4],
             "loss_reason": r[5], "id": r[6]}
            for r in rows
        ]

    async def _events(self, role_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
        if not role_ids:
            return []
        rows = (
            await self.session.execute(
                select(
                    RequirementRoleEvent.role_id,
                    RequirementRoleEvent.kind,
                    RequirementRoleEvent.occurred_on,
                    RequirementRoleEvent.candidates,
                    RequirementRoleEvent.position_id,
                )
                .where(RequirementRoleEvent.org_id == self.org_id)
                .where(RequirementRoleEvent.role_id.in_(role_ids))
            )
        ).all()
        return [
            {"role_id": r[0], "kind": r[1], "on": r[2], "candidates": int(r[3]), "position_id": r[4]}
            for r in rows
        ]

    @staticmethod
    def _per_week(role: dict[str, Any]) -> Decimal | None:
        return rf.staffing_profit_per_week(role["staffing_type"], role["bill_rate"], role["pay_rate"], role["vms_fee_pct"])

    @staticmethod
    def _fee(role: dict[str, Any]) -> Decimal | None:
        return rf.staffing_hiring_fee(role["salary"], role["fee_pct"]) if role["staffing_type"] == "full_time" else None

    @staticmethod
    def _sow(role: dict[str, Any]) -> Decimal | None:
        return (
            rf.staffing_project_profit(role["project_value"], role["project_cost"])
            if role["staffing_type"] == "sow_package"
            else None
        )

    @staticmethod
    def _working(seat: dict[str, Any], today: date) -> bool:
        """A won seat whose person is working today."""
        if seat["outcome"] != "won" or seat["start_date"] is None or seat["start_date"] > today:
            return False
        return seat["end_date"] is None or seat["end_date"] >= today

    # ------------------------------------------------------------ account placements

    async def account_placements(self, account_id: uuid.UUID) -> dict[str, Any]:
        """The account page's new figures: last interview, last deal, people
        working and their weekly GP, roll-offs, Full-Time and SOW money."""
        self._assert_staffing()
        await self.assert_account_visible(account_id)
        today, sm = await self._today()
        cfg = await self.config()
        qtd = ramp.period_start(today, "qtd", sm)
        roles = [r for r in await self._role_rows(None) if r["account_id"] == account_id]
        by_role = {r["role_id"]: r for r in roles}
        seats = await self._seats(list(by_role))
        events = await self._events(list(by_role))
        last_iv = max((e["on"] for e in events if e["kind"] == "interview_completed" and e["on"] <= today), default=None)
        won = [s for s in seats if s["outcome"] == "won"]
        last_deal = max((s["decided_on"] for s in won if s["decided_on"]), default=None)
        working = [s for s in won if self._working(s, today) and by_role[s["role_id"]]["staffing_type"] in _HOURLY]
        weekly = sum((self._per_week(by_role[s["role_id"]]) or Decimal(0)) for s in working)
        limit = cfg["alerts"]["rolloff_days"]
        roll = [
            s for s in won
            if by_role[s["role_id"]]["staffing_type"] != "full_time"
            and ramp.rolloff_days(s["end_date"], today, limit) is not None
        ]
        roll_weekly = sum((self._per_week(by_role[s["role_id"]]) or Decimal(0)) for s in roll)
        ft = [s for s in won if by_role[s["role_id"]]["staffing_type"] == "full_time" and s["decided_on"] and s["decided_on"] >= qtd]
        ft_fees = sum((self._fee(by_role[s["role_id"]]) or Decimal(0)) for s in ft)
        sow_roles: dict[uuid.UUID, date | None] = {}
        for s in won:
            role = by_role[s["role_id"]]
            if role["staffing_type"] == "sow_package" and self._working(s, today):
                sow_roles[role["role_id"]] = max(filter(None, [sow_roles.get(role["role_id"]), s["end_date"]]), default=None)
        sow_profit = sum((self._sow(by_role[rid]) or Decimal(0)) for rid in sow_roles)
        return {
            "last_interview_on": last_iv,
            "days_since_interview": _days(last_iv, today),
            "last_deal_on": last_deal,
            "days_since_deal": _days(last_deal, today),
            "consultants_working": len(working),
            "weekly_gp": _f(Decimal(weekly)),
            "rolloffs": len(roll),
            "rolloff_weekly_gp": _f(Decimal(roll_weekly)),
            "rolloff_first_end": min((s["end_date"] for s in roll), default=None),
            "rolloff_window_days": limit,
            "fulltime_placements_qtd": len(ft),
            "fulltime_fees_qtd": _f(Decimal(ft_fees)),
            "sow_running": len(sow_roles),
            "sow_profit_running": _f(Decimal(sow_profit)),
            "sow_last_end": max((d for d in sow_roles.values() if d), default=None),
            "quarter_start": qtd,
        }

    # ------------------------------------------------------------ the scorecard

    async def _aes(self, team: str) -> list[Any]:
        stmt = (
            select(User.id, User.first_name, User.last_name, User.hire_date, User.reports_to_user_id)
            .where(User.org_id == self.org_id)
            .where(User.is_active.is_(True))
            .where(User.division == STAFFING)
            .where(User.role == UserRole(ACCOUNT_MANAGER))
        )
        if not self._is_manager:
            stmt = stmt.where(User.id == self.actor.user_id)
        elif team == "mine":
            stmt = stmt.where(User.reports_to_user_id == self.actor.user_id)
        return list((await self.session.execute(stmt.order_by(User.first_name, User.last_name))).all())

    async def _meetings(self, ids: list[uuid.UUID], since: datetime, now: datetime) -> list[Any]:
        if not ids:
            return []
        return list(
            (
                await self.session.execute(
                    select(Activity.owner_user_id, Activity.occurred_at, Activity.meeting_source)
                    .where(Activity.org_id == self.org_id)
                    .where(Activity.activity_type == ActivityType.MEETING)
                    .where(Activity.owner_user_id.in_(ids))
                    .where(Activity.occurred_at >= since)
                    .where(Activity.occurred_at <= now)
                )
            ).all()
        )

    async def _last_meeting(self, ids: list[uuid.UUID], now: datetime, net_new: bool) -> dict[uuid.UUID, date]:
        if not ids:
            return {}
        stmt = (
            select(Activity.owner_user_id, func.max(Activity.occurred_at))
            .where(Activity.org_id == self.org_id)
            .where(Activity.activity_type == ActivityType.MEETING)
            .where(Activity.owner_user_id.in_(ids))
            .where(Activity.occurred_at <= now)
            .group_by(Activity.owner_user_id)
        )
        if net_new:
            stmt = stmt.where(Activity.meeting_source == ramp.NET_NEW_SOURCE)
        return {r[0]: _day(r[1]) for r in (await self.session.execute(stmt)).all()}

    async def _ae_facts(self, team: str = "all", staffing_type: str | None = None) -> dict[str, Any]:
        """Everything the scorecard and the quiet alert need, per AE."""
        today, sm = await self._today()
        cfg = await self.config()
        aes = await self._aes(team)
        ids = [a[0] for a in aes]
        now = datetime.now(UTC)
        q_start = ramp.period_start(today, "qtd", sm)
        earliest = min(q_start, today - timedelta(days=30), ramp.period_start(today, "week", sm))
        since = datetime(earliest.year, earliest.month, earliest.day, tzinfo=UTC)
        meetings = await self._meetings(ids, since, now)
        last_nn = await self._last_meeting(ids, now, net_new=True)
        roles = [r for r in await self._role_rows(None, staffing_type) if r["owner_user_id"] in set(ids)]
        by_role = {r["role_id"]: r for r in roles}
        seats = await self._seats(list(by_role))
        events = await self._events(list(by_role))
        return {
            "today": today,
            "sm": sm,
            "cfg": cfg,
            "aes": aes,
            "meetings": meetings,
            "last_nn": last_nn,
            "by_role": by_role,
            "seats": seats,
            "events": events,
        }

    def _ae_row(self, ae: Any, f: dict[str, Any], period: str) -> dict[str, Any]:
        today, sm, cfg = f["today"], f["sm"], f["cfg"]
        uid, first, last, hire, reports_to = ae
        p_start = ramp.period_start(today, period, sm)
        wk_start = today - timedelta(days=6)
        m30 = today - timedelta(days=29)
        mine = [m for m in f["meetings"] if m[0] == uid]
        in_period = [m for m in mine if _day(m[1]) >= p_start]
        role_ids = {rid for rid, r in f["by_role"].items() if r["owner_user_id"] == uid}
        ivs = [e for e in f["events"] if e["role_id"] in role_ids and e["kind"] == "interview_completed" and e["on"] <= today]
        won = [s for s in f["seats"] if s["role_id"] in role_ids and s["outcome"] == "won"]
        last_iv = max((e["on"] for e in ivs), default=None)
        last_deal = max((s["decided_on"] for s in won if s["decided_on"]), default=None)
        weekly = sum(
            (self._per_week(f["by_role"][s["role_id"]]) or Decimal(0))
            for s in won
            if self._working(s, today) and f["by_role"][s["role_id"]]["staffing_type"] in _HOURLY
        )
        q_start = ramp.period_start(today, "qtd", sm)
        fees = sum(
            (self._fee(f["by_role"][s["role_id"]]) or Decimal(0))
            for s in won
            if f["by_role"][s["role_id"]]["staffing_type"] == "full_time" and s["decided_on"] and s["decided_on"] >= q_start
        )
        tenure = ramp.tenure_days(hire, today)
        metrics = ramp.AeMetrics(
            tenure=tenure,
            net_new_last_7=sum(1 for m in mine if m[2] == ramp.NET_NEW_SOURCE and _day(m[1]) >= wk_start),
            interviews_last_30=sum(1 for e in ivs if e["on"] >= m30),
            deals_last_30=sum(1 for s in won if s["decided_on"] and s["decided_on"] >= m30),
            days_since_net_new=_days(f["last_nn"].get(uid), today),
            days_since_interview=_days(last_iv, today),
            days_since_deal=_days(last_deal, today),
        )
        v = ramp.verdict(metrics, cfg)
        # Week, MTD and QTD side by side — the client's table reads them as
        # pairs ("Net-new meetings Wk / MTD", "Deals won MTD / QTD").
        starts = {p: ramp.period_start(today, p, sm) for p in ramp.PERIODS}

        def per_period(dates: list[date]) -> dict[str, int]:
            return {p: sum(1 for d in dates if d >= s) for p, s in starts.items()}

        counts = {
            "net_new_meetings": per_period([_day(m[1]) for m in mine if m[2] == ramp.NET_NEW_SOURCE]),
            "meetings": per_period([_day(m[1]) for m in mine]),
            "interviews": per_period([e["on"] for e in ivs]),
            "deals_won": per_period([s["decided_on"] for s in won if s["decided_on"]]),
        }
        return {
            "user_id": uid,
            "counts": counts,
            "name": _name(first, last),
            "hire_date": hire,
            "reports_to_user_id": reports_to,
            "tenure_days": tenure,
            "cohort": v["cohort"],
            "cohort_label": ramp.COHORT_LABELS.get(v["cohort"] or "", None),
            "net_new_meetings": sum(1 for m in in_period if m[2] == ramp.NET_NEW_SOURCE),
            "meetings": len(in_period),
            "interviews": sum(1 for e in ivs if e["on"] >= p_start),
            "last_interview_on": last_iv,
            "days_since_interview": metrics.days_since_interview,
            "deals_won": sum(1 for s in won if s["decided_on"] and s["decided_on"] >= p_start),
            "last_deal_on": last_deal,
            "days_since_deal": metrics.days_since_deal,
            "days_since_net_new": metrics.days_since_net_new,
            "weekly_gp_run_rate": _f(Decimal(weekly)),
            "hiring_fees_qtd": _f(Decimal(fees)),
            "status": v["status"],
            "misses": v["misses"],
            "flags": v["flags"],
        }

    async def scorecard(self, *, period: str = "week", team: str = "all", staffing_type: str | None = None) -> dict[str, Any]:
        self._assert_ramp_reader()
        if period not in ramp.PERIODS:
            raise Validation("Period must be week, mtd or qtd.", details={"field": "period"})
        if team not in ("all", "mine"):
            raise Validation("Team must be all or mine.", details={"field": "team"})
        if staffing_type and staffing_type not in srules.STAFFING_TYPES:
            raise Validation("Unknown opportunity type.", details={"field": "staffing_type"})
        f = await self._ae_facts(team, staffing_type)
        rows = [self._ae_row(ae, f, period) for ae in f["aes"]]
        today, sm = f["today"], f["sm"]
        wk = ramp.period_start(today, "week", sm)
        q_start = ramp.period_start(today, "qtd", sm)
        return {
            # The client's "Reporting Period" line: week · MTD · QTD, the QTD
            # by the org's FISCAL quarter.
            "reporting": {
                "week_start": wk,
                "week_end": wk + timedelta(days=6),
                "month_start": ramp.period_start(today, "mtd", sm),
                "quarter_start": q_start,
                "quarter_label": ramp.fiscal_quarter_label(today, sm),
                "today": today,
            },
            "period": period,
            "period_start": ramp.period_start(f["today"], period, f["sm"]),
            "quarter_start": ramp.period_start(f["today"], "qtd", f["sm"]),
            "team": team if self._is_manager else "self",
            "staffing_type": staffing_type,
            "can_see_team": self._is_manager,
            "rows": rows,
            "source": "rule",
        }

    # ------------------------------------------------------------ pipeline by stage

    async def pipeline(self, *, staffing_type: str | None = None, period: str = "week") -> dict[str, Any]:
        self._assert_ramp_reader()
        if staffing_type and staffing_type not in srules.STAFFING_TYPES:
            raise Validation("Unknown opportunity type.", details={"field": "staffing_type"})
        if period not in ramp.TARGET_PERIODS:
            raise Validation("Period must be week, month or quarter.", details={"field": "period"})
        today, sm = await self._today()
        cfg = await self.config()
        owner = self._owner_filter()
        acc: dict[str, dict[str, Any]] = {
            k: {"seats": 0, "weekly_gp": Decimal(0), "fees": Decimal(0), "sow": Decimal(0), "days": [], "lead_ids": [], "role_ids": []}
            for k, _ in ramp.PIPELINE_ROWS
        }
        # --- open leads: their ESTIMATES (an upcoming need is a lead)
        lstmt = (await self.st._leads_q(
            Lead.id, Lead.staffing_type, Lead.estimated_positions, Lead.created_at,
            Lead.est_bill_rate, Lead.est_pay_rate, Lead.est_salary, Lead.est_fee_pct,
            Lead.est_project_value, Lead.est_project_cost,
        )).where(Lead.status.in_(_OPEN_LEAD))
        if owner is not None:
            lstmt = lstmt.where(Lead.owner_user_id == owner)
        if staffing_type:
            lstmt = lstmt.where(Lead.staffing_type == staffing_type)
        for lid, ltype, npos, created, bill, pay, sal, fee, val, cost in (await self.session.execute(lstmt)).all():
            n = int(npos or 1)
            a = acc["leads"]
            a["seats"] += n
            a["lead_ids"].append(lid)
            a["days"].append((today - _day(created)).days)
            pw = rf.staffing_profit_per_week(ltype, bill, pay)
            if pw is not None:
                a["weekly_gp"] += pw * n
            if ltype == "full_time":
                hf = rf.staffing_hiring_fee(sal, fee)
                if hf is not None:
                    a["fees"] += hf * n
            if ltype == "sow_package":
                sp = rf.staffing_project_profit(val, cost)
                if sp is not None:
                    a["sow"] += sp
        # --- open roles, by stage
        every_role = {r["role_id"]: r for r in await self._role_rows(owner, staffing_type)}
        by_role = {rid: r for rid, r in every_role.items() if r["status"] == "open"}
        all_seats = await self._seats(list(every_role))
        open_n: dict[uuid.UUID, int] = defaultdict(int)
        total_n: dict[uuid.UUID, int] = defaultdict(int)
        for s in all_seats:
            total_n[s["role_id"]] += 1
            if s["outcome"] == "open":
                open_n[s["role_id"]] += 1
        # --- WON in the period: seats decided won since the period began,
        # each kind of money on its own (never added across kinds).
        p_start = ramp.period_start(today, ramp.TARGET_PERIOD_START[period], sm)
        won = {"weekly_gp": Decimal(0), "hiring_fees": Decimal(0), "sow_profit": Decimal(0)}
        won_seats = 0
        for s in all_seats:
            if s["outcome"] != "won" or not s["decided_on"] or not (p_start <= s["decided_on"] <= today):
                continue
            role = every_role[s["role_id"]]
            won_seats += 1
            won["weekly_gp"] += self._per_week(role) or Decimal(0)
            won["hiring_fees"] += self._fee(role) or Decimal(0)
            sp = self._sow(role)
            if sp is not None and total_n.get(s["role_id"]):
                won["sow_profit"] += sp / total_n[s["role_id"]]
        for line in await self._open_role_lines(by_role, open_n, total_n, today):
            a = acc[line["bucket"]]
            a["seats"] += line["open_positions"]
            a["role_ids"].append(line["role_id"])
            a["days"].append(line["days_in_stage"])
            a["weekly_gp"] += line["weekly_gp"] or Decimal(0)
            a["fees"] += line["hiring_fees"] or Decimal(0)
            a["sow"] += line["sow_profit"] or Decimal(0)
        rows = []
        tot = {"seats": 0, "weekly_gp": Decimal(0), "w_weekly_gp": Decimal(0), "fees": Decimal(0), "w_fees": Decimal(0), "sow": Decimal(0), "w_sow": Decimal(0)}
        for key, label in ramp.PIPELINE_ROWS:
            a = acc[key]
            pct = cfg["win_pct"][key]
            w_gp = rf.staffing_weighted(a["weekly_gp"], pct) or Decimal(0)
            w_fee = rf.staffing_weighted(a["fees"], pct) or Decimal(0)
            w_sow = rf.staffing_weighted(a["sow"], pct) or Decimal(0)
            rows.append({
                "key": key,
                "label": label,
                # What the row's Positions count opens: open leads, or the
                # requirements with an open role at these stages.
                "stages": [s for s, b in ramp.STAGE_BUCKETS.items() if b == key],
                "win_pct": pct,
                "seats": a["seats"],
                "weekly_gp": _f(a["weekly_gp"].quantize(Decimal("0.01"))),
                "weighted_weekly_gp": _f(w_gp),
                "hiring_fees": _f(a["fees"].quantize(Decimal("0.01"))),
                "weighted_hiring_fees": _f(w_fee),
                "sow_profit": _f(Decimal(a["sow"]).quantize(Decimal("0.01"))),
                "weighted_sow_profit": _f(w_sow),
                "avg_days_in_stage": round(sum(a["days"]) / len(a["days"])) if a["days"] else None,
                "count": len(a["lead_ids"]) + len(a["role_ids"]),
            })
            tot["seats"] += a["seats"]
            tot["weekly_gp"] += a["weekly_gp"]
            tot["w_weekly_gp"] += w_gp
            tot["fees"] += a["fees"]
            tot["w_fees"] += w_fee
            tot["sow"] += Decimal(a["sow"])
            tot["w_sow"] += w_sow
        projected = {"weekly_gp": tot["w_weekly_gp"], "hiring_fees": tot["w_fees"], "sow_profit": tot["w_sow"]}
        # The pipeline has no close dates, so a WEEK or a MONTH is measured by
        # what was won in it (the whole open pipeline against one month's
        # slice of the target would overstate it, as it did for a week); only
        # the quarter counts the projected pipeline as well.
        counts_projected = period == "quarter"
        targets = []
        for key, label, tkey, basis in ramp.TARGET_MEASURES:
            t = rf.staffing_target_for_period(cfg["targets"][tkey], basis, period)
            prog = rf.staffing_target_progress(t, won[key], projected[key] if counts_projected else 0)
            targets.append({
                "key": key,
                "label": label,
                "target": _f(t),
                "target_set": t is not None and t > 0,
                "target_basis": basis,
                "won": _f(won[key].quantize(Decimal("0.01"))),
                "projected": _f(projected[key]),
                "counts_projected": counts_projected,
                "covered": _f(prog["covered"]),
                "gap": _f(prog["gap"]),
                "pct": prog["pct"],
                "won_pct": prog["won_pct"],
            })
        return {
            "period": period,
            "period_start": p_start,
            "today": today,
            "won_seats": won_seats,
            "targets": targets,
            "staffing_type": staffing_type,
            "scope": "all" if owner is None else "self",
            "owner_user_id": owner,
            "rows": rows,
            "total": {
                "seats": tot["seats"],
                "weekly_gp": _f(tot["weekly_gp"].quantize(Decimal("0.01"))),
                "weighted_weekly_gp": _f(tot["w_weekly_gp"]),
                "hiring_fees": _f(tot["fees"].quantize(Decimal("0.01"))),
                "weighted_hiring_fees": _f(tot["w_fees"]),
                "sow_profit": _f(tot["sow"].quantize(Decimal("0.01"))),
                "weighted_sow_profit": _f(tot["w_sow"]),
            },
            "win_pct_source": "org_policy",
        }

    async def _open_role_lines(
        self,
        by_role: dict[uuid.UUID, dict[str, Any]],
        open_n: dict[uuid.UUID, int],
        total_n: dict[uuid.UUID, int],
        today: date,
    ) -> list[dict[str, Any]]:
        """ONE line per open role holding open seats: its pipeline row, its
        open seats and the money those seats would make. The pipeline's rows
        are the SUM of these lines and the funnel's drill LISTS them, so a
        bar and the rows its click opens can never disagree."""
        entered = await self._stage_entered(list(by_role))
        lines: list[dict[str, Any]] = []
        for rid, role in by_role.items():
            n = open_n.get(rid, 0)
            if n <= 0:
                continue
            pw, hf, sp = self._per_week(role), self._fee(role), self._sow(role)
            since = entered.get(rid) or _day(role["role_created_at"])
            lines.append({
                **role,
                "bucket": ramp.STAGE_BUCKETS.get(role["stage"], "released"),
                "open_positions": n,
                "total_positions": total_n.get(rid, 0),
                "days_in_stage": (today - since).days,
                "weekly_gp": pw * n if pw is not None else None,
                "hiring_fees": hf * n if hf is not None else None,
                "sow_profit": sp * n / total_n[rid] if sp is not None and total_n.get(rid) else None,
            })
        return lines

    async def pipeline_roles(
        self, *, stage: str, staffing_type: str | None = None, page: int = 1, page_size: int = 50
    ) -> dict[str, Any]:
        """The funnel's drill for an OPPORTUNITY stage: one row per role at
        that pipeline row, with ITS open positions (2026-12-09). The bar
        counts positions in roles, so the drill lists roles: opening the
        opportunities instead showed whole-opportunity figures - another
        role's stage and seats - and never added up to the bar. Same scope,
        same gather and same totals as `pipeline()`."""
        self._assert_ramp_reader()
        if stage not in ("released", "interviews", "offer"):
            raise Validation("Stage must be released, interviews or offer.", details={"field": "stage"})
        if staffing_type and staffing_type not in srules.STAFFING_TYPES:
            raise Validation("Unknown opportunity type.", details={"field": "staffing_type"})
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 200))
        today, _sm = await self._today()
        cfg = await self.config()
        owner = self._owner_filter()
        every_role = {r["role_id"]: r for r in await self._role_rows(owner, staffing_type)}
        by_role = {rid: r for rid, r in every_role.items() if r["status"] == "open"}
        open_n: dict[uuid.UUID, int] = defaultdict(int)
        total_n: dict[uuid.UUID, int] = defaultdict(int)
        for s in await self._seats(list(every_role)):
            total_n[s["role_id"]] += 1
            if s["outcome"] == "open":
                open_n[s["role_id"]] += 1
        lines = [x for x in await self._open_role_lines(by_role, open_n, total_n, today) if x["bucket"] == stage]
        lines.sort(key=lambda x: (-x["open_positions"], x["short_id"] or "", x["role_title"] or ""))
        pct = cfg["win_pct"][stage]

        def money(v: Decimal | None) -> tuple[float | None, float | None]:
            if v is None:
                return None, None
            return _f(Decimal(v).quantize(Decimal("0.01"))), _f(rf.staffing_weighted(v, pct))

        sums = {k: sum((x[k] or Decimal(0) for x in lines), Decimal(0)) for k in ("weekly_gp", "hiring_fees", "sow_profit")}
        chunk = lines[(page - 1) * page_size: page * page_size]
        owners = await self.st._user_names({x["owner_user_id"] for x in chunk if x["owner_user_id"]})
        acct_ids = {x["account_id"] for x in chunk if x["account_id"]}
        accounts = dict(
            (await self.session.execute(
                select(Account.id, Account.name)
                .where(Account.org_id == self.org_id)
                .where(Account.id.in_(acct_ids))
            )).all()
        ) if acct_ids else {}
        items = []
        for x in chunk:
            gp, gp_p = money(x["weekly_gp"])
            fee, fee_p = money(x["hiring_fees"])
            sow, sow_p = money(x["sow_profit"])
            items.append({
                "role_id": x["role_id"],
                "role_title": x["role_title"],
                "requirement_id": x["req_id"],
                "short_id": x["short_id"],
                "requirement_title": x["req_title"],
                "account_id": x["account_id"],
                "account_name": accounts.get(x["account_id"]),
                "owner_user_id": x["owner_user_id"],
                "owner_name": owners.get(x["owner_user_id"]),
                "staffing_type": x["staffing_type"],
                "staffing_type_short": srules.STAFFING_TYPE_SHORT.get(x["staffing_type"] or ""),
                "stage": x["stage"],
                "open_positions": x["open_positions"],
                "total_positions": x["total_positions"],
                "days_in_stage": x["days_in_stage"],
                "weekly_gp": gp, "projected_weekly_gp": gp_p,
                "hiring_fees": fee, "projected_hiring_fees": fee_p,
                "sow_profit": sow, "projected_sow_profit": sow_p,
            })
        label = dict(ramp.PIPELINE_ROWS)[stage]
        return {
            "stage": stage,
            "label": label,
            "stages": [s for s, b in ramp.STAGE_BUCKETS.items() if b == stage],
            "staffing_type": staffing_type,
            "scope": "all" if owner is None else "self",
            "items": items,
            "total": len(lines),
            "page": page,
            "page_size": page_size,
            # The same totals the pipeline row shows - the bar the user clicked.
            "totals": {
                "roles": len(lines),
                "open_positions": sum(x["open_positions"] for x in lines),
                "weekly_gp": _f(sums["weekly_gp"].quantize(Decimal("0.01"))),
                "projected_weekly_gp": _f(rf.staffing_weighted(sums["weekly_gp"], pct) or Decimal(0)),
                "hiring_fees": _f(sums["hiring_fees"].quantize(Decimal("0.01"))),
                "projected_hiring_fees": _f(rf.staffing_weighted(sums["hiring_fees"], pct) or Decimal(0)),
                "sow_profit": _f(Decimal(sums["sow_profit"]).quantize(Decimal("0.01"))),
                "projected_sow_profit": _f(rf.staffing_weighted(sums["sow_profit"], pct) or Decimal(0)),
            },
        }

    async def _stage_entered(self, role_ids: list[uuid.UUID]) -> dict[uuid.UUID, date]:
        """When each role entered its CURRENT stage — the latest stage change
        in the audit trail (nothing new is stored). No change ⇒ absent, and
        the caller counts from the role's creation."""
        if not role_ids:
            return {}
        ids = [str(r) for r in role_ids]
        rows = (
            await self.session.execute(
                select(AuditLog.context["role_id"].astext, AuditLog.created_at)
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.action == "staffing.role_stage_changed")
                .where(AuditLog.context["role_id"].astext.in_(ids))
            )
        ).all()
        out: dict[uuid.UUID, date] = {}
        for rid, at in rows:
            if not rid:
                continue
            d = _day(at)
            key = uuid.UUID(rid)
            if key not in out or d > out[key]:
                out[key] = d
        return out

    # ------------------------------------------------------------ attention queue

    async def attention(self, *, team: str = "all") -> dict[str, Any]:
        """Aging reqs, interview feedback, upcoming ends — each with the
        numbers that put it here and a fixed next step.

        `team` narrows a manager's queue to the Account Executives who report
        to them ("mine"); an Account Executive always gets their own items."""
        self._assert_ramp_reader()
        if team not in ("all", "mine"):
            raise Validation("Team must be all or mine.", details={"field": "team"})
        today, _sm = await self._today()
        cfg = await self.config()
        al = cfg["alerts"]
        owner = self._owner_filter()
        roles = await self._role_rows(owner)
        by_role = {r["role_id"]: r for r in roles}
        seats = await self._seats(list(by_role))
        events = await self._events(list(by_role))
        owners = await self.st._user_names({r["owner_user_id"] for r in roles})
        accounts = await self.st._account_names({r["account_id"] for r in roles})
        cohorts = await self._cohort_by_user({r["owner_user_id"] for r in roles}, today)
        subs: dict[uuid.UUID, int] = defaultdict(int)
        last_iv: dict[uuid.UUID, date] = {}
        iv_cands: dict[uuid.UUID, int] = {}
        for e in events:
            if e["kind"] == "submittal":
                subs[e["role_id"]] += e["candidates"]
            elif e["kind"] == "interview_completed" and e["on"] <= today:
                if e["role_id"] not in last_iv or e["on"] > last_iv[e["role_id"]]:
                    last_iv[e["role_id"]] = e["on"]
                    iv_cands[e["role_id"]] = e["candidates"]
        open_n: dict[uuid.UUID, int] = defaultdict(int)
        last_dec: dict[uuid.UUID, date] = {}
        # An OFFER is the client's decision (2026-12-10): after one, the role
        # is not waiting on feedback, so it counts like a decided seat here.
        for e in events:
            if e["kind"] == "offer" and e["on"] <= today and (e["role_id"] not in last_dec or e["on"] > last_dec[e["role_id"]]):
                last_dec[e["role_id"]] = e["on"]
        for s in seats:
            if s["outcome"] == "open":
                open_n[s["role_id"]] += 1
            elif s["decided_on"] and (s["role_id"] not in last_dec or s["decided_on"] > last_dec[s["role_id"]]):
                last_dec[s["role_id"]] = s["decided_on"]

        def base(role: dict[str, Any]) -> dict[str, Any]:
            return {
                "requirement_id": role["req_id"],
                "requirement_short_id": role["short_id"],
                "role_id": role["role_id"],
                "role_title": role["role_title"],
                "staffing_type": role["staffing_type"],
                "staffing_type_short": srules.STAFFING_TYPE_SHORT.get(role["staffing_type"], role["staffing_type"]),
                "account_id": role["account_id"],
                "account_name": accounts.get(role["account_id"]),
                "owner_user_id": role["owner_user_id"],
                "owner_name": owners.get(role["owner_user_id"]),
                "owner_cohort": cohorts.get(role["owner_user_id"]),
            }

        def money(role: dict[str, Any], n: int) -> dict[str, Any] | None:
            pw = self._per_week(role)
            if pw is not None:
                return {"amount": _f(pw * n), "unit": "week"}
            hf = self._fee(role)
            if hf is not None:
                return {"amount": _f(hf * n), "unit": "fee"}
            sp = self._sow(role)
            if sp is not None:
                return {"amount": _f(sp), "unit": "project"}
            return None

        # 2026-12-11: each alert names the POSITIONS it is about, so its link
        # can open the opportunity at that role and outline exactly those.
        open_ids: dict[uuid.UUID, list[str]] = defaultdict(list)
        for s in seats:
            if s["outcome"] == "open":
                open_ids[s["role_id"]].append(str(s["id"]))
        interviewed = {
            str(e["position_id"]) for e in events
            if e["kind"] in ("interview_completed", "interview_scheduled") and e.get("position_id")
        }

        items: list[dict[str, Any]] = []
        for rid, role in by_role.items():
            n_open = open_n.get(rid, 0)
            if role["status"] != "open" or n_open == 0:
                continue
            if ramp.STAGE_BUCKETS.get(role["stage"]) == "released":
                d = ramp.role_aging_days(_day(role["role_created_at"]), subs.get(rid, 0), today, al["role_aging_days"])
                if d is not None:
                    items.append({
                        **base(role), "kind": "role_aging", "label": "Req aging", "severity": "high",
                        "detail": "0 submittals", "days": d, "money": money(role, n_open), "step": _STEP["role_aging"],
                        # Every open position of the role is waiting on a submittal.
                        "position_ids": open_ids.get(rid, []),
                    })
            d = ramp.feedback_stall_days(last_iv.get(rid), last_dec.get(rid), n_open, today, al["feedback_stall_days"])
            if d is not None:
                c = iv_cands.get(rid, 0)
                items.append({
                    **base(role), "kind": "feedback_stall", "label": "Interview feedback", "severity": "high",
                    "detail": f"{c} candidate{'s' if c != 1 else ''} after the interview on {last_iv[rid].isoformat()}",
                    "days": d, "money": money(role, n_open), "step": _STEP["feedback_stall"],
                    # The open positions that were interviewed; when the
                    # interviews were logged on the role (no position named),
                    # all its open positions.
                    "position_ids": [p for p in open_ids.get(rid, []) if p in interviewed] or open_ids.get(rid, []),
                })
        # roll-offs, one line per role and end date
        groups: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        ending: dict[tuple[uuid.UUID, date], list[str]] = defaultdict(list)
        for s in seats:
            role = by_role[s["role_id"]]
            if s["outcome"] == "won" and role["staffing_type"] != "full_time":
                if ramp.rolloff_days(s["end_date"], today, al["rolloff_days"]) is not None:
                    groups[(s["role_id"], s["end_date"])] += 1
                    ending[(s["role_id"], s["end_date"])].append(str(s["id"]))
        for (rid, end), n in groups.items():
            role = by_role[rid]
            m = money(role, n)
            if m and m["unit"] == "project":
                m = {"amount": m["amount"], "unit": "project_ends"}
            items.append({
                **base(role), "kind": "rolloff", "label": f"Upcoming end < {al['rolloff_days']} d", "severity": "high",
                "detail": f"{n} {'person ends' if n == 1 else 'people end'} {end.isoformat()}", "end_date": end,
                "days": (end - today).days, "money": m, "step": _STEP["rolloff"],
                "position_ids": ending[(rid, end)],
            })
        # No "AE gone quiet" alert since 2026-12-14 (Manny & Srikanth): this
        # queue is about OPPORTUNITIES; an Account Executive's activity is the
        # AE ramp & recency scorecard's job, which already shows it.
        if self._is_manager and team == "mine":
            # Only the people who report to me — the same set the scorecard's
            # "My team" shows, so the two blocks never disagree.
            mine = {a.id for a in await self._aes("mine")}
            items = [i for i in items if i.get("owner_user_id") in mine]
        # Manny (2026-12-11): upcoming ends lead - "we're going to lose
        # billing" - soonest end first; then req aging and interview feedback
        # (the tiles' order), longest wait first.
        rank = {"rolloff": 0, "role_aging": 1, "feedback_stall": 2}
        items.sort(key=lambda i: (
            rank.get(i["kind"], 9),
            (i.get("days") or 0) if i["kind"] == "rolloff" else -(i.get("days") or 0),
        ))
        return {
            "items": items, "limits": al, "scope": "all" if owner is None else "self", "source": "rule",
            "team": team if self._is_manager else "self", "can_see_team": self._is_manager,
        }

    async def _cohort_by_user(self, ids: set[uuid.UUID], today: date) -> dict[uuid.UUID, str | None]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = (
            await self.session.execute(
                select(User.id, User.hire_date).where(User.org_id == self.org_id).where(User.id.in_(ids))
            )
        ).all()
        return {uid: ramp.COHORT_LABELS.get(ramp.cohort_for(ramp.tenure_days(h, today)) or "", None) for uid, h in rows}
