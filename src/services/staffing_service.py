"""Staffing service — leads, requirements, positions and the leaderboard.

Iron Rule 4 holds exactly as for every other service (org + region + partner +
per-user scope), and a FIFTH layer sits under all of it: the DIVISION. This
service refuses any actor not working in Staffing, and every ORM read it makes
is already confined to the Staffing partition by `db/division_scope.py`.

REUSE, NOT REBUILD (CLAUDE.md rule 12)
--------------------------------------
* A Staffing lead IS a `Lead` row — created through `LeadService.create`, so the
  write gate, subject-uniqueness rule, FK guards and audit are the same code.
  Only the Staffing fields and the simpler lifecycle live here.
* Accounts and contacts use their own services and routes unchanged; the
  Staffing fields ride the same create/update paths.
* Ownership checks use the shared guards (`assert_assignable_owner`, which now
  also refuses an owner from the other division).

Pure decisions (vocabularies, transitions, status derivation, ranking) live in
`staffing_rules.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select

from src.core.division import RECRUITER, STAFFING, STAFFING_MANAGER_ROLES, STAFFING_ROLES
from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.account import Account
from src.models.activity_transcript import Activity, ActivityType
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.lead import Lead, LeadStatus
from src.models.requirement import Requirement, RequirementPosition, RequirementRole
from src.models.user import User, UserRole
from src.services import revenue_formulas as rf
from src.services import staffing_rules as rules
from src.services.base import PIPELINE_WRITE_ROLES, TenantScopedService

#: Who may write Staffing records: the three Staffing roles + administrators.
STAFFING_WRITE_ROLES: tuple[str, ...] = tuple(sorted(STAFFING_ROLES | {"org_admin", "super_admin"}))

#: What a requirement's own Activity panel shows from the audit trail.
#: (`requirement_updated` is left out — an edit to the title or skills is
#: not a step in the requirement's story.)
_REQ_TIMELINE_ACTIONS: tuple[str, ...] = (
    "staffing.requirement_created",
    "staffing.position_won",
    "staffing.position_lost",
    "staffing.position_reopened",
    "staffing.positions_added",
    "staffing.requirement_reassigned",
    "staffing.requirement_closed",
    "staffing.requirement_reopened",
    "staffing.requirement_stage_changed",
    # Role-level events (0104). The ROLE is where a stage actually moves and
    # where a closure is decided; the requirement's own rows are a roll-up of
    # these, which is why the timeline prefers the role's wording when both
    # exist for one act.
    "staffing.role_stage_changed",
    "staffing.role_closed",
    "staffing.role_reopened",
    # Submittals and client interviews (0113).
    "staffing.role_event_logged",
    "staffing.role_event_removed",
)

#: A lost seat's reason, as people read it (0113). The vocabulary itself lives
#: in staffing_ramp_rules.LOSS_REASONS; this is that dict, imported once.
from src.services.staffing_ramp_rules import LOSS_REASONS as _LOSS_LABELS  # noqa: E402

assert set(STAFFING_WRITE_ROLES) <= set(PIPELINE_WRITE_ROLES) | {"org_admin", "super_admin"}


def _as_date(v: Any):
    """A date from a date, an ISO string, or nothing."""
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError as e:
        raise Validation("Start date must be a date.", details={"field": "start_date"}) from e


def _name(first: str | None, last: str | None, fallback: str = "—") -> str:
    return f"{first or ''} {last or ''}".strip() or fallback


def _f(v: Any) -> float | None:
    """A money/ratio value for JSON: Decimal → float, None stays None."""
    return None if v is None else float(v)


def _floats(d: dict[str, Any]) -> dict[str, Any]:
    return {k: (float(v) if isinstance(v, Decimal) else v) for k, v in d.items()}


def _role_msg(msg: str, index: int | None) -> str:
    """Name the row a refusal belongs to, when there is more than one.

    A multi-role form refuses one field at a time and the offending row may
    be off screen, so the sentence has to say WHICH — "Role 2: pick the
    type". A single-role requirement has no row to name and gets the plain
    sentence; prefixing "Role 1:" onto a form with one row is noise that
    makes the user look for a second one.
    """
    if index is None:
        return msg
    return f"Requirement {index + 1}: {msg[0].lower()}{msg[1:]}" if msg else msg


def _clean_money(
    values: dict[str, Any], allowed: tuple[str, ...], *, row_index: int | None = None
) -> dict[str, Decimal | None]:
    """Validate the money a caller sent and keep only the fields its TYPE
    uses (staffing_rules.TYPE_MONEY_FIELDS) — a T&M requirement never
    carries a stray salary."""
    picked = {f: values.get(f) for f in allowed if f in values}
    problems = rules.validate_money(picked)
    if problems:
        field, msg = problems[0]
        details: dict[str, Any] = {"field": field}
        if row_index is not None:
            details["row"] = row_index
        raise Validation(_role_msg(msg, row_index), details=details)
    return {f: (None if picked.get(f) in (None, "") else Decimal(str(picked[f]))) for f in allowed}


_MONEY_SUMS = (
    "monthly_billing_won",
    "monthly_profit_won",
    "monthly_profit_open",
    "hiring_fees_won",
    "hiring_fees_open",
)


def _empty_money() -> dict[str, Any]:
    """A roll-up accumulator.

    `known`/`unknown` are what let a card tell "nothing is priced yet" apart
    from "the total really is zero" - see `staffing_rules.rolled_value`. They
    count ROWS per figure, not amounts: a figure a type cannot produce at all
    (monthly billing on a Full-Time placement) counts as neither.
    """
    return (
        {k: Decimal("0") for k in _MONEY_SUMS}
        | {"without_rates": 0, "requirements": 0, "roles": 0, "_req_ids": set()}
        | {"known": dict.fromkeys(_MONEY_SUMS, 0), "unknown": dict.fromkeys(_MONEY_SUMS, 0)}
    )


def _money_view(t: dict[str, Any]) -> dict[str, Any]:
    """A roll-up for JSON: the sums, the margin of the won business (from the
    Formula Library) and how many requirements have no rates yet."""

    def v(key: str) -> Any:
        """The figure, or None when nothing in scope could be priced."""
        return _f(rules.rolled_value(t[key], t["known"][key], t["unknown"][key]))

    billing, profit = v("monthly_billing_won"), v("monthly_profit_won")
    return {
        "monthly_billing": billing,
        "monthly_profit": profit,
        # A margin over an unknown numerator or denominator is itself unknown.
        "margin": (
            None
            if billing is None or profit is None
            else _f(rf.staffing_margin(t["monthly_profit_won"], t["monthly_billing_won"]))
        ),
        "hiring_fees": v("hiring_fees_won"),
        "possible_monthly_profit": v("monthly_profit_open"),
        "possible_hiring_fees": v("hiring_fees_open"),
        # ROLES, not requirements: a role is what carries rates, so "2
        # requirements have no rates" would be false the moment one
        # requirement has four roles and two of them are priced.
        "roles_without_rates": t["without_rates"],
        "requirements": t.get("requirements", 0),
        "roles": t.get("roles", 0),
        # How many rows COULD have contributed to each figure and did not, so
        # a partial total can say what is missing instead of reading complete.
        "unpriced": {k: t["unknown"][k] for k in _MONEY_SUMS if t["unknown"][k]},
    }


_LEAD_SUMS = ("est_monthly_profit", "est_hiring_fees", "est_project_profit")


def _empty_lead_est() -> dict[str, Any]:
    return (
        {k: Decimal("0") for k in _LEAD_SUMS}
        | {"open_leads": 0, "without_estimate": 0}
        | {"known": dict.fromkeys(_LEAD_SUMS, 0), "unknown": dict.fromkeys(_LEAD_SUMS, 0)}
    )


def _money_with_leads(reqs: dict[str, Any], leads: dict[str, Any]) -> dict[str, Any]:
    """A requirement roll-up plus the open leads' estimate, and the one
    "possible monthly profit" figure: open positions + open leads."""
    open_known = reqs["known"]["monthly_profit_open"] + leads["known"]["est_monthly_profit"]
    open_unknown = reqs["unknown"]["monthly_profit_open"] + leads["unknown"]["est_monthly_profit"]
    return _money_view(reqs) | {
        "leads": _lead_est_view(leads),
        # Unknown only when NOTHING across both halves could be priced; a
        # merely partial half still contributes its real total.
        "possible_total": _f(
            rules.rolled_value(
                reqs["monthly_profit_open"] + leads["est_monthly_profit"],
                open_known,
                open_unknown,
            )
        ),
        "possible_total_unpriced": open_unknown,
    }


def _lead_est_view(t: dict[str, Any]) -> dict[str, Any]:
    def v(key: str) -> Any:
        return _f(rules.rolled_value(t[key], t["known"][key], t["unknown"][key]))

    return {
        "est_monthly_profit": v("est_monthly_profit"),
        "est_hiring_fees": v("est_hiring_fees"),
        "est_project_profit": v("est_project_profit"),
        "open_leads": t["open_leads"],
        "leads_without_estimate": t["without_estimate"],
        "unpriced": {k: t["unknown"][k] for k in _LEAD_SUMS if t["unknown"][k]},
    }


class StaffingService(TenantScopedService):
    # ------------------------------------------------------------ guards

    def _assert_staffing(self) -> None:
        if self.division != STAFFING:
            raise PermissionDenied(
                "This is part of Talent Solutions. Switch to that division to use it.",
                details={"division": self.division, "code": "division_refused"},
            )

    def _assert_can_write(self) -> None:
        self._assert_staffing()
        self.require_role(*STAFFING_WRITE_ROLES)

    @property
    def _is_manager(self) -> bool:
        return self.actor.role in STAFFING_MANAGER_ROLES

    def _assert_owner_or_manager(self, owner_user_id: uuid.UUID | None, what: str) -> None:
        # An UNASSIGNED lead ("Not assigned · needs an owner") belongs to the
        # whole team until someone takes it, so any Staffing writer may work it.
        if owner_user_id is None:
            return
        if owner_user_id != self.actor.user_id and not self._is_manager:
            raise PermissionDenied(
                f"Only the {what}'s owner or the Head of Operations can do this.",
                details={"code": "owner_or_manager"},
            )

    async def _assert_staffing_owner(self, user_id: uuid.UUID) -> None:
        """An owner must be an active Staffing person (or an administrator)."""
        await self.assert_assignable_owner(user_id)
        role = (
            await self.session.execute(
                select(User.role).where(User.org_id == self.org_id).where(User.id == user_id)
            )
        ).scalar_one()
        role_v = getattr(role, "value", role)
        if role_v not in STAFFING_ROLES and role_v not in ("org_admin", "super_admin"):
            raise Validation(
                "Talent Solutions work can only be assigned to a Head of Operations, "
                "Account Executive or Recruiter.",
                details={"field": "owner_user_id", "code": "owner_not_staffing"},
            )

    async def _user_names(self, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = await self.session.execute(
            select(User.id, User.first_name, User.last_name)
            .where(User.org_id == self.org_id)
            .where(User.id.in_(ids))
        )
        return {r[0]: _name(r[1], r[2]) for r in rows.all()}

    async def _contact_names(self, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = await self.session.execute(
            select(Contact.id, Contact.first_name, Contact.last_name)
            .where(Contact.org_id == self.org_id)
            .where(Contact.id.in_(ids))
        )
        return {r[0]: _name(r[1], r[2], "Contact") for r in rows.all()}

    async def _account_names(self, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = await self.session.execute(
            select(Account.id, Account.name)
            .where(Account.org_id == self.org_id)
            .where(Account.id.in_(ids))
        )
        return {r[0]: r[1] for r in rows.all()}

    async def _assert_hiring_manager(self, contact_id: uuid.UUID, account_id: uuid.UUID) -> None:
        await self.assert_contact_on_account(contact_id, account_id)
        is_hm = (
            await self.session.execute(
                select(Contact.is_hiring_manager)
                .where(Contact.org_id == self.org_id)
                .where(Contact.id == contact_id)
            )
        ).scalar_one_or_none()
        if not is_hm:
            raise Validation(
                "That contact isn't marked as a hiring manager. Mark them as one on "
                "their contact record first.",
                details={"field": "hiring_manager_contact_id", "code": "not_hiring_manager"},
            )

    async def _fresh(self, objs: list[Any]) -> None:
        """Reload rows whose columns a flush expired (`updated_at` is set by
        the database on update). Async SQLAlchemy cannot lazy-load on
        attribute access, so serialising an expired row would fail; only the
        rows that need it are refreshed, so a plain list read costs nothing."""
        from sqlalchemy import inspect as _inspect

        for o in objs:
            if _inspect(o).expired_attributes:
                await self.session.refresh(o)

    # ------------------------------------------------------------ accounts

    async def account_snapshot(self) -> dict[str, Any]:
        """Srikanth's account snapshot: total / with agreement / dormant.

        Dormant = no activity in DORMANT_AFTER_DAYS. Derived from `activities`
        at read time, so it can never disagree with the timeline.
        """
        self._assert_staffing()
        base = (
            select(Account.id)
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(False))
        )
        base = self.apply_region_scope(base, Account.region_id)
        base = self.apply_ownership_scope(base, Account.owner_user_id)
        base = await self.apply_restricted_partner_scope(base, Account.id)
        ids_sq = base.subquery()

        total = (
            await self.session.execute(
                select(func.count(Account.id))
                .where(Account.org_id == self.org_id)
                .where(Account.id.in_(select(ids_sq.c.id)))
            )
        ).scalar_one()
        # An MSA past its end date is not an agreement any more — the same
        # rule as the Today card and the Accounts "With agreement" view
        # (staffing_rules.agreement_state, AccountService has_agreement).
        today = datetime.now(UTC).date()
        with_agreement = (
            await self.session.execute(
                select(func.count(Account.id))
                .where(Account.org_id == self.org_id)
                .where(Account.id.in_(select(ids_sq.c.id)))
                .where(Account.agreement_status == "msa_active")
                .where(or_(Account.agreement_end_date.is_(None), Account.agreement_end_date >= today))
            )
        ).scalar_one()
        cutoff = datetime.now(UTC) - timedelta(days=rules.DORMANT_AFTER_DAYS)
        recent = (
            select(Activity.account_id)
            .where(Activity.org_id == self.org_id)
            .where(Activity.account_id.is_not(None))
            .where(Activity.occurred_at >= cutoff)
        )
        dormant = (
            await self.session.execute(
                select(func.count(Account.id))
                .where(Account.org_id == self.org_id)
                .where(Account.id.in_(select(ids_sq.c.id)))
                .where(Account.id.not_in(recent))
            )
        ).scalar_one()
        open_reqs = (
            await self.session.execute(
                select(func.count(Requirement.id))
                .where(Requirement.org_id == self.org_id)
                .where(Requirement.is_deleted.is_(False))
                .where(Requirement.status == "open")
            )
        ).scalar_one()
        return {
            "total": int(total or 0),
            "with_agreement": int(with_agreement or 0),
            "dormant": int(dormant or 0),
            "dormant_after_days": rules.DORMANT_AFTER_DAYS,
            "open_requirements": int(open_reqs or 0),
        }

    # ------------------------------------------------------------ leads

    def _lead_scope(self, stmt):
        stmt = stmt.where(Lead.org_id == self.org_id).where(Lead.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        return stmt

    async def _get_lead(self, lead_id: uuid.UUID) -> Lead:
        stmt = self._lead_scope(
            select(Lead).where(Lead.org_id == self.org_id).where(Lead.id == lead_id)
        )
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            stmt = stmt.where(Lead.account_id.in_(allow or []))
        lead = (await self.session.execute(stmt)).scalar_one_or_none()
        if lead is None:
            raise NotFound("Lead not found.")
        return lead

    async def list_leads(
        self,
        *,
        status: list[str] | None = None,
        owner_user_id: list[uuid.UUID] | None = None,
        staffing_type: list[str] | None = None,
        account_id: list[uuid.UUID] | None = None,
        hiring_manager_contact_id: uuid.UUID | None = None,
        unassigned: bool = False,
        has_estimate: bool | None = None,
        market: str | None = None,
        q: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        self._assert_staffing()
        conds = []
        if market:
            conds.append(self._lead_market_cond(market))
        if unassigned:
            conds.append(Lead.owner_user_id.is_(None))
        if has_estimate is not None:
            # The "Est. monthly profit" card lists the leads it adds up; its
            # "N without an estimate" lists the ones that still need rates.
            est = self._lead_has_estimate()
            conds.append(est if has_estimate else ~est)
        if status:
            db_vals = sorted(
                {rules.LEAD_STATUS_TO_DB[s] for s in status if s in rules.LEAD_STATUS_TO_DB}
            )
            if "engaged" in db_vals:
                db_vals += ["attempting_contact", "qualified"]
            conds.append(Lead.status.in_([LeadStatus(v) for v in db_vals]))
        if owner_user_id:
            conds.append(Lead.owner_user_id.in_(owner_user_id))
        if staffing_type:
            conds.append(Lead.staffing_type.in_(staffing_type))
        if account_id:
            conds.append(Lead.account_id.in_(account_id))
        if hiring_manager_contact_id:
            conds.append(Lead.hiring_manager_contact_id == hiring_manager_contact_id)
        if q and q.strip():
            like = f"%{q.strip()}%"
            acct_match = (
                select(Account.id)
                .where(Account.org_id == self.org_id)
                .where(Account.name.ilike(like))
            )
            conds.append(or_(Lead.subject.ilike(like), Lead.account_id.in_(acct_match)))

        stmt = self._lead_scope(select(Lead).where(Lead.org_id == self.org_id))
        cnt = self._lead_scope(select(func.count(Lead.id)).where(Lead.org_id == self.org_id))
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            stmt = stmt.where(Lead.account_id.in_(allow or []))
            cnt = cnt.where(Lead.account_id.in_(allow or []))
        for c in conds:
            stmt = stmt.where(c)
            cnt = cnt.where(c)

        asc = order.lower() == "asc"
        sort_cols = {
            "subject": Lead.subject,
            "created": Lead.created_at,
            "updated": Lead.updated_at,
            "status": Lead.status,
            "positions": Lead.estimated_positions,
        }
        col = sort_cols.get((sort or "created").lower(), Lead.created_at)
        stmt = stmt.order_by(col.asc() if asc else col.desc(), Lead.id)
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        leads = (await self.session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return await self._lead_rows(leads), total

    def _lead_market_cond(self, market: str) -> Any:
        """SQL for a lead's Net-new / MSA tag (0113) — the same rule as
        `staffing_ramp_rules.lead_market`, so the filter chip and the column
        always agree: MSA in force ⇒ existing_msa; otherwise net_new unless a
        requirement existed on the account before the lead."""
        from src.services import staffing_ramp_rules as ramp

        if market not in ramp.LEAD_MARKETS:
            raise Validation(
                "Market must be net_new, existing_msa or existing_no_msa.",
                details={"field": "market"},
            )
        today = datetime.now(UTC).date()
        msa = (
            select(Account.id)
            .where(Account.org_id == self.org_id)
            .where(Account.agreement_status == "msa_active")
            .where(or_(Account.agreement_end_date.is_(None), Account.agreement_end_date >= today))
        )
        prior = (
            select(Requirement.id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.account_id == Lead.account_id)
            .where(Requirement.is_deleted.is_(False))
            .where(Requirement.created_at < Lead.created_at)
            .exists()
        )
        if market == "existing_msa":
            return Lead.account_id.in_(msa)
        if market == "existing_no_msa":
            return and_(Lead.account_id.not_in(msa), prior)
        return and_(Lead.account_id.not_in(msa), ~prior)

    async def _lead_markets(self, leads: list[Lead]) -> dict[uuid.UUID, str]:
        """lead_id -> its Net-new / MSA tag, for the rows of one page."""
        from src.services import staffing_ramp_rules as ramp

        acct_ids = list({lead.account_id for lead in leads if lead.account_id})
        if not acct_ids:
            return {}
        today = datetime.now(UTC).date()
        states = {
            aid: rules.agreement_state(st, end, today)
            for aid, st, end in (
                await self.session.execute(
                    select(Account.id, Account.agreement_status, Account.agreement_end_date)
                    .where(Account.org_id == self.org_id)
                    .where(Account.id.in_(acct_ids))
                )
            ).all()
        }
        req_times: dict[uuid.UUID, list[datetime]] = {}
        for aid, at in (
            await self.session.execute(
                select(Requirement.account_id, Requirement.created_at)
                .where(Requirement.org_id == self.org_id)
                .where(Requirement.account_id.in_(acct_ids))
                .where(Requirement.is_deleted.is_(False))
            )
        ).all():
            req_times.setdefault(aid, []).append(at)
        out = {}
        for lead in leads:
            prior = sum(1 for t in req_times.get(lead.account_id, []) if t < lead.created_at)
            out[lead.id] = ramp.lead_market(states.get(lead.account_id), prior)
        return out

    async def _lead_rows(self, leads: list[Lead]) -> list[dict[str, Any]]:
        if not leads:
            return []
        await self._fresh(leads)
        from src.services.staffing_ramp_rules import LEAD_MARKETS

        markets = await self._lead_markets(leads)
        ids = [lead.id for lead in leads]
        req_rows = (
            await self.session.execute(
                select(
                    Requirement.lead_id,
                    func.count(func.distinct(Requirement.id)),
                    func.count(RequirementPosition.id),
                    func.count(RequirementPosition.id).filter(RequirementPosition.outcome == "won"),
                    func.count(RequirementPosition.id).filter(
                        RequirementPosition.outcome == "lost"
                    ),
                )
                .select_from(Requirement)
                .outerjoin(
                    RequirementPosition, RequirementPosition.requirement_id == Requirement.id
                )
                .where(Requirement.org_id == self.org_id)
                .where(Requirement.lead_id.in_(ids))
                .where(Requirement.is_deleted.is_(False))
                .group_by(Requirement.lead_id)
            )
        ).all()
        reqs = {r[0]: (int(r[1]), int(r[2]), int(r[3]), int(r[4])) for r in req_rows}
        users = await self._user_names({lead.owner_user_id for lead in leads})
        contacts = await self._contact_names(
            {lead.hiring_manager_contact_id for lead in leads}
            | {lead.primary_contact_id for lead in leads if lead.lead_start == "contact"}
        )
        accounts = await self._account_names({lead.account_id for lead in leads})
        out = []
        for lead in leads:
            st = rules.staffing_status(getattr(lead.status, "value", lead.status))
            n_req, n_pos, won, lost = reqs.get(lead.id, (0, 0, 0, 0))
            out.append(
                {
                    "id": lead.id,
                    "subject": lead.subject,
                    "status": st,
                    "status_label": rules.LEAD_STATUS_LABELS[st],
                    "staffing_type": lead.staffing_type,
                    "staffing_type_label": rules.label_of(rules.STAFFING_TYPES, lead.staffing_type),
                    "staffing_type_short": rules.label_of(
                        rules.STAFFING_TYPE_SHORT, lead.staffing_type
                    ),
                    "lead_origin": lead.lead_origin,
                    "lead_origin_label": rules.label_of(rules.LEAD_ORIGINS, lead.lead_origin),
                    #: 0115 — where the lead STARTED; null on older leads.
                    "lead_start": lead.lead_start,
                    "lead_start_label": rules.label_of(rules.LEAD_STARTS, lead.lead_start),
                    #: The person a "contact" lead started from.
                    "start_contact_id": lead.primary_contact_id if lead.lead_start == "contact" else None,
                    "start_contact_name": contacts.get(lead.primary_contact_id)
                    if lead.lead_start == "contact"
                    else None,
                    #: 0113 — Net-new / Existing MSA / Existing, no MSA. Read
                    #: from the account each time, never stored on the lead.
                    "market": markets.get(lead.id),
                    "market_label": LEAD_MARKETS.get(markets.get(lead.id) or ""),
                    "estimated_positions": lead.estimated_positions,
                    "account_id": lead.account_id,
                    "account_name": accounts.get(lead.account_id),
                    "hiring_manager_contact_id": lead.hiring_manager_contact_id,
                    "hiring_manager_name": contacts.get(lead.hiring_manager_contact_id),
                    "owner_user_id": lead.owner_user_id,
                    "owner_name": users.get(lead.owner_user_id),
                    "description": lead.description,
                    "close_reason": lead.close_without_conversion_reason,
                    "requirements_count": n_req,
                    "positions_total": n_pos,
                    "positions_won": won,
                    "positions_lost": lost,
                    "created_at": lead.created_at,
                    "updated_at": lead.updated_at,
                    # The lead's money ESTIMATES (0101) and what they add up
                    # to — every figure from the Formula Library.
                    **{f"est_{f}": _f(getattr(lead, f"est_{f}")) for f in rules.LEAD_MONEY_FIELDS},
                    **_floats(self._lead_estimate(lead)),
                }
            )
        return out

    @staticmethod
    def _lead_has_estimate() -> Any:
        """SQL for "this lead's estimate adds up to a figure" — the same
        condition under which `staffing_lead_estimate` returns one (hourly:
        both rates + est. positions; Full-Time: salary + fee % + positions;
        SOW: value + cost). Kept in step with the formula by
        test_staffing_money_live (the filtered lists sum to the card)."""
        n = Lead.estimated_positions.is_not(None)
        return or_(
            and_(
                Lead.staffing_type.in_(sorted(rf.HOURLY_TYPES)),
                Lead.est_bill_rate.is_not(None),
                Lead.est_pay_rate.is_not(None),
                n,
            ),
            and_(
                Lead.staffing_type == "full_time",
                Lead.est_salary.is_not(None),
                Lead.est_fee_pct.is_not(None),
                n,
            ),
            and_(
                Lead.staffing_type == "sow_package",
                Lead.est_project_value.is_not(None),
                Lead.est_project_cost.is_not(None),
            ),
        )

    @staticmethod
    def _lead_estimate(lead: Lead) -> dict[str, Any]:
        return rf.staffing_lead_estimate(
            lead.staffing_type,
            est_positions=lead.estimated_positions,
            bill_rate=lead.est_bill_rate,
            pay_rate=lead.est_pay_rate,
            salary=lead.est_salary,
            fee_pct=lead.est_fee_pct,
            project_value=lead.est_project_value,
            project_cost=lead.est_project_cost,
        )

    def _apply_lead_money(
        self, lead: Lead, values: dict[str, Any], prior: dict[str, Any] | None = None
    ) -> None:
        """Set a lead's estimates. Only the fields its type uses are kept; a
        type change clears the others (a stale salary must not price a T&M
        lead). `values` holds the un-prefixed names (bill_rate, …)."""
        allowed = tuple(
            f for f in rules.money_fields_for(lead.staffing_type) if f in rules.LEAD_MONEY_FIELDS
        )
        clean = _clean_money(values, allowed)
        for f in rules.LEAD_MONEY_FIELDS:
            col = f"est_{f}"
            new = clean.get(f) if f in allowed else None
            if f in allowed and f not in values:
                continue  # not sent ⇒ unchanged
            old = getattr(lead, col)
            if new != old:
                if prior is not None:
                    prior[col] = old
                setattr(lead, col, new)

    async def lead_counts(self) -> dict[str, int]:
        """Pipeline chip counts by Staffing status (one grouped query)."""
        self._assert_staffing()
        stmt = self._lead_scope(
            select(Lead.status, func.count(Lead.id)).where(Lead.org_id == self.org_id)
        ).group_by(Lead.status)
        out = {k: 0 for k in rules.LEAD_STATUS_LABELS}
        for st, n in (await self.session.execute(stmt)).all():
            out[rules.staffing_status(getattr(st, "value", st))] += int(n)
        out["all"] = sum(out[k] for k in rules.LEAD_STATUS_LABELS)
        return out

    async def create_lead(
        self,
        *,
        subject: str,
        account_id: uuid.UUID,
        staffing_type: str,
        lead_origin: str,
        hiring_manager_contact_id: uuid.UUID | None = None,
        estimated_positions: int | None = None,
        description: str | None = None,
        owner_user_id: uuid.UUID | None = None,
        unassigned: bool = False,
        estimates: dict[str, Any] | None = None,
        lead_start: str | None = None,
        contact_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """`estimates` — the optional money estimates, keyed by the
        un-prefixed field name (bill_rate, pay_rate, salary, …).

        `lead_start` (0115) is WHERE the lead started, and each branch
        requires its own inputs (rule 11): `account` the account;
        `contact` the account and a contact on it (`contact_id`);
        `account_hm` the account and its hiring manager; `new_company` an
        account with no history yet (created for this lead). Omitted, an
        older client gets the branch its inputs describe."""
        self._assert_can_write()
        if lead_start is None:
            lead_start = "account_hm" if hiring_manager_contact_id else "account"
        if lead_start not in rules.LEAD_STARTS:
            raise Validation(
                "Say where the lead starts: an account, a contact, an account with its "
                "hiring manager, or something new.",
                details={"field": "lead_start"},
            )
        if lead_start == "contact" and contact_id is None:
            raise Validation("Pick the contact this lead starts from.", details={"field": "contact_id"})
        if lead_start != "contact":
            contact_id = None
        if lead_start == "account_hm" and hiring_manager_contact_id is None:
            raise Validation(
                "Pick the hiring manager - or start from the account if you don't know them yet.",
                details={"field": "hiring_manager_contact_id"},
            )
        if staffing_type not in rules.STAFFING_TYPES:
            raise Validation("Pick the lead type.", details={"field": "staffing_type"})
        if lead_origin not in rules.LEAD_ORIGINS:
            raise Validation("Say where the lead came from.", details={"field": "lead_origin"})
        if estimated_positions is not None and not (
            rules.MIN_POSITIONS <= estimated_positions <= rules.MAX_POSITIONS
        ):
            raise Validation(
                f"Estimated positions must be between {rules.MIN_POSITIONS} and {rules.MAX_POSITIONS}.",
                details={"field": "estimated_positions"},
            )
        await self.assert_account_visible(account_id)
        if hiring_manager_contact_id is not None:
            await self._assert_hiring_manager(hiring_manager_contact_id, account_id)
        if contact_id is not None:
            await self.assert_contact_on_account(contact_id, account_id)
        if lead_start == "new_company" and await self._account_has_history(account_id):
            raise Validation(
                "That company already has leads or opportunities, so it isn't new - "
                "start from the account instead.",
                details={"field": "account_id", "code": "account_not_new"},
            )
        if owner_user_id is not None and owner_user_id != self.actor.user_id:
            await self._assert_staffing_owner(owner_user_id)

        account_region = (
            await self.session.execute(
                select(Account.region_id)
                .where(Account.org_id == self.org_id)
                .where(Account.id == account_id)
            )
        ).scalar_one_or_none()
        region_id = account_region or self.actor.region_id
        if not self.region_allows(region_id):
            region_id = self.actor.region_id

        # ONE lead-create path (rule 12): LeadService owns the write gate, the
        # subject-uniqueness rule, the account guard and the creation audit.
        from src.services.lead_service import LeadService

        lead = await LeadService(self.session, self.actor).create(
            subject=subject.strip(),
            source_channel=None,
            region_id=region_id,
            account_id=account_id,
            primary_contact_id=contact_id or hiring_manager_contact_id,
            description=(description or "").strip() or None,
        )
        lead.staffing_type = staffing_type
        lead.lead_origin = lead_origin
        lead.lead_start = lead_start
        lead.hiring_manager_contact_id = hiring_manager_contact_id
        lead.estimated_positions = estimated_positions
        self._apply_lead_money(lead, estimates or {})
        if unassigned:
            # "Not assigned · needs an owner" (0099) — the team's to take.
            lead.owner_user_id = None
        elif owner_user_id is not None:
            lead.owner_user_id = owner_user_id
        await self.session.flush()
        await self.write_audit(
            action="staffing.lead_created",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "staffing_type": staffing_type,
                "lead_origin": lead_origin,
                "lead_start": lead_start,
                "contact_id": str(contact_id) if contact_id else None,
                "hiring_manager_contact_id": str(hiring_manager_contact_id)
                if hiring_manager_contact_id
                else None,
                "estimated_positions": estimated_positions,
                "owner_user_id": str(lead.owner_user_id) if lead.owner_user_id else None,
            },
        )
        return (await self._lead_rows([lead]))[0]

    async def start_discovery(self, lead_id: uuid.UUID, activity_id: uuid.UUID) -> bool:
        """A meeting logged on a NEW lead moves it to "First meeting /
        Discovery" (2026-12-10). Forward only: a lead already past New - or
        closed - is never touched. Audited, so the lead's Activity names who
        held the meeting that moved it. True when it moved."""
        lead = await self._get_lead(lead_id)
        if rules.staffing_status(getattr(lead.status, "value", lead.status)) != "new":
            return False
        prior = getattr(lead.status, "value", lead.status)
        lead.status = LeadStatus(rules.LEAD_STATUS_TO_DB["working"])
        await self.session.flush()
        await self.write_audit(
            action="staffing.lead_discovery_started",
            entity_type="leads",
            entity_id=lead.id,
            context={"from": prior, "to": "working", "activity_id": str(activity_id)},
        )
        return True

    async def lead_discovery(self, lead_id: uuid.UUID) -> dict[str, Any]:
        """The lead's DISCOVERY (2026-12-10): every meeting logged on it, with
        who held it, its source and what was learned (pain points, upcoming
        projects, notes) - newest first. A read of the activities that
        already exist; nothing new is stored. Scoped through the lead."""
        self._assert_staffing()
        lead = await self._get_lead(lead_id)
        from src.services.staffing_ramp_rules import MEETING_SOURCES

        meetings = (
            (
                await self.session.execute(
                    select(Activity)
                    .where(Activity.org_id == self.org_id)
                    .where(Activity.lead_id == lead.id)
                    .where(Activity.activity_type == ActivityType.MEETING)
                    .order_by(Activity.occurred_at.desc())
                    .limit(50)
                )
            )
            .scalars()
            .all()
        )
        users = await self._user_names({m.owner_user_id for m in meetings})
        contacts = await self._contact_names({m.contact_id for m in meetings})
        now = datetime.now(UTC)
        return {
            "lead_id": lead.id,
            "items": [
                {
                    "id": m.id,
                    "occurred_at": m.occurred_at,
                    "is_future": m.occurred_at > now,
                    "subject": m.subject,
                    "contact_id": m.contact_id,
                    "contact_name": contacts.get(m.contact_id),
                    "held_by": users.get(m.owner_user_id),
                    "meeting_source": m.meeting_source,
                    "meeting_source_label": MEETING_SOURCES.get(m.meeting_source or ""),
                    "pain_points": m.pain_points,
                    "upcoming_projects": m.upcoming_projects,
                    "notes": m.body,
                }
                for m in meetings
            ],
        }

    async def _account_has_history(self, account_id: uuid.UUID) -> bool:
        """True when the account already holds a lead or an opportunity - a
        "Something new" lead must start a relationship, not join one."""
        lead = (
            await self.session.execute(
                select(Lead.id)
                .where(Lead.org_id == self.org_id)
                .where(Lead.account_id == account_id)
                .where(Lead.is_deleted.is_(False))
                .limit(1)
            )
        ).first()
        if lead:
            return True
        req = (
            await self.session.execute(
                select(Requirement.id)
                .where(Requirement.org_id == self.org_id)
                .where(Requirement.account_id == account_id)
                .where(Requirement.is_deleted.is_(False))
                .limit(1)
            )
        ).first()
        return req is not None

    async def get_lead(self, lead_id: uuid.UUID) -> dict[str, Any]:
        self._assert_staffing()
        lead = await self._get_lead(lead_id)
        row = (await self._lead_rows([lead]))[0]
        reqs, _ = await self.list_requirements(lead_id=[lead.id], limit=200, offset=0)
        row["requirements"] = reqs
        # "CONVERTED OCT 28" on the Lead flow card — when it really happened,
        # from the audit row the conversion wrote (never the last update time).
        row["converted_at"] = (
            await self.session.execute(
                select(func.max(AuditLog.created_at))
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.entity_type == "leads")
                .where(AuditLog.entity_id == lead.id)
                .where(AuditLog.action == "staffing.lead_converted")
            )
        ).scalar_one_or_none()
        if row["converted_at"] is None and row["status"] == "closed_won" and reqs:
            # A lead converted before the audit row existed (imported/seeded):
            # its requirements were created at conversion.
            row["converted_at"] = min(r["created_at"] for r in reqs)
        return row

    async def update_lead(self, lead_id: uuid.UUID, changes: dict[str, Any]) -> dict[str, Any]:
        self._assert_can_write()
        lead = await self._get_lead(lead_id)
        self._assert_owner_or_manager(lead.owner_user_id, "lead")
        st = rules.staffing_status(getattr(lead.status, "value", lead.status))
        # A WON lead stays editable (its notes and hiring manager are still the
        # record of the need); a LOST one is reopened first.
        if st == "closed_lost":
            raise Conflict(
                f"This lead is {rules.LEAD_STATUS_LABELS[st]}. Reopen it before editing.",
                details={"code": "lead_closed"},
            )
        prior: dict[str, Any] = {}
        if "subject" in changes and changes["subject"] is not None:
            subj = changes["subject"].strip()
            if len(subj) < 3:
                raise Validation(
                    "A lead name needs at least 3 characters.", details={"field": "subject"}
                )
            if subj != lead.subject:
                from src.services.lead_service import LeadService

                await LeadService(self.session, self.actor)._assert_subject_unique(
                    subj, exclude_id=lead.id
                )
                prior["subject"] = lead.subject
                lead.subject = subj
        if "staffing_type" in changes:
            v = changes["staffing_type"]
            if v not in rules.STAFFING_TYPES:
                raise Validation("Pick the lead type.", details={"field": "staffing_type"})
            if v != lead.staffing_type:
                prior["staffing_type"] = lead.staffing_type
                lead.staffing_type = v
        if "lead_origin" in changes:
            v = changes["lead_origin"]
            if v not in rules.LEAD_ORIGINS:
                raise Validation("Say where the lead came from.", details={"field": "lead_origin"})
            if v != lead.lead_origin:
                prior["lead_origin"] = lead.lead_origin
                lead.lead_origin = v
        if "hiring_manager_contact_id" in changes:
            v = changes["hiring_manager_contact_id"]
            if v is not None:
                await self._assert_hiring_manager(v, lead.account_id)
            if v != lead.hiring_manager_contact_id:
                prior["hiring_manager_contact_id"] = (
                    str(lead.hiring_manager_contact_id) if lead.hiring_manager_contact_id else None
                )
                lead.hiring_manager_contact_id = v
                lead.primary_contact_id = v
        if "estimated_positions" in changes:
            v = changes["estimated_positions"]
            if v is not None and not (rules.MIN_POSITIONS <= v <= rules.MAX_POSITIONS):
                raise Validation(
                    f"Estimated positions must be between {rules.MIN_POSITIONS} and {rules.MAX_POSITIONS}.",
                    details={"field": "estimated_positions"},
                )
            if v != lead.estimated_positions:
                prior["estimated_positions"] = lead.estimated_positions
                lead.estimated_positions = v
        if "estimates" in changes or "staffing_type" in prior:
            # A type change also clears the estimates the new type doesn't use.
            self._apply_lead_money(lead, changes.get("estimates") or {}, prior)
        if "description" in changes:
            v = (changes["description"] or "").strip() or None
            if v != lead.description:
                prior["description"] = lead.description
                lead.description = v
        if prior:
            await self.session.flush()
            await self.write_audit(
                action="staffing.lead_updated",
                entity_type="leads",
                entity_id=lead.id,
                context={
                    "prior": {k: (str(v) if v is not None else None) for k, v in prior.items()},
                    # The NEW hiring manager, so the timeline can say who was
                    # identified ("Hiring manager identified — Dana Brooks").
                    "hiring_manager_contact_id": str(lead.hiring_manager_contact_id)
                    if "hiring_manager_contact_id" in prior and lead.hiring_manager_contact_id
                    else None,
                },
            )
        return (await self._lead_rows([lead]))[0]

    async def set_lead_status(
        self, lead_id: uuid.UUID, *, status: str, reason: str | None = None
    ) -> dict[str, Any]:
        self._assert_can_write()
        lead = await self._get_lead(lead_id)
        self._assert_owner_or_manager(lead.owner_user_id, "lead")
        current = rules.staffing_status(getattr(lead.status, "value", lead.status))
        # One vocabulary from here down: a caller may still send the pre-rename
        # words, and `can_transition` knows only the canonical ones.
        status = rules.canonical_lead_status(status)
        if status == current:
            return (await self._lead_rows([lead]))[0]
        if status == "closed_won":
            raise Validation(
                "Close a lead Won with “Convert to opportunities”, which creates "
                "the opportunities the win consists of.",
                details={"code": "use_convert"},
            )
        if not rules.can_transition(current, status):
            raise Conflict(
                f"A {rules.LEAD_STATUS_LABELS[current]} lead can't move to "
                f"{rules.LEAD_STATUS_LABELS.get(status, status)}.",
                details={"from": current, "to": status},
            )
        clean_reason = (reason or "").strip() or None
        if status == "closed_lost" and not clean_reason:
            raise Validation("Say why the lead was lost.", details={"field": "reason"})
        if current == "closed_lost" and not clean_reason:
            raise Validation("Say why the lead is being reopened.", details={"field": "reason"})
        lead.status = LeadStatus(rules.LEAD_STATUS_TO_DB[status])
        if status == "closed_lost":
            lead.close_without_conversion_reason = clean_reason
        elif current == "closed_lost":
            lead.close_without_conversion_reason = None
        await self.session.flush()
        await self.write_audit(
            action="staffing.lead_status_changed",
            entity_type="leads",
            entity_id=lead.id,
            context={"from": current, "to": status, "reason": clean_reason},
        )
        return (await self._lead_rows([lead]))[0]

    async def reassign_lead(self, lead_id: uuid.UUID, owner_user_id: uuid.UUID) -> dict[str, Any]:
        self._assert_can_write()
        lead = await self._get_lead(lead_id)
        self._assert_owner_or_manager(lead.owner_user_id, "lead")
        await self._assert_staffing_owner(owner_user_id)
        if owner_user_id != lead.owner_user_id:
            prior = lead.owner_user_id
            lead.owner_user_id = owner_user_id
            await self.session.flush()
            await self.write_audit(
                action="staffing.lead_reassigned",
                entity_type="leads",
                entity_id=lead.id,
                context={"from": str(prior), "to": str(owner_user_id)},
            )
        return (await self._lead_rows([lead]))[0]

    async def convert_lead(
        self,
        lead_id: uuid.UUID,
        roles: list[dict[str, Any]],
        hiring_manager_contact_id: uuid.UUID | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Confirm the need: create ONE requirement holding the roles that
        were agreed, then mark the lead Converted.

        It used to create one requirement PER ROW, which is why the dialog
        said "one requirement per role" while its own button said "+ Add
        role" — press it twice and you got two engagements, not two roles.
        A lead is one confirmed need; the roles sit beneath it (0104). See
        `_create_requirement` for the full reasoning.

        `title` names the engagement and defaults to the first role's title,
        so a single-role conversion still asks for one name.

        All-or-nothing — one invalid row refuses the whole conversion (the
        request transaction rolls back), so a lead is never left converted
        with half its roles.

        `hiring_manager_contact_id` names the hiring manager at the moment of
        conversion when the lead had none yet; it is recorded on the lead too
        ("Hiring manager identified")."""
        self._assert_can_write()
        lead = await self._get_lead(lead_id)
        self._assert_owner_or_manager(lead.owner_user_id, "lead")
        current = rules.staffing_status(getattr(lead.status, "value", lead.status))
        if current in ("closed_won", "closed_lost"):
            raise Conflict(f"This lead is already {current}.", details={"code": "lead_closed"})
        if not roles:
            raise Validation(
                "Add at least one requirement to convert this lead.",
                details={"field": "roles"},
            )
        if lead.account_id is None:
            raise Validation("This lead has no account, so it can't be converted.")
        if (
            hiring_manager_contact_id is not None
            and hiring_manager_contact_id != lead.hiring_manager_contact_id
        ):
            await self._assert_hiring_manager(hiring_manager_contact_id, lead.account_id)
            prior_hm = lead.hiring_manager_contact_id
            lead.hiring_manager_contact_id = hiring_manager_contact_id
            lead.primary_contact_id = hiring_manager_contact_id
            await self.session.flush()
            await self.write_audit(
                action="staffing.lead_updated",
                entity_type="leads",
                entity_id=lead.id,
                context={
                    "prior": {"hiring_manager_contact_id": str(prior_hm) if prior_hm else None},
                    "hiring_manager_contact_id": str(hiring_manager_contact_id),
                },
            )
        row_types = [r.get("staffing_type") or lead.staffing_type for r in roles]
        if lead.hiring_manager_contact_id is None and rules.needs_hiring_manager(row_types):
            raise Validation(
                rules.HIRING_MANAGER_REQUIRED_MSG,
                details={"field": "hiring_manager_contact_id", "code": "hiring_manager_required"},
            )
        # The rows are ROLES of one engagement. A row may still name its own
        # owner — the first one that does owns the requirement, because a
        # requirement has one owner and the rows are no longer separate
        # records that could each have had their own.
        row_owner = next((r.get("owner_user_id") for r in roles if r.get("owner_user_id")), None)
        req = await self._create_requirement(
            account_id=lead.account_id,
            lead_id=lead.id,
            hiring_manager_contact_id=lead.hiring_manager_contact_id,
            owner_user_id=row_owner or lead.owner_user_id or self.actor.user_id,
            # The lead's subject is the agreed description of the need, and
            # what the dialog prefills the name field with — so an omitted
            # name and an untouched field produce the same record. Subjects
            # may run to 500 characters where a title may not, hence the cut.
            title=(title or "").strip() or lead.subject[:255],
            roles=[
                {**r, "staffing_type": r.get("staffing_type") or lead.staffing_type} for r in roles
            ],
            region_id=lead.region_id,
        )
        created = [req]
        if lead.owner_user_id is None:
            # An unassigned lead is taken by whoever confirms it.
            lead.owner_user_id = self.actor.user_id
        lead.status = LeadStatus.CONVERTED
        await self.session.flush()
        total_positions = sum(int(r.get("positions") or 0) for r in roles)
        await self.write_audit(
            action="staffing.lead_converted",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "requirement_ids": [str(r.id) for r in created],
                "requirements": len(created),
                "roles": len(roles),
                "positions": total_positions,
            },
        )
        return await self.get_lead(lead.id)

    async def delete_lead(self, lead_id: uuid.UUID) -> None:
        self._assert_staffing()
        self.require_role(*sorted(STAFFING_MANAGER_ROLES))
        lead = await self._get_lead(lead_id)
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        await self.session.flush()
        await self.write_audit(
            action="staffing.lead_deleted", entity_type="leads", entity_id=lead.id, context={}
        )

    # ------------------------------------------------------------ requirements

    async def _next_short_id(self) -> str:
        nums = (
            (
                await self.session.execute(
                    select(Requirement.short_id).where(Requirement.org_id == self.org_id)
                )
            )
            .scalars()
            .all()
        )
        best = 0
        for s in nums:
            try:
                best = max(best, int(str(s).split("-", 1)[1]))
            except (IndexError, ValueError):
                continue
        return f"REQ-{best + 1:04d}"

    def _role_input(self, r: dict[str, Any], *, index: int | None) -> dict[str, Any]:
        """Validate ONE role and return it ready to persist.

        Split out of `_create_requirement` because a requirement now holds
        several of these and each has to be refused on its own terms — the
        caller gets "Role 2: pick the type", not a complaint about a form it
        cannot locate. `index` is None for a single-role requirement, where
        there is no row to name.
        """
        title = r.get("title")
        staffing_type = r.get("staffing_type")
        positions = r.get("positions")
        row: dict[str, Any] = {"row": index} if index is not None else {}

        problems = rules.validate_requirement_input(
            title=title, staffing_type=staffing_type, positions=positions
        )
        if problems:
            field, msg = problems[0]
            raise Validation(_role_msg(msg, index), details={"field": field, **row})

        work_mode = r.get("work_mode")
        if work_mode is not None and work_mode not in rules.WORK_MODES:
            raise Validation(
                _role_msg("Pick onsite, hybrid or remote.", index),
                details={"field": "work_mode", **row},
            )
        duration_months = r.get("duration_months")
        if duration_months is not None and not (1 <= int(duration_months) <= 120):
            raise Validation(
                _role_msg("Duration must be between 1 and 120 months.", index),
                details={"field": "duration_months", **row},
            )
        rates = _clean_money(
            {f: r.get(f) for f in rules.MONEY_FIELDS if f in r},
            rules.money_fields_for(staffing_type),
            row_index=index,
        )
        return {
            "title": str(title).strip(),
            "staffing_type": staffing_type,
            "positions": int(positions),
            "location": (r.get("location") or "").strip() or None,
            "work_mode": work_mode,
            "skills": (r.get("skills") or "").strip() or None,
            "description": (r.get("description") or "").strip() or None,
            "start_date": _as_date(r.get("start_date")),
            "duration_months": duration_months,
            "rates": rates,
            # 2026-12-10: who works this role, chosen as the lead is closed won
            # (the same set the Team dialog edits later). Validated on create.
            "assignee_ids": list(dict.fromkeys(r.get("assignee_ids") or [])),
        }

    async def _create_requirement(
        self,
        *,
        account_id: uuid.UUID,
        lead_id: uuid.UUID | None,
        hiring_manager_contact_id: uuid.UUID | None,
        owner_user_id: uuid.UUID,
        title: str | None,
        roles: list[dict[str, Any]],
        region_id: uuid.UUID | None,
    ) -> Requirement:
        """Create ONE requirement — the engagement — and the roles beneath it.

        THE SHAPE, AND WHY IT CHANGED (2026-12-01)
        ------------------------------------------
        0104 split roles out of requirements, but both create paths were left
        at one name field and wrote it to BOTH levels: a requirement called
        "JAVA Application" holding a role called "JAVA Application". The
        detail page then showed the two levels as separate things and offered
        "+ Add role" — so the second level only became visible, and settable,
        after the record existed. Worse, the Close Won dialog's own "+ Add
        role" button created a SIBLING REQUIREMENT, so the same two words
        meant two different things one screen apart.

        So a requirement is created WITH its roles, never as one of them. The
        engagement name is its own argument; when a caller omits it (the
        single-role case, which is the ordinary one) it falls back to the
        first role's title — the old behaviour, and still the right reading:
        "Mainframe Developer" IS the engagement when there is only one.

        Seat numbers run across the whole requirement, not per role, so
        "Position 7" means one thing on the page — the same rule `add_role`
        follows when a role arrives later.

        The requirement's own type/rate/seat columns are still written from
        the FIRST role. They are the EXPAND half of 0104 — the fallback for
        anything not yet reading roles — and `add_role` has never updated
        them either, so a requirement created here with three roles is in
        exactly the state of one created with one and grown to three. A later
        migration drops them.
        """
        if not roles:
            raise Validation("Add at least one role.", details={"field": "roles"})
        multi = len(roles) > 1
        cleaned = [self._role_input(r, index=i if multi else None) for i, r in enumerate(roles)]

        # The engagement's name. It falls back to the first role rather than
        # being required, because one role is the common case and a form that
        # makes you type the same words twice is the friction this change set
        # out to remove.
        engagement = (title or "").strip()
        if len(engagement) > 255:
            # Typed input is REFUSED, never quietly shortened — the caller
            # gave this name and has to be told it did not fit.
            raise Validation(
                "The opportunity name is too long — 255 characters at most.",
                details={"field": "title"},
            )
        if not engagement:
            # The fallback is TRUNCATED instead, because nobody typed it. A
            # lead's subject may be 500 characters where a requirement title
            # may be 255, and refusing a conversion over a name the user never
            # entered is a dead end they cannot act on. The form prefills the
            # same field, so what they see is what gets saved.
            engagement = cleaned[0]["title"][:255]

        first = cleaned[0]
        if owner_user_id != self.actor.user_id:
            await self._assert_staffing_owner(owner_user_id)

        req = Requirement(
            org_id=self.org_id,
            short_id=await self._next_short_id(),
            title=engagement,
            staffing_type=first["staffing_type"],
            account_id=account_id,
            lead_id=lead_id,
            hiring_manager_contact_id=hiring_manager_contact_id,
            owner_user_id=owner_user_id,
            region_id=region_id,
            location=first["location"],
            work_mode=first["work_mode"],
            skills=first["skills"],
            description=first["description"],
            start_date=first["start_date"],
            duration_months=first["duration_months"],
            status="open",
            stage="open",
            **first["rates"],
        )
        self.session.add(req)
        await self.session.flush()

        seat = 0
        for seq, c in enumerate(cleaned, start=1):
            role = RequirementRole(
                org_id=self.org_id,
                requirement_id=req.id,
                seq=seq,
                title=c["title"],
                staffing_type=c["staffing_type"],
                stage="open",
                status="open",
                location=c["location"],
                work_mode=c["work_mode"],
                skills=c["skills"],
                description=c["description"],
                start_date=c["start_date"],
                duration_months=c["duration_months"],
                **c["rates"],
            )
            self.session.add(role)
            await self.session.flush()
            if c.get("assignee_ids"):
                await self._seed_role_team(req, role, c["assignee_ids"])
            for _ in range(c["positions"]):
                seat += 1
                self.session.add(
                    RequirementPosition(
                        org_id=self.org_id,
                        requirement_id=req.id,
                        role_id=role.id,
                        seq=seat,
                        outcome="open",
                    )
                )
        await self.session.flush()
        await self.write_audit(
            action="staffing.requirement_created",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "short_id": req.short_id,
                "title": req.title,
                "staffing_type": first["staffing_type"],
                "positions": seat,
                "lead_id": str(lead_id) if lead_id else None,
                "roles": [
                    {
                        "title": c["title"],
                        "staffing_type": c["staffing_type"],
                        "positions": c["positions"],
                        "rates": {k: str(v) for k, v in c["rates"].items() if v is not None},
                    }
                    for c in cleaned
                ],
            },
        )
        return req

    async def create_requirement(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._assert_can_write()
        account_id = payload.get("account_id")
        lead_id = payload.get("lead_id")
        hm = payload.get("hiring_manager_contact_id")
        region_id = None
        # `roles` is the shape; a payload that names one role's worth of
        # fields at the top level IS that one role, which is what every
        # caller sent before 2026-12-01 and what the API still accepts.
        #
        # Resolved up here, not at the create call, because the hiring-manager
        # gate below has to read the ROLES' types: reading the top-level
        # `staffing_type` would let a form that sends only roles skip the gate
        # entirely — a confirmed need with nobody who confirmed it.
        roles: list[dict[str, Any]] = payload.get("roles") or [
            {
                k: v
                for k, v in payload.items()
                if k not in ("account_id", "lead_id", "owner_user_id", "roles")
            }
        ]
        if lead_id is not None:
            lead = await self._get_lead(lead_id)
            if rules.staffing_status(getattr(lead.status, "value", lead.status)) == "closed_lost":
                raise Conflict("This lead is disqualified. Reopen it first.")
            account_id = lead.account_id
            hm = hm or lead.hiring_manager_contact_id
            region_id = lead.region_id
        if account_id is None:
            raise Validation(
                "Pick the account this opportunity is for.", details={"field": "account_id"}
            )
        await self.assert_account_visible(account_id)
        if hm is not None:
            await self._assert_hiring_manager(hm, account_id)
        elif rules.needs_hiring_manager(
            [t for r in roles if (t := r.get("staffing_type")) in rules.STAFFING_TYPES]
        ):
            raise Validation(
                rules.HIRING_MANAGER_REQUIRED_MSG,
                details={"field": "hiring_manager_contact_id", "code": "hiring_manager_required"},
            )
        if region_id is None:
            region_id = (
                await self.session.execute(
                    select(Account.region_id)
                    .where(Account.org_id == self.org_id)
                    .where(Account.id == account_id)
                )
            ).scalar_one_or_none()
        req = await self._create_requirement(
            account_id=account_id,
            lead_id=lead_id,
            hiring_manager_contact_id=hm,
            owner_user_id=payload.get("owner_user_id") or self.actor.user_id,
            title=payload.get("title"),
            roles=roles,
            region_id=region_id,
        )
        return await self.get_requirement(req.id)

    def _req_scope(self, stmt):
        stmt = stmt.where(Requirement.org_id == self.org_id).where(
            Requirement.is_deleted.is_(False)
        )
        stmt = self.apply_region_scope(stmt, Requirement.region_id)
        stmt = self.apply_ownership_scope(stmt, Requirement.owner_user_id)
        return self._apply_assignment_scope(stmt)

    def _apply_assignment_scope(self, stmt):
        """A RECRUITER sees the requirements they are assigned work on (0105).

        Srikanth, 2026-11-30: "they won't see any of these, they will just see
        the positions assigned to them."

        A SIXTH layer, AND-ed with the other five exactly like the rest — most
        restrictive still wins. It is applied here rather than at each call
        site for the same reason region and ownership are: a read that forgets
        to scope is precisely the bug a partition has to make impossible.

        Ownership is NOT the same thing and does not substitute for it. A
        requirement's owner is the account manager who raised it; a recruiter
        may own nothing and still be working four roles. Scoping them by
        ownership would show them an empty product.

        Only recruiters are narrowed. A Staffing Head or account manager sees
        the team's work, which is the job.
        """
        if self.actor.role != RECRUITER:
            return stmt
        from src.models.requirement import RoleAssignment

        mine = (
            select(RequirementRole.requirement_id)
            .join(RoleAssignment, RoleAssignment.role_id == RequirementRole.id)
            .where(RequirementRole.org_id == self.org_id)
            .where(RoleAssignment.org_id == self.org_id)
            .where(RoleAssignment.user_id == self.actor.user_id)
        )
        return stmt.where(Requirement.id.in_(mine))

    def _visible_role_cond(self, role_id_col: Any) -> Any | None:
        """The ROLES a reader may see inside an opportunity they can open.

        2026-12-10 (at the org's request): a recruiter sees only the roles they
        are ON, not the other roles of the same opportunity - Priya, on the
        Project Coordinator role of REQ-0015, was also shown its Salesforce
        Developer role (Sam's), with its rates, seats and history.
        `_apply_assignment_scope` decides which OPPORTUNITIES; this decides
        which ROLES within them, and every count, money roll-up and position
        list a recruiter reads is built from the same set, so a list row, the
        cards above it and the detail page agree.

        None = no narrowing (everyone but a recruiter)."""
        if self.actor.role != RECRUITER:
            return None
        from src.models.requirement import RoleAssignment

        mine = (
            select(RoleAssignment.role_id)
            .where(RoleAssignment.org_id == self.org_id)
            .where(RoleAssignment.user_id == self.actor.user_id)
        )
        return role_id_col.in_(mine)

    def _with_visible_roles(self, stmt: Any, role_id_col: Any) -> Any:
        cond = self._visible_role_cond(role_id_col)
        return stmt if cond is None else stmt.where(cond)

    async def _get_req(self, req_id: uuid.UUID) -> Requirement:
        stmt = self._req_scope(
            select(Requirement)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.id == req_id)
        )
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            stmt = stmt.where(Requirement.account_id.in_(allow or []))
        req = (await self.session.execute(stmt)).scalar_one_or_none()
        if req is None:
            raise NotFound("Opportunity not found.")
        return req

    async def list_requirements(
        self,
        *,
        status: list[str] | None = None,
        owner_user_id: list[uuid.UUID] | None = None,
        staffing_type: list[str] | None = None,
        account_id: list[uuid.UUID] | None = None,
        lead_id: list[uuid.UUID] | None = None,
        hiring_manager_contact_id: uuid.UUID | None = None,
        position_outcome: str | None = None,
        role_stage: list[str] | None = None,
        q: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        self._assert_staffing()
        conds = []
        if role_stage:
            # The AE-ramp "Pipeline by stage" drill (0113): requirements with an
            # OPEN role at one of these stages — the same roles the row counts.
            # With a type, the type is the ROLE's, as it is in the pipeline.
            bad = [s for s in role_stage if s not in rules.REQUIREMENT_STAGES]
            if bad:
                raise Validation(
                    "Stage must be open, sourcing, submitted, interviewing or offer.",
                    details={"field": "stage"},
                )
            roles_q = (
                select(RequirementRole.requirement_id)
                .where(RequirementRole.org_id == self.org_id)
                .where(RequirementRole.status == "open")
                .where(RequirementRole.stage.in_(role_stage))
            )
            if staffing_type:
                roles_q = roles_q.where(RequirementRole.staffing_type.in_(staffing_type))
                staffing_type = None
            conds.append(Requirement.id.in_(roles_q))
        if position_outcome:
            # The Today donut drill: requirements holding at least one seat
            # with this outcome (won / lost / open) — the same seats the
            # donut counts.
            if position_outcome not in rules.POSITION_OUTCOMES:
                raise Validation(
                    "Position outcome must be won, lost or open.",
                    details={"field": "position_outcome"},
                )
            conds.append(
                Requirement.id.in_(
                    select(RequirementPosition.requirement_id)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.outcome == position_outcome)
                )
            )
        if status:
            conds.append(Requirement.status.in_(status))
        if owner_user_id:
            conds.append(Requirement.owner_user_id.in_(owner_user_id))
        if staffing_type:
            conds.append(Requirement.staffing_type.in_(staffing_type))
        if account_id:
            conds.append(Requirement.account_id.in_(account_id))
        if lead_id:
            conds.append(Requirement.lead_id.in_(lead_id))
        if hiring_manager_contact_id:
            conds.append(Requirement.hiring_manager_contact_id == hiring_manager_contact_id)
        if q and q.strip():
            like = f"%{q.strip()}%"
            acct_match = (
                select(Account.id)
                .where(Account.org_id == self.org_id)
                .where(Account.name.ilike(like))
            )
            conds.append(
                or_(
                    Requirement.title.ilike(like),
                    Requirement.short_id.ilike(like),
                    Requirement.skills.ilike(like),
                    Requirement.account_id.in_(acct_match),
                )
            )
        stmt = self._req_scope(select(Requirement).where(Requirement.org_id == self.org_id))
        cnt = self._req_scope(
            select(func.count(Requirement.id)).where(Requirement.org_id == self.org_id)
        )
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            stmt = stmt.where(Requirement.account_id.in_(allow or []))
            cnt = cnt.where(Requirement.account_id.in_(allow or []))
        for c in conds:
            stmt = stmt.where(c)
            cnt = cnt.where(c)
        asc = order.lower() == "asc"
        sort_cols = {
            "title": Requirement.title,
            "created": Requirement.created_at,
            "updated": Requirement.updated_at,
            "status": Requirement.status,
            "id": Requirement.short_id,
        }
        col = sort_cols.get((sort or "created").lower(), Requirement.created_at)
        stmt = stmt.order_by(col.asc() if asc else col.desc(), Requirement.id)
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        reqs = (await self.session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return await self._req_rows(reqs), total

    async def _req_money_by_requirement(
        self, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Each requirement's money, summed from its ROLES.

        The list row used to price itself from the requirement's own legacy
        rates against the requirement's whole seat count. On a single-role
        engagement that is right by coincidence; on a three-role one it
        applies the first role's rate to everybody's seats, and the row then
        disagrees with every card that drills into it — the card-equals-its-
        drill law, broken one level up from where it was last fixed.

        The PER-UNIT figures (bill rate, pay rate, profit per hour, margin)
        are reported ONLY when a single role makes them meaningful. "The bill
        rate" of a QA at $95 and a program manager at $160 is not a number,
        and picking one would be a quiet lie; `None` renders as a dash, which
        is the truth.
        """
        if not ids:
            return {}
        roles = list(
            (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementRole)
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id.in_(ids)),
                        RequirementRole.id,
                    ).order_by(RequirementRole.seq)
                )
            )
            .scalars()
            .all()
        )
        if not roles:
            return {}
        seat_rows = (
            await self.session.execute(
                select(
                    RequirementPosition.role_id,
                    func.count(RequirementPosition.id),
                    func.count(RequirementPosition.id).filter(
                        RequirementPosition.outcome == "open"
                    ),
                    func.count(RequirementPosition.id).filter(RequirementPosition.outcome == "won"),
                )
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.role_id.in_([r.id for r in roles]))
                .group_by(RequirementPosition.role_id)
            )
        ).all()
        seats = {rid: (int(t), int(o), int(w)) for rid, t, o, w in seat_rows}

        by_req: dict[uuid.UUID, list[tuple[Any, dict[str, Any]]]] = {}
        for role in roles:
            total, open_, won = seats.get(role.id, (0, 0, 0))
            by_req.setdefault(role.requirement_id, []).append(
                (role, self._req_money(role, won=won, open_=open_, total=total))
            )

        summed = (
            "monthly_billing_won",
            "monthly_profit_won",
            "monthly_profit_open",
            "hiring_fees_won",
            "hiring_fees_open",
            "project_profit",
        )
        out: dict[uuid.UUID, dict[str, Any]] = {}
        for req_id, pairs in by_req.items():
            row: dict[str, Any] = {"has_rates": any(m["has_rates"] for _, m in pairs)}
            for key in summed:
                vals = [m[key] for _, m in pairs if m[key] is not None]
                # None, not 0, when nothing in this requirement could be
                # priced — the same rule the cards follow.
                row[key] = sum(vals) if vals else None
            if len(pairs) == 1:
                role, m = pairs[0]
                for key in ("profit_per_hour", "margin", "hiring_fee"):
                    row[key] = m[key]
                for key in rules.MONEY_FIELDS:
                    row[key] = getattr(role, key)
            else:
                for key in ("profit_per_hour", "margin", "hiring_fee", *rules.MONEY_FIELDS):
                    row[key] = None
            out[req_id] = row
        return out

    async def _req_rows(self, reqs: list[Requirement]) -> list[dict[str, Any]]:
        if not reqs:
            return []
        await self._fresh(reqs)
        ids = [r.id for r in reqs]
        pos_rows = (
            await self.session.execute(
                self._with_visible_roles(
                    select(
                        RequirementPosition.requirement_id, RequirementPosition.outcome, func.count()
                    )
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.requirement_id.in_(ids)),
                    RequirementPosition.role_id,
                ).group_by(RequirementPosition.requirement_id, RequirementPosition.outcome)
            )
        ).all()
        counts: dict[uuid.UUID, dict[str, int]] = {}
        for rid, outcome, n in pos_rows:
            counts.setdefault(rid, {"open": 0, "won": 0, "lost": 0})[outcome] = int(n)
        users = await self._user_names({r.owner_user_id for r in reqs})
        contacts = await self._contact_names({r.hiring_manager_contact_id for r in reqs})
        accounts = await self._account_names({r.account_id for r in reqs})
        lead_names = {}
        lead_ids = {r.lead_id for r in reqs if r.lead_id}
        if lead_ids:
            lead_names = {
                i: s
                for i, s in (
                    await self.session.execute(
                        select(Lead.id, Lead.subject)
                        .where(Lead.org_id == self.org_id)
                        .where(Lead.id.in_(lead_ids))
                    )
                ).all()
            }
        # How many ROLES each requirement holds (0104). One grouped query for
        # the whole page, not one per row: the list is the place an N+1 costs
        # most, and the grid needs this to say "3 roles" without fetching each
        # requirement's detail.
        role_counts = {
            rid: int(n)
            for rid, n in (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementRole.requirement_id, func.count(RequirementRole.id))
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id.in_(ids)),
                        RequirementRole.id,
                    ).group_by(RequirementRole.requirement_id)
                )
            ).all()
        }
        money_by_req = await self._req_money_by_requirement(ids)
        out = []
        for r in reqs:
            c = counts.get(r.id, {"open": 0, "won": 0, "lost": 0})
            total = c["open"] + c["won"] + c["lost"]
            decided = c["won"] + c["lost"]
            out.append(
                {
                    "id": r.id,
                    "short_id": r.short_id,
                    "title": r.title,
                    "roles_total": role_counts.get(r.id, 0),
                    "staffing_type": r.staffing_type,
                    "staffing_type_label": rules.label_of(rules.STAFFING_TYPES, r.staffing_type),
                    "staffing_type_short": rules.label_of(
                        rules.STAFFING_TYPE_SHORT, r.staffing_type
                    ),
                    "start_date": r.start_date,
                    "duration_months": r.duration_months,
                    "status": r.status,
                    "account_id": r.account_id,
                    "account_name": accounts.get(r.account_id),
                    "lead_id": r.lead_id,
                    "lead_subject": lead_names.get(r.lead_id),
                    "hiring_manager_contact_id": r.hiring_manager_contact_id,
                    "hiring_manager_name": contacts.get(r.hiring_manager_contact_id),
                    "owner_user_id": r.owner_user_id,
                    "owner_name": users.get(r.owner_user_id),
                    "location": r.location,
                    "work_mode": r.work_mode,
                    "skills": r.skills,
                    "description": r.description,
                    "positions_total": total,
                    "positions_open": c["open"],
                    "positions_won": c["won"],
                    "positions_lost": c["lost"],
                    "fill_rate": round(c["won"] / decided, 4) if decided else None,
                    "created_at": r.created_at,
                    "updated_at": r.updated_at,
                    "closed_at": r.closed_at,
                    # Stage (0101): set by the owner; Closed is the status.
                    "stage": (stage := rules.effective_stage(r.stage, r.status)),
                    "stage_label": rules.STAGE_LABELS[stage],
                    "next_stage": rules.next_stage(stage),
                    # Money (0101): the rates the type uses, and what they
                    # earn — every figure from the Formula Library.
                    **{f: _f(getattr(r, f)) for f in rules.MONEY_FIELDS},
                    # Summed from the ROLES, which is where rates live, so a
                    # row equals the cards that drill into it.
                    **_floats(money_by_req.get(r.id, {})),
                }
            )
        if self.actor.role == RECRUITER and out:
            # The row's stage and status are rolled up from the recruiter's
            # OWN roles - the engagement's other roles are not theirs to see,
            # and "Offer" on the row while their role is Sourcing says so.
            mine: dict[uuid.UUID, list[tuple[str, str]]] = {}
            for rid, stage_, status_ in (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementRole.requirement_id, RequirementRole.stage, RequirementRole.status)
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id.in_(ids)),
                        RequirementRole.id,
                    )
                )
            ).all():
                mine.setdefault(rid, []).append((stage_, status_))
            for row in out:
                pairs = mine.get(row["id"])
                if not pairs:
                    continue
                status = rules.rollup_status([st for _, st in pairs])
                rolled = rules.rollup_stage([sg for sg, st in pairs if st == "open"], [sg for sg, _ in pairs])
                stage = rules.effective_stage(rolled, status)
                row.update(status=status, stage=stage, stage_label=rules.STAGE_LABELS[stage],
                           next_stage=rules.next_stage(stage))
        return out

    @staticmethod
    def _req_money(r: Any, *, won: int, open_: int, total: int) -> dict[str, Any]:
        """ONE requirement's money, from its rates and seat counts. `r` is a
        Requirement or a row carrying the same attribute names."""
        return rf.staffing_requirement_money(
            r.staffing_type,
            bill_rate=r.bill_rate,
            pay_rate=r.pay_rate,
            vms_fee_pct=r.vms_fee_pct,
            salary=r.salary,
            fee_pct=r.fee_pct,
            project_value=r.project_value,
            project_cost=r.project_cost,
            duration_months=r.duration_months,
            won=won,
            open_=open_,
            total=total,
        )

    async def _money_by(
        self, key_col: Any, *conds: Any, won_since: datetime | None = None
    ) -> dict[Any, dict[str, Any]]:
        """Money roll-ups grouped by `key_col` (account, hiring manager,
        owner, or one constant for "everything in scope").

        Sums each requirement's money (`_req_money`) — the SAME per-row figure
        the Requirements list shows, so a card's total always equals the sum
        of the rows its drill-down lists. `won_since` counts only seats won
        from that moment (the leaderboard's period); open seats are always
        "as of now"."""
        # Rates live on the ROLE since 0104 — a program manager does not cost
        # what a QA costs — so the unit of money is a role, not a requirement.
        # The grouping key is still a requirement column (account, hiring
        # manager, owner), which is why this joins rather than querying roles
        # alone: the scope and the key both belong to the parent.
        cols = [
            key_col.label("k"),
            Requirement.id.label("req_id"),
            RequirementRole.id.label("role_id"),
            RequirementRole.staffing_type,
            RequirementRole.duration_months,
            *[getattr(RequirementRole, f) for f in rules.MONEY_FIELDS],
        ]
        stmt = (await self._reqs_q(*cols)).join(
            RequirementRole, RequirementRole.requirement_id == Requirement.id
        )
        for c in conds:
            stmt = stmt.where(c)
        stmt = self._with_visible_roles(stmt, RequirementRole.id)
        roles = (await self.session.execute(stmt)).all()
        if not roles:
            return {}
        role_ids = [r.role_id for r in roles]
        won_expr = func.count(RequirementPosition.id).filter(RequirementPosition.outcome == "won")
        if won_since is not None:
            won_expr = func.count(RequirementPosition.id).filter(
                RequirementPosition.outcome == "won", RequirementPosition.decided_at >= won_since
            )
        seat_rows = (
            await self.session.execute(
                select(
                    RequirementPosition.role_id,
                    func.count(RequirementPosition.id),
                    func.count(RequirementPosition.id).filter(
                        RequirementPosition.outcome == "open"
                    ),
                    won_expr,
                )
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.role_id.in_(role_ids))
                .group_by(RequirementPosition.role_id)
            )
        ).all()
        seats = {rid: (int(t), int(o), int(w)) for rid, t, o, w in seat_rows}
        out: dict[Any, dict[str, Any]] = {}
        for r in roles:
            total, open_, won = seats.get(r.role_id, (0, 0, 0))
            m = self._req_money(r, won=won, open_=open_, total=total)
            acc = out.setdefault(r.k, _empty_money())
            acc["roles"] += 1
            # Requirements are COUNTED DISTINCTLY: one engagement with four
            # roles is one requirement on a card, not four.
            acc["_req_ids"].add(r.req_id)
            acc["requirements"] = len(acc["_req_ids"])
            if not m["has_rates"]:
                acc["without_rates"] += 1
            for k in _MONEY_SUMS:
                if m[k] is not None:
                    acc[k] += m[k]
                    acc["known"][k] += 1
                elif rules.money_sum_applicable(r.staffing_type, k):
                    # Applicable to this type and absent: unknown, not zero.
                    # Catches "no rates yet" AND the priced SOW with no
                    # duration, which has_rates=True hid from `without_rates`.
                    acc["unknown"][k] += 1
        return out

    async def _lead_est_by(self, key_col: Any, *conds: Any) -> dict[Any, dict[str, Any]]:
        """The OPEN leads' estimates grouped by `key_col` — the same per-lead
        figure the Leads list shows (`_lead_estimate`)."""
        stmt = (
            await self._leads_q(
                key_col.label("k"),
                Lead.staffing_type,
                Lead.estimated_positions,
                *[getattr(Lead, f"est_{f}") for f in rules.LEAD_MONEY_FIELDS],
            )
        ).where(Lead.status.in_(self._ACTIVE_LEAD))
        for c in conds:
            stmt = stmt.where(c)
        out: dict[Any, dict[str, Any]] = {}
        for row in (await self.session.execute(stmt)).all():
            e = self._lead_estimate(row)  # same attribute names as a Lead
            acc = out.setdefault(row.k, _empty_lead_est())
            acc["open_leads"] += 1
            if all(e[k] is None for k in _LEAD_SUMS):
                acc["without_estimate"] += 1
            for k in _LEAD_SUMS:
                if e[k] is not None:
                    acc[k] += e[k]
                    acc["known"][k] += 1
                elif rules.lead_sum_applicable(row.staffing_type, k):
                    acc["unknown"][k] += 1
        return out

    def money_preview(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """The live profit a form shows while rates are typed — each row as if
        all its positions were filled, plus the total. Pure arithmetic over
        what was sent (nothing is read or written), from the Formula Library,
        so the browser never re-implements a formula."""
        self._assert_staffing()
        out = []
        tot = {
            "monthly_profit": Decimal("0"),
            "hiring_fees": Decimal("0"),
            "project_profit": Decimal("0"),
        }
        for r in rows:
            n = int(r.get("positions") or 1)
            m = rf.staffing_requirement_money(
                r.get("staffing_type"),
                **{f: r.get(f) for f in rules.MONEY_FIELDS},
                duration_months=r.get("duration_months"),
                won=0,
                open_=n,
                total=n,
            )
            row = {
                "has_rates": m["has_rates"],
                "profit_per_hour": m["profit_per_hour"],
                "margin": m["margin"],
                "hiring_fee": m["hiring_fee"],
                "project_profit": m["project_profit"],
                "monthly_profit": m["monthly_profit_open"],
                "hiring_fees": m["hiring_fees_open"],
            }
            for k, src in (
                ("monthly_profit", "monthly_profit"),
                ("hiring_fees", "hiring_fees"),
                ("project_profit", "project_profit"),
            ):
                if row[src] is not None:
                    tot[k] += row[src]
            out.append(_floats(row))
        return {"rows": out, "total": _floats(tot)}

    async def money_overview(self) -> dict[str, Any]:
        """Everything in scope: won money, possible money on open
        requirements and on open leads."""
        reqs = (await self._money_by(Requirement.org_id)).get(self.org_id, _empty_money())
        leads = (await self._lead_est_by(Lead.org_id)).get(self.org_id, _empty_lead_est())
        return _money_with_leads(reqs, leads)

    async def requirement_for_activity(self, req_id: uuid.UUID) -> Requirement:
        """The requirement an activity is being logged on — the SAME scoped
        read as the requirement page (404 when the actor cannot see it)."""
        self._assert_staffing()
        return await self._get_req(req_id)

    async def get_requirement(self, req_id: uuid.UUID) -> dict[str, Any]:
        self._assert_staffing()
        req = await self._get_req(req_id)
        row = (await self._req_rows([req]))[0]
        positions = (
            (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementPosition)
                        .where(RequirementPosition.org_id == self.org_id)
                        .where(RequirementPosition.requirement_id == req.id),
                        RequirementPosition.role_id,
                    ).order_by(RequirementPosition.seq)
                )
            )
            .scalars()
            .all()
        )
        deciders = await self._user_names({p.decided_by_user_id for p in positions})
        numbers = rules.position_numbers((p.id, p.role_id, p.seq) for p in positions)
        row["positions"] = [
            {
                "id": p.id,
                "seq": p.seq,
                # What screens SHOW: the number within its role (1, 2, 3...).
                "number": numbers.get(p.id),
                "role_id": p.role_id,
                "outcome": p.outcome,
                "outcome_reason": p.outcome_reason,
                "decided_by_name": deciders.get(p.decided_by_user_id),
                "decided_at": p.decided_at,
                # 0113: a won seat's dates; a lost seat's countable reason.
                "start_date": p.start_date,
                "end_date": p.end_date,
                "loss_reason": p.loss_reason,
                "loss_reason_label": _LOSS_LABELS.get(p.loss_reason or ""),
            }
            for p in positions
        ]
        # The ROLES this requirement is made of (0104). Each carries its own
        # stage, rates and seats, and its own money — computed from THIS
        # role's type and rates, not the requirement's, because that is where
        # they live now.
        roles = list(
            (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementRole)
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id == req.id),
                        RequirementRole.id,
                    ).order_by(RequirementRole.seq)
                )
            )
            .scalars()
            .all()
        )
        by_role: dict[uuid.UUID, list[Any]] = {}
        for pos in positions:
            by_role.setdefault(pos.role_id, []).append(pos)
        assignees = await self._assignments_for([r.id for r in roles])
        handoff = await self._handoff_dates([r.id for r in roles])
        from src.services.staffing_ramp_service import StaffingRampService

        ramp_svc = StaffingRampService(self.session, self.actor)
        event_summary = await ramp_svc.role_event_summary(req.id)
        row["roles"] = []
        for role in roles:
            seats = by_role.get(role.id, [])
            counts = rules.count_seats([p.outcome for p in seats])
            row["roles"].append(
                {
                    "id": role.id,
                    "seq": role.seq,
                    "title": role.title,
                    "staffing_type": role.staffing_type,
                    "stage": rules.effective_stage(role.stage, role.status),
                    "status": role.status,
                    "closed_at": role.closed_at,
                    "start_date": role.start_date,
                    "duration_months": role.duration_months,
                    "skills": role.skills,
                    "work_mode": role.work_mode,
                    "location": role.location,
                    "description": role.description,
                    "positions": {
                        "total": counts.total,
                        "open": counts.open,
                        "won": counts.won,
                        "lost": counts.lost,
                    },
                    "position_ids": [p.id for p in seats],
                    #: Who is WORKING this role (0105) — not who closed a
                    #: seat, which is on the position itself.
                    "assignees": assignees.get(role.id, []),
                    #: 0113 — the day the first recruiter was put on this role
                    #: (the client's "recruiting handoff"); None until someone is.
                    "handoff_on": handoff.get(role.id),
                    #: 0113 — submittals and interviews, counted from their log.
                    "events": event_summary.get(
                        role.id,
                        {
                            "submittals": 0,
                            "interviews": 0,
                            "interviews_scheduled": 0,
                            "last_submittal_on": None,
                            "last_interview_on": None,
                        },
                    ),
                    **_floats({f: getattr(role, f) for f in rules.MONEY_FIELDS}),
                    **_floats(
                        self._req_money(role, won=counts.won, open_=counts.open, total=counts.total)
                    ),
                    #: 0113 — GP per week for one seat (T&M, Enterprise only).
                    "profit_per_week": _f(
                        rf.staffing_profit_per_week(
                            role.staffing_type, role.bill_rate, role.pay_rate, role.vms_fee_pct
                        )
                    ),
                }
            )
        row["role_events"] = await ramp_svc.role_events(req.id)
        if self.actor.role == RECRUITER:
            seen = {r.id for r in roles}
            row["role_events"] = [e for e in row["role_events"] if e["role_id"] in seen]
        # Each position's LATEST step (0114) — newest first above, so the first
        # entry naming a seat is its latest. Nothing logged ⇒ None.
        latest: dict[Any, dict[str, Any]] = {}
        for ev in row["role_events"]:
            pid = ev.get("position_id")
            if pid and pid not in latest:
                latest[pid] = {
                    "kind": ev["kind"],
                    "interview_round": ev["interview_round"],
                    "label": ev["progress_label"],
                    "occurred_on": ev["occurred_on"],
                }
        for p in row["positions"]:
            p["progress"] = latest.get(p["id"])
        row["history"] = self._only_visible_history(
            await self._history("requirements", req.id),
            {str(r.id) for r in roles},
            {str(p.id) for p in positions},
        )
        # The (i) on the profit / hiring-fee card: the working behind the
        # number, from the Formula Library (results = the card's own figures).
        row["money_working"] = rf.staffing_requirement_working(
            req.staffing_type,
            **{f: getattr(req, f) for f in rules.MONEY_FIELDS},
            duration_months=req.duration_months,
            won=row["positions_won"],
            open_=row["positions_open"],
            total=row["positions_total"],
        )
        return row

    def _only_visible_history(
        self, rows: list[dict[str, Any]], role_ids: set[str], position_ids: set[str]
    ) -> list[dict[str, Any]]:
        """Drop audit lines about a role or position the reader cannot see
        (a recruiter, 2026-12-10). A line naming neither is about the
        opportunity itself and stays."""
        if self.actor.role != RECRUITER:
            return rows
        out = []
        for r in rows:
            ctx = r.get("context") or {}
            rid, pid = ctx.get("role_id"), ctx.get("position_id")
            if rid and str(rid) not in role_ids:
                continue
            if pid and str(pid) not in position_ids:
                continue
            out.append(r)
        return out

    async def _history(self, entity_type: str, entity_id: uuid.UUID) -> list[dict[str, Any]]:
        rows = (
            (
                await self.session.execute(
                    select(AuditLog)
                    .where(AuditLog.org_id == self.org_id)
                    .where(AuditLog.entity_type == entity_type)
                    .where(AuditLog.entity_id == entity_id)
                    .order_by(AuditLog.created_at.desc())
                    .limit(50)
                )
            )
            .scalars()
            .all()
        )
        names = await self._user_names({r.user_id for r in rows})
        return [
            {
                "action": r.action,
                "context": r.context or {},
                "actor_name": names.get(r.user_id),
                "at": r.created_at,
            }
            for r in rows
        ]

    async def update_requirement(
        self, req_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict[str, Any]:
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        prior: dict[str, Any] = {}
        if "title" in changes and changes["title"] is not None:
            t = changes["title"].strip()
            if not t:
                raise Validation("Give the opportunity a name.", details={"field": "title"})
            if t != req.title:
                prior["title"] = req.title
                req.title = t
        if "staffing_type" in changes:
            v = changes["staffing_type"]
            if v not in rules.STAFFING_TYPES:
                raise Validation("Pick the opportunity type.", details={"field": "staffing_type"})
            if v != req.staffing_type:
                prior["staffing_type"] = req.staffing_type
                req.staffing_type = v
        if "work_mode" in changes:
            v = changes["work_mode"]
            if v is not None and v not in rules.WORK_MODES:
                raise Validation("Pick onsite, hybrid or remote.", details={"field": "work_mode"})
            if v != req.work_mode:
                prior["work_mode"] = req.work_mode
                req.work_mode = v
        if "start_date" in changes:
            v = _as_date(changes["start_date"])
            if v != req.start_date:
                prior["start_date"] = str(req.start_date) if req.start_date else None
                req.start_date = v
        if "duration_months" in changes:
            v = changes["duration_months"]
            if v is not None and not (1 <= int(v) <= 120):
                raise Validation(
                    "Duration must be between 1 and 120 months.",
                    details={"field": "duration_months"},
                )
            if v != req.duration_months:
                prior["duration_months"] = req.duration_months
                req.duration_months = v
        for f in ("location", "skills", "description"):
            if f in changes:
                v = (changes[f] or "").strip() or None
                if v != getattr(req, f):
                    prior[f] = getattr(req, f)
                    setattr(req, f, v)
        if "hiring_manager_contact_id" in changes:
            v = changes["hiring_manager_contact_id"]
            if v is not None:
                await self._assert_hiring_manager(v, req.account_id)
            if v != req.hiring_manager_contact_id:
                prior["hiring_manager_contact_id"] = (
                    str(req.hiring_manager_contact_id) if req.hiring_manager_contact_id else None
                )
                req.hiring_manager_contact_id = v
        if (
            ("hiring_manager_contact_id" in prior or "staffing_type" in prior)
            and req.hiring_manager_contact_id is None
            and rules.needs_hiring_manager([req.staffing_type])
        ):
            # Removing the hiring manager, or switching away from Enterprise
            # without one, would leave a confirmed need nobody confirmed.
            raise Validation(
                rules.HIRING_MANAGER_REQUIRED_MSG,
                details={"field": "hiring_manager_contact_id", "code": "hiring_manager_required"},
            )
        money_in = {f: changes[f] for f in rules.MONEY_FIELDS if f in changes}
        if money_in or "staffing_type" in prior:
            # Rates may change (a client renegotiates); a TYPE change also
            # clears the rates the new type doesn't use.
            allowed = rules.money_fields_for(req.staffing_type)
            clean = _clean_money(money_in, allowed)
            for f in rules.MONEY_FIELDS:
                if f in allowed and f not in money_in:
                    continue
                new = clean.get(f) if f in allowed else None
                old = getattr(req, f)
                if new != old:
                    prior[f] = old
                    setattr(req, f, new)
        # A SINGLE-role requirement edits its role too (0104).
        #
        # This form still collects type, rates, skills, location, work mode
        # and dates, and those are role data now — the detail page reads them
        # off the role. Writing them only to the requirement made editing a
        # rate look like a no-op: saved, audited, and invisible.
        #
        # Only when there is exactly ONE role. With several, "the type" and
        # "the rate" of the requirement are not a thing, and guessing which
        # role the user meant is the failure `set_requirement_stage` already
        # refuses to commit. Those are edited per role.
        role_fields = (
            "title",
            "staffing_type",
            "skills",
            "work_mode",
            "location",
            "start_date",
            "duration_months",
            *rules.MONEY_FIELDS,
        )
        touched_role_data = [f for f in role_fields if f in prior]
        if touched_role_data:
            roles = list(
                (
                    await self.session.execute(
                        select(RequirementRole)
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id == req.id)
                    )
                )
                .scalars()
                .all()
            )
            if len(roles) == 1:
                role = roles[0]
                for f in touched_role_data:
                    setattr(role, f, getattr(req, f))
                await self.session.flush()
                await self.write_audit(
                    action="staffing.role_updated",
                    entity_type="requirements",
                    entity_id=req.id,
                    context={
                        "role_id": str(role.id),
                        "title": role.title,
                        "reason": "sole_role_follows_requirement",
                        "fields": touched_role_data,
                    },
                )

        if prior:
            await self.session.flush()
            await self.write_audit(
                action="staffing.requirement_updated",
                entity_type="requirements",
                entity_id=req.id,
                context={
                    "prior": {k: (str(v) if v is not None else None) for k, v in prior.items()}
                },
            )
        return await self.get_requirement(req.id)

    async def add_role(
        self,
        req_id: uuid.UUID,
        *,
        title: str,
        staffing_type: str,
        positions: int,
        start_date: Any = None,
        duration_months: int | None = None,
        skills: str | None = None,
        work_mode: str | None = None,
        location: str | None = None,
        description: str | None = None,
        money: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a ROLE to an existing requirement, with its own seats.

        This is what the three-level model is FOR. Srikanth, 2026-11-30: a
        mainframe modernization "requires QA, requires program manager,
        requires mainframe developer, requires functional analyst... bunch of
        different roles are going to be needed."

        Validated with the same rules as a requirement's first role — one
        `validate_requirement` call, not a second copy — so a role added later
        cannot carry a title, type or seat count that the create form would
        have refused.
        """
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")

        problems = rules.validate_requirement_input(
            title=title, staffing_type=staffing_type, positions=positions
        )
        if problems:
            field, msg = problems[0]
            raise Validation(msg, details={"field": field})
        if work_mode is not None and work_mode not in rules.WORK_MODES:
            raise Validation("Pick onsite, hybrid or remote.", details={"field": "work_mode"})
        if duration_months is not None and not (1 <= int(duration_months) <= 120):
            raise Validation(
                "Duration must be between 1 and 120 months.",
                details={"field": "duration_months"},
            )
        rates = _clean_money(money or {}, rules.money_fields_for(staffing_type))

        next_seq = (
            int(
                (
                    await self.session.execute(
                        select(func.coalesce(func.max(RequirementRole.seq), 0))
                        .where(RequirementRole.org_id == self.org_id)
                        .where(RequirementRole.requirement_id == req.id)
                    )
                ).scalar_one()
            )
            + 1
        )
        # Seat numbering continues across the whole requirement, so "Position
        # 7" means one thing on the page no matter which role it belongs to.
        next_pos = int(
            (
                await self.session.execute(
                    select(func.coalesce(func.max(RequirementPosition.seq), 0))
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.requirement_id == req.id)
                )
            ).scalar_one()
        )

        role = RequirementRole(
            org_id=self.org_id,
            requirement_id=req.id,
            seq=next_seq,
            title=title.strip(),
            staffing_type=staffing_type,
            stage="open",
            status="open",
            location=(location or "").strip() or None,
            work_mode=work_mode,
            skills=(skills or "").strip() or None,
            description=(description or "").strip() or None,
            start_date=_as_date(start_date),
            duration_months=duration_months,
            **rates,
        )
        self.session.add(role)
        await self.session.flush()
        for i in range(1, int(positions) + 1):
            self.session.add(
                RequirementPosition(
                    org_id=self.org_id,
                    requirement_id=req.id,
                    role_id=role.id,
                    seq=next_pos + i,
                    outcome="open",
                )
            )
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_added",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "role_id": str(role.id),
                "title": role.title,
                "staffing_type": staffing_type,
                "positions": positions,
                "rates": {k: str(v) for k, v in rates.items() if v is not None},
            },
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def update_role(
        self, req_id: uuid.UUID, role_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict[str, Any]:
        """Edit one role. Only the fields sent are touched.

        A TYPE change clears the rates of the type being left behind — a
        stale salary must not price a T&M role — exactly as it does on a
        requirement and on a lead. That rule lives in one place
        (`money_fields_for` + `_clean_money`) and is applied here rather than
        restated.
        """
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        role = await self._get_role(req, role_id)

        prior: dict[str, Any] = {}
        if "title" in changes:
            title = str(changes["title"] or "").strip()
            if not title:
                raise Validation("Give the requirement a name.", details={"field": "title"})
            if title != role.title:
                prior["title"] = role.title
                role.title = title
        if "staffing_type" in changes and changes["staffing_type"] != role.staffing_type:
            stype = str(changes["staffing_type"])
            if stype not in rules.STAFFING_TYPES:
                raise Validation("Pick an opportunity type.", details={"field": "staffing_type"})
            prior["staffing_type"] = role.staffing_type
            role.staffing_type = stype
        for f in ("skills", "description", "location"):
            if f in changes:
                new = str(changes[f] or "").strip() or None
                if new != getattr(role, f):
                    prior[f] = getattr(role, f)
                    setattr(role, f, new)
        if "work_mode" in changes:
            wm = changes["work_mode"] or None
            if wm is not None and wm not in rules.WORK_MODES:
                raise Validation("Pick onsite, hybrid or remote.", details={"field": "work_mode"})
            if wm != role.work_mode:
                prior["work_mode"] = role.work_mode
                role.work_mode = wm
        if "start_date" in changes:
            sd = _as_date(changes["start_date"])
            if sd != role.start_date:
                prior["start_date"] = str(role.start_date) if role.start_date else None
                role.start_date = sd
        if "duration_months" in changes:
            dm = changes["duration_months"]
            if dm is not None and not (1 <= int(dm) <= 120):
                raise Validation(
                    "Duration must be between 1 and 120 months.",
                    details={"field": "duration_months"},
                )
            if dm != role.duration_months:
                prior["duration_months"] = role.duration_months
                role.duration_months = dm

        # Money last, so it is cleaned against the type this role ENDS UP with.
        money = {f: changes[f] for f in rules.MONEY_FIELDS if f in changes}
        allowed = rules.money_fields_for(role.staffing_type)
        if money or "staffing_type" in prior:
            clean = _clean_money(money, allowed)
            for f in rules.MONEY_FIELDS:
                new = clean.get(f) if f in allowed else None
                if f in allowed and f not in money and "staffing_type" not in prior:
                    continue  # not sent, type unchanged ⇒ leave it alone
                if new != getattr(role, f):
                    prior[f] = str(getattr(role, f)) if getattr(role, f) is not None else None
                    setattr(role, f, new)

        if not prior:
            return await self.get_requirement(req.id)
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_updated",
            entity_type="requirements",
            entity_id=req.id,
            context={"role_id": str(role.id), "title": role.title, "prior": prior},
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def remove_role(self, req_id: uuid.UUID, role_id: uuid.UUID) -> dict[str, Any]:
        """Delete a role that has NOT been worked, and its open seats.

        Refused once any seat is decided: a won seat is somebody's placement
        and sits in the leaderboard, a lost one is a record of what was tried.
        Deleting either would rewrite history to tidy a screen. A role that
        has started is CLOSED (decide its seats), never removed.

        Refused for the last role, too — a requirement with no roles has no
        work in it, and `rollup_status` would report it open forever.
        """
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        role = await self._get_role(req, role_id)

        decided = int(
            (
                await self.session.execute(
                    select(func.count(RequirementPosition.id))
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.role_id == role.id)
                    .where(RequirementPosition.outcome != "open")
                )
            ).scalar_one()
        )
        if decided:
            raise Conflict(
                f"{decided} position{'' if decided == 1 else 's'} on this requirement "
                "already won or lost. Close the requirement instead — deleting it would "
                "erase placements that count on the leaderboard.",
                details={"code": "role_has_decisions", "decided": decided},
            )
        remaining = int(
            (
                await self.session.execute(
                    select(func.count(RequirementRole.id))
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.requirement_id == req.id)
                )
            ).scalar_one()
        )
        if remaining <= 1:
            raise Conflict(
                "An opportunity needs at least one requirement. Delete the opportunity "
                "itself if the whole engagement is gone.",
                details={"code": "last_role"},
            )

        title = role.title
        await self.session.delete(role)  # seats CASCADE with it
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_removed",
            entity_type="requirements",
            entity_id=req.id,
            context={"role_id": str(role_id), "title": title},
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def assign_role(
        self, req_id: uuid.UUID, role_id: uuid.UUID, user_ids: list[uuid.UUID]
    ) -> dict[str, Any]:
        """Put people on a role — the whole set, not a delta.

        The caller sends who should be on it; this adds the new ones and
        removes the rest. A PATCH-style "add one" would make the screen's
        checkbox list two round trips and let the two drift, and the thing a
        user is actually expressing is "these people".

        Several recruiters on one role is normal, not an error: Srikanth,
        "one position gets assigned to multiple recruiters".
        """
        from src.models.requirement import RoleAssignment

        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        role = await self._get_role(req, role_id)

        wanted = set(user_ids)
        for uid in sorted(wanted):
            # Same guard as owning a record: an active person, in this org,
            # in this division. Assigning across the partition would hand
            # somebody work they can never open.
            await self._assert_staffing_owner(uid)

        existing = {
            a.user_id: a
            for a in (
                await self.session.execute(
                    select(RoleAssignment)
                    .where(RoleAssignment.org_id == self.org_id)
                    .where(RoleAssignment.role_id == role.id)
                )
            )
            .scalars()
            .all()
        }
        added = sorted(wanted - set(existing))
        removed = sorted(set(existing) - wanted)
        for uid in added:
            self.session.add(
                RoleAssignment(
                    org_id=self.org_id,
                    role_id=role.id,
                    user_id=uid,
                    assigned_by_user_id=self.actor.user_id,
                )
            )
        for uid in removed:
            await self.session.delete(existing[uid])
        if not added and not removed:
            return await self.get_requirement(req.id)
        await self.session.flush()
        names = await self._user_names(set(added) | set(removed))
        await self.write_audit(
            action="staffing.role_assigned",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "role_id": str(role.id),
                "title": role.title,
                "added": [names.get(u, str(u)) for u in added],
                "removed": [names.get(u, str(u)) for u in removed],
            },
        )
        return await self.get_requirement(req.id)

    async def _seed_role_team(self, req: Requirement, role: RequirementRole, user_ids: list[Any]) -> None:
        """Put the chosen people on a role as it is CREATED (Close Won, 2026-12-10).

        The same guard and the same audit as `assign_role` (the Team dialog):
        each person must be an active Staffing user of this org, and the row
        written is `staffing.role_assigned`, so "Working this role" set at
        conversion and set later read the same in the history."""
        from src.models.requirement import RoleAssignment

        ids = [uuid.UUID(str(u)) for u in user_ids]
        for uid in ids:
            await self._assert_staffing_owner(uid)
        for uid in ids:
            self.session.add(
                RoleAssignment(
                    org_id=self.org_id, role_id=role.id, user_id=uid,
                    assigned_by_user_id=self.actor.user_id,
                )
            )
        await self.session.flush()
        names = await self._user_names(set(ids))
        await self.write_audit(
            action="staffing.role_assigned",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "role_id": str(role.id), "title": role.title,
                "added": [names.get(u, str(u)) for u in ids], "removed": [],
            },
        )

    async def _assignments_for(
        self, role_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """role_id -> the people on it. ONE query for a whole requirement."""
        from src.models.requirement import RoleAssignment

        if not role_ids:
            return {}
        rows = (
            await self.session.execute(
                select(RoleAssignment.role_id, RoleAssignment.user_id)
                .where(RoleAssignment.org_id == self.org_id)
                .where(RoleAssignment.role_id.in_(role_ids))
            )
        ).all()
        names = await self._user_names({u for _, u in rows})
        out: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for rid, uid in rows:
            out.setdefault(rid, []).append({"user_id": uid, "name": names.get(uid)})
        for v in out.values():
            v.sort(key=lambda a: (a["name"] or ""))
        return out

    async def _handoff_dates(self, role_ids: list[uuid.UUID]) -> dict[uuid.UUID, date]:
        """role_id -> the day its FIRST recruiter was assigned (0113). Read
        from the assignment rows that exist; nothing new is stored."""
        from src.models.requirement import RoleAssignment

        if not role_ids:
            return {}
        rows = (
            await self.session.execute(
                select(RoleAssignment.role_id, func.min(RoleAssignment.created_at))
                .where(RoleAssignment.org_id == self.org_id)
                .where(RoleAssignment.role_id.in_(role_ids))
                .group_by(RoleAssignment.role_id)
            )
        ).all()
        return {rid: at.astimezone(UTC).date() for rid, at in rows if at}

    async def _get_role(self, req: Requirement, role_id: uuid.UUID) -> RequirementRole:
        role = (
            await self.session.execute(
                select(RequirementRole)
                .where(RequirementRole.org_id == self.org_id)
                .where(RequirementRole.requirement_id == req.id)
                .where(RequirementRole.id == role_id)
            )
        ).scalar_one_or_none()
        if role is None:
            # The same 404 whether it does not exist or belongs to another
            # requirement — never a different answer that confirms a row
            # exists somewhere out of reach.
            raise NotFound("Requirement not found.")
        return role

    async def set_requirement_stage(
        self, req_id: uuid.UUID, stage: str, *, role_id: uuid.UUID | None = None
    ) -> dict[str, Any]:
        """The owner moves a ROLE along: Open → Sourcing → Submitted →
        Interviewing → Offer. Any of those may be picked (a step back fixes a
        mis-click); Closed may not — it follows the positions.

        Stage lives on the role since 0104, so this needs to know WHICH role.
        When a requirement has exactly one — every requirement the create form
        makes today — that is unambiguous and `role_id` may be omitted. With
        several it is REFUSED rather than guessed: silently moving the first
        role, or all of them, would be a decision the caller did not make and
        could not see. The message names the roles so the caller can pick.
        """
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        roles = list(
            (
                await self.session.execute(
                    select(RequirementRole)
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.requirement_id == req.id)
                    .order_by(RequirementRole.seq)
                )
            )
            .scalars()
            .all()
        )
        if role_id is not None:
            role = next((r for r in roles if r.id == role_id), None)
            if role is None:
                raise NotFound("Requirement not found on this opportunity.")
        elif len(roles) == 1:
            role = roles[0]
        elif not roles:
            raise Conflict(
                "This opportunity has no requirements, which should be impossible.",
                details={"code": "requirement_without_roles"},
            )
        else:
            raise Validation(
                "This opportunity has several requirements, each with its own stage. "
                "Say which requirement is moving.",
                details={
                    "field": "role_id",
                    "code": "role_required",
                    "roles": [{"id": str(r.id), "title": r.title} for r in roles],
                },
            )
        if stage not in rules.REQUIREMENT_STAGES:
            raise Validation(
                "Pick Open, Sourcing, Submitted, Interviewing or Offer. An opportunity closes "
                "by itself when every position is marked Won or Lost.",
                details={"field": "stage"},
            )
        if role.status == "closed":
            raise Conflict(
                "This requirement is closed — every position is decided. Reopen it to move " "it again.",
                details={"code": "requirement_closed"},
            )
        if stage != role.stage:
            prior = role.stage
            role.stage = stage
            await self.session.flush()
            await self.write_audit(
                action="staffing.role_stage_changed",
                entity_type="requirements",
                entity_id=req.id,
                context={
                    "role_id": str(role.id),
                    "title": role.title,
                    "from": prior,
                    "to": stage,
                },
            )
            # The requirement's own stage is a roll-up of its roles', so it
            # has to be recomputed when one of them moves. Without this the
            # list would keep showing the stage it had before.
            await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def reassign_requirement(
        self, req_id: uuid.UUID, owner_user_id: uuid.UUID
    ) -> dict[str, Any]:
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        await self._assert_staffing_owner(owner_user_id)
        if owner_user_id != req.owner_user_id:
            prior = req.owner_user_id
            req.owner_user_id = owner_user_id
            await self.session.flush()
            await self.write_audit(
                action="staffing.requirement_reassigned",
                entity_type="requirements",
                entity_id=req.id,
                context={"from": str(prior), "to": str(owner_user_id)},
            )
        return await self.get_requirement(req.id)

    async def _last_role(self, req: Requirement) -> RequirementRole:
        """The highest-seq role of a requirement.

        Every requirement has at least one (0104 backfilled them and
        `_create_requirement` makes one), so a missing role is a broken
        invariant and says so rather than returning None for a caller to
        trip over later.
        """
        role = (
            await self.session.execute(
                select(RequirementRole)
                .where(RequirementRole.org_id == self.org_id)
                .where(RequirementRole.requirement_id == req.id)
                .order_by(RequirementRole.seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if role is None:
            raise Conflict(
                "This opportunity has no requirements, which should be impossible.",
                details={"code": "requirement_without_roles", "requirement_id": str(req.id)},
            )
        return role

    async def _refresh_role_status(self, role: RequirementRole) -> None:
        """A role's status from its OWN seats, and its stage if it reopened.

        Stage lives on the role since 0104, so the reopen rule moved down with
        it: filling the last seat of the QA role must not drag the Program
        Manager role's stage backwards.
        """
        outcomes = (
            (
                await self.session.execute(
                    select(RequirementPosition.outcome)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.role_id == role.id)
                )
            )
            .scalars()
            .all()
        )
        new_status = rules.role_status(outcomes)
        if new_status == role.status:
            return
        role.status = new_status
        role.closed_at = datetime.now(UTC) if new_status == "closed" else None
        await self.session.flush()
        await self.write_audit(
            action="staffing.role_closed" if new_status == "closed" else "staffing.role_reopened",
            entity_type="requirements",
            entity_id=role.requirement_id,
            context={"role_id": str(role.id), "title": role.title, "status": new_status},
        )
        if new_status == "open":
            # Reopened: the open seat needs a new candidate, so a stage that
            # had reached Submitted / Interviewing / Offer goes back to
            # Sourcing. Won and lost seats are untouched.
            restart = rules.stage_after_reopen(role.stage)
            if restart != role.stage:
                prior = role.stage
                role.stage = restart
                await self.session.flush()
                await self.write_audit(
                    action="staffing.role_stage_changed",
                    entity_type="requirements",
                    entity_id=role.requirement_id,
                    context={
                        "role_id": str(role.id),
                        "from": prior,
                        "to": restart,
                        "reason": "reopened",
                    },
                )

    async def _refresh_status(self, req: Requirement) -> None:
        """Roll the whole requirement up: seats -> roles -> requirement.

        Two levels, two vocabularies, two functions — see
        `staffing_rules.rollup_status` for why they are not the same call
        twice. The roles are refreshed first because the requirement's answer
        is a function of theirs; doing it the other way round would read a
        role status that is one seat out of date.
        """
        roles = list(
            (
                await self.session.execute(
                    select(RequirementRole)
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.requirement_id == req.id)
                )
            )
            .scalars()
            .all()
        )
        for role in roles:
            await self._refresh_role_status(role)

        # The requirement's own `stage` is a SUMMARY of its roles' stages
        # (0104) — the least advanced role still being worked. It is stored so
        # the list can show one chip per requirement without loading every
        # role, and it is written only here, like `status`.
        rolled = rules.rollup_stage(
            [r.stage for r in roles if r.status == "open"], [r.stage for r in roles]
        )
        if rolled != req.stage:
            prior_stage = req.stage
            req.stage = rolled
            await self.session.flush()
            await self.write_audit(
                action="staffing.requirement_stage_changed",
                entity_type="requirements",
                entity_id=req.id,
                context={"from": prior_stage, "to": rolled, "reason": "rolled_up_from_roles"},
            )

        new_status = rules.rollup_status([r.status for r in roles])
        if new_status != req.status:
            req.status = new_status
            req.closed_at = datetime.now(UTC) if new_status == "closed" else None
            await self.session.flush()
            await self.write_audit(
                action="staffing.requirement_closed"
                if new_status == "closed"
                else "staffing.requirement_reopened",
                entity_type="requirements",
                entity_id=req.id,
                context={"status": new_status},
            )

    async def _position_label(self, pos: RequirementPosition) -> str:
        """The per-role number with its role: "Position 2 of .NET Developer"."""
        seats = (
            await self.session.execute(
                select(RequirementPosition.id, RequirementPosition.role_id, RequirementPosition.seq)
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.role_id == pos.role_id)
            )
        ).all()
        title = (
            await self.session.execute(
                select(RequirementRole.title)
                .where(RequirementRole.org_id == self.org_id)
                .where(RequirementRole.id == pos.role_id)
            )
        ).scalar_one_or_none()
        return rules.position_label(rules.position_numbers(seats).get(pos.id), title)

    async def _get_position(self, req: Requirement, position_id: uuid.UUID) -> RequirementPosition:
        pos = (
            await self.session.execute(
                select(RequirementPosition)
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.requirement_id == req.id)
                .where(RequirementPosition.id == position_id)
            )
        ).scalar_one_or_none()
        if pos is None:
            raise NotFound("Position not found.")
        return pos

    async def decide_position(
        self,
        req_id: uuid.UUID,
        position_id: uuid.UUID,
        *,
        outcome: str,
        reason: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        loss_reason: str | None = None,
    ) -> dict[str, Any]:
        """Record a seat as WON (we filled it) or LOST. Only an OPEN seat may be
        decided — changing a decided seat is a reopen, which has its own rules.

        WON carries the placement's dates (0113): the start (the weekly GP
        run-rate counts from it) and an end for every type that has one — T&M,
        Enterprise, SOW. A Full-Time hire is permanent and never has an end.
        Omitted, the start falls back to the role's start date, else today, and
        the end to start + the role's duration. LOST carries a countable
        loss reason (rate · competitor · client_hold · other); a note alone
        still works and files as "other"."""
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        if outcome not in ("won", "lost"):
            raise Validation("A position is either won or lost.", details={"field": "outcome"})
        pos = await self._get_position(req, position_id)
        if pos.outcome != "open":
            raise Conflict(
                f"{await self._position_label(pos)} is already {pos.outcome}. Reopen it to change the result.",
                details={"code": "position_decided"},
            )
        clean = (reason or "").strip() or None
        from src.services import staffing_ramp_rules as ramp

        if loss_reason is not None and loss_reason not in ramp.LOSS_REASONS:
            raise Validation(
                "Choose rate, competitor, client hold or other.", details={"field": "loss_reason"}
            )
        if outcome == "lost" and not clean and not loss_reason:
            raise Validation("Say why the position was lost.", details={"field": "loss_reason"})
        if outcome == "won":
            stype, role_start, months = (
                await self.session.execute(
                    select(
                        RequirementRole.staffing_type,
                        RequirementRole.start_date,
                        RequirementRole.duration_months,
                    )
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.id == pos.role_id)
                )
            ).one()
            permanent = stype == "full_time"
            if permanent and end_date is not None:
                raise Validation(
                    "A Full-Time hire is permanent, so it has no end date.",
                    details={"field": "end_date"},
                )
            start = start_date or role_start or datetime.now(UTC).date()
            end = None
            if not permanent:
                end = end_date or (ramp.add_months(start, int(months)) if months else None)
                if end is not None and end < start:
                    raise Validation(
                        "The end date can't be before the start date.",
                        details={"field": "end_date"},
                    )
            pos.start_date = start
            pos.end_date = end
            pos.loss_reason = None
        else:
            pos.loss_reason = loss_reason or "other"
            pos.start_date = None
            pos.end_date = None
        pos.outcome = outcome
        # No made-up note for a win: an empty note stays empty, and the screen
        # shows who decided the seat (decided_by_user_id) beside it.
        pos.outcome_reason = clean
        pos.decided_by_user_id = self.actor.user_id
        pos.decided_at = datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action=f"staffing.position_{outcome}",
            entity_type="requirements",
            entity_id=req.id,
            context={
                "position_id": str(pos.id),
                "seq": pos.seq,
                "reason": clean,
                "loss_reason": pos.loss_reason,
                "start_date": pos.start_date.isoformat() if pos.start_date else None,
                "end_date": pos.end_date.isoformat() if pos.end_date else None,
            },
        )
        if outcome == "won":
            # A won seat means an offer was made: a stage still before Offer
            # catches up. Lost never moves the stage (a seat can be lost at
            # any point).
            #
            # The stage that moves is THIS SEAT'S ROLE (0104). Filling a QA
            # seat says nothing about where the Program Manager role has got
            # to, and advancing the whole requirement would claim it did. The
            # requirement's own stage follows from `_refresh_status`, which
            # rolls the roles up.
            role = (
                await self.session.execute(
                    select(RequirementRole)
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.id == pos.role_id)
                )
            ).scalar_one()
            to = rules.stage_after_won(role.stage)
            if to != role.stage:
                prior = role.stage
                role.stage = to
                await self.session.flush()
                await self.write_audit(
                    action="staffing.role_stage_changed",
                    entity_type="requirements",
                    entity_id=req.id,
                    context={
                        "role_id": str(role.id),
                        "from": prior,
                        "to": to,
                        "reason": "position_won",
                    },
                )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def reopen_position(
        self, req_id: uuid.UUID, position_id: uuid.UUID, *, reason: str | None
    ) -> dict[str, Any]:
        """Return a decided seat to OPEN. Undoing a WIN changes the leaderboard,
        so it is the Staffing Head's call; undoing a loss is the owner's too."""
        self._assert_can_write()
        req = await self._get_req(req_id)
        pos = await self._get_position(req, position_id)
        if pos.outcome == "open":
            raise Conflict(f"{await self._position_label(pos)} is already open.")
        if pos.outcome == "won" and not self._is_manager:
            raise PermissionDenied(
                "Only the Head of Operations can undo a won position, because it "
                "changes the leaderboard.",
                details={"code": "undo_won_manager_only"},
            )
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        clean = (reason or "").strip() or None
        if not clean:
            raise Validation("Say why the position is being reopened.", details={"field": "reason"})
        was = pos.outcome
        pos.outcome = "open"
        pos.outcome_reason = None
        pos.decided_by_user_id = None
        pos.decided_at = None
        pos.start_date = None
        pos.end_date = None
        pos.loss_reason = None
        await self.session.flush()
        await self.write_audit(
            action="staffing.position_reopened",
            entity_type="requirements",
            entity_id=req.id,
            context={"position_id": str(pos.id), "seq": pos.seq, "was": was, "reason": clean},
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def add_positions(
        self, req_id: uuid.UUID, *, count: int, reason: str | None
    ) -> dict[str, Any]:
        """Add seats — the client asked for more people, or a reopen. Existing
        results are never touched."""
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        if not (1 <= count <= rules.MAX_POSITIONS):
            raise Validation(
                f"Add between 1 and {rules.MAX_POSITIONS} positions.", details={"field": "count"}
            )
        clean = (reason or "").strip() or None
        if not clean:
            raise Validation("Say why positions are being added.", details={"field": "reason"})
        current_max = (
            await self.session.execute(
                select(func.coalesce(func.max(RequirementPosition.seq), 0))
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.requirement_id == req.id)
            )
        ).scalar_one()
        if int(current_max) + count > rules.MAX_POSITIONS:
            raise Validation(
                f"An opportunity can have at most {rules.MAX_POSITIONS} positions.",
                details={"field": "count"},
            )
        # Seats belong to a ROLE (0104). Added to the LAST role rather than
        # the first: the caller is extending the most recently discussed one,
        # and silently growing role 1 of four would be the wrong guess made
        # invisibly. Once the UI can name a role this takes it explicitly.
        role = await self._last_role(req)
        for i in range(1, count + 1):
            self.session.add(
                RequirementPosition(
                    org_id=self.org_id,
                    requirement_id=req.id,
                    role_id=role.id,
                    seq=int(current_max) + i,
                    outcome="open",
                )
            )
        await self.session.flush()
        await self.write_audit(
            action="staffing.positions_added",
            entity_type="requirements",
            entity_id=req.id,
            context={"count": count, "reason": clean},
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def close_requirement(
        self, req_id: uuid.UUID, *, reason: str, loss_reason: str | None = None
    ) -> dict[str, Any]:
        """End a requirement early, deciding whatever seats are still open.

        Srikanth, 2026-11-30: "we may suddenly hear that this project is on
        hold. There's no progress and that requirement gets closed, which
        means all the positions automatically get closed. We may only close a
        few, we may not close all."

        WHY THIS DECIDES SEATS INSTEAD OF SETTING A STATUS
        --------------------------------------------------
        `status` is DERIVED — open while any seat is open (`requirement_status`),
        and `_refresh_status` is its only writer. Adding a "closed early" flag
        would make it two facts that can disagree, and the first list that read
        the stored column while the seats said otherwise would be wrong with no
        way to tell which half had drifted.

        So this closes the requirement the only way a requirement closes: by
        leaving no open seat. The remaining ones are LOST, which is what they
        are — we did not fill them — and the work is unchanged:

          * seats already WON stay won, so the leaderboard does not move and a
            requirement that filled 4 of 8 is still a requirement that filled
            4. That is Srikanth's "we still consider it closed won";
          * won money is untouched; the open-seat money drops to zero, which
            it should, because those seats will not now be filled;
          * `_refresh_status` then closes the requirement as a consequence,
            not as an assertion.

        A reason is required. Every other seat decision that is not a win
        carries one, and "the project was cancelled" is exactly the sentence
        somebody will want a year later when they ask why eight seats read
        lost on an account that never complained.
        """
        self._assert_can_write()
        req = await self._get_req(req_id)
        self._assert_owner_or_manager(req.owner_user_id, "opportunity")
        clean = (reason or "").strip() or None
        if not clean:
            raise Validation(
                "Say why the opportunity is being closed.", details={"field": "reason"}
            )
        if req.status == "closed":
            raise Conflict(
                "This opportunity is already closed.",
                details={"code": "requirement_closed"},
            )
        open_positions = list(
            (
                await self.session.execute(
                    select(RequirementPosition)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.requirement_id == req.id)
                    .where(RequirementPosition.outcome == "open")
                    .order_by(RequirementPosition.seq)
                )
            )
            .scalars()
            .all()
        )
        from src.services import staffing_ramp_rules as ramp

        if loss_reason is not None and loss_reason not in ramp.LOSS_REASONS:
            raise Validation(
                "Choose rate, competitor, client hold or other.", details={"field": "loss_reason"}
            )
        now = datetime.now(UTC)
        for pos in open_positions:
            pos.outcome = "lost"
            pos.outcome_reason = clean
            # Closing early is usually the client pausing — but only the person
            # closing knows, so it is theirs to say; unsaid, it is "other".
            pos.loss_reason = loss_reason or "other"
            pos.decided_by_user_id = self.actor.user_id
            pos.decided_at = now
        await self.session.flush()
        # ONE audit row for the closure, naming every seat it decided, rather
        # than N rows that look like N separate judgements. The seats were not
        # lost one at a time; they were lost by a single decision about the
        # requirement, and the trail should say so.
        await self.write_audit(
            action="staffing.requirement_closed_early",
            entity_type="requirements",
            entity_id=req.id,
            context={"reason": clean, "positions_lost": [p.seq for p in open_positions]},
        )
        await self._refresh_status(req)
        return await self.get_requirement(req.id)

    async def delete_requirement(self, req_id: uuid.UUID) -> None:
        """Delegates to `RequirementService`, which owns the lifecycle.

        It used to set `is_deleted` here by hand, which is how the row ended up
        deletable with nothing able to restore it: the recycle bin dispatches
        to a service, and this was not one. Kept as a method because the
        Staffing router calls it, but there is now exactly ONE implementation
        of the delete, next to the restore that undoes it.
        """
        from src.services.requirement_service import RequirementService

        await RequirementService(self.session, self.actor).soft_delete(req_id)

    # ------------------------------------------------------------ leaderboard

    async def my_work(self) -> dict[str, Any]:
        """What the SIGNED-IN person should do — Staffing's missing queue.

        Staffing's "Today" is an org leaderboard: counts across the whole
        organisation, nothing self-scoped. That is a scoreboard, and a
        scoreboard is not a to-do list. A recruiter opening it saw how the
        team was doing and nothing about their own morning.

        It could not have been built before 0105, because until then nothing
        recorded who was working what — a requirement named only its OWNER,
        the account manager who raised it. Assignment is what makes "your
        work" a question with an answer.

        COMPOSITION ONLY, like Today and Mission Control. Every number here
        comes from the scoped reads that already exist (`_req_scope` carries
        org, division, region, ownership and assignment); nothing is
        recomputed and nothing is written.
        """
        from src.models.requirement import RoleAssignment

        self._assert_staffing()
        me = self.actor.user_id

        # Roles I am ON, with seats still to fill. Ordered by how much is
        # left: the role needing four people is a bigger morning than the one
        # needing one, and sorting by date would bury it.
        assigned = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        Requirement.id.label("req_id"),
                        Requirement.short_id,
                        Requirement.title.label("req_title"),
                        Requirement.account_id,
                        RequirementRole.id.label("role_id"),
                        RequirementRole.title.label("role_title"),
                        RequirementRole.stage,
                        RequirementRole.status,
                        func.count(RequirementPosition.id)
                        .filter(RequirementPosition.outcome == "open")
                        .label("open_seats"),
                    )
                )
                .join(RequirementRole, RequirementRole.requirement_id == Requirement.id)
                .join(RoleAssignment, RoleAssignment.role_id == RequirementRole.id)
                .outerjoin(RequirementPosition, RequirementPosition.role_id == RequirementRole.id)
                .where(RoleAssignment.org_id == self.org_id)
                .where(RoleAssignment.user_id == me)
                .group_by(
                    Requirement.id,
                    Requirement.short_id,
                    Requirement.title,
                    Requirement.account_id,
                    RequirementRole.id,
                    RequirementRole.title,
                    RequirementRole.stage,
                    RequirementRole.status,
                )
            )
        ).all()
        acct_names = await self._account_names({r.account_id for r in assigned})
        roles = [
            {
                "requirement_id": r.req_id,
                "short_id": r.short_id,
                "requirement_title": r.req_title,
                "account_name": acct_names.get(r.account_id),
                "role_id": r.role_id,
                "role_title": r.role_title,
                "stage": rules.effective_stage(r.stage, r.status),
                "status": r.status,
                "open_seats": int(r.open_seats or 0),
            }
            for r in assigned
            if r.status == "open"
        ]
        roles.sort(key=lambda x: (-x["open_seats"], x["role_title"] or ""))

        # Requirements I OWN with work left. An account manager's own view —
        # they raise requirements rather than being assigned to them, so an
        # assignment-only queue would be empty for the person who created
        # everything in it.
        owned = (
            await self.session.execute(
                (await self._reqs_q(func.count(func.distinct(Requirement.id))))
                .where(Requirement.owner_user_id == me)
                .where(Requirement.status == "open")
            )
        ).scalar_one()

        return {
            "assigned_roles": roles,
            "open_seats_assigned": sum(r["open_seats"] for r in roles),
            "owned_open_requirements": int(owned or 0),
            # Stated, not implied. A queue that silently covers less than the
            # person's actual work is worse than one that says what it covers.
            "honest_gaps": [
                "leads",  # staffing leads have no per-person due date yet
                "activities",  # /activities is not in the Staffing menu
            ],
        }

    async def requirement_leaderboard(self, req_id: uuid.UUID) -> dict[str, Any]:
        """Who closed how many seats on ONE requirement.

        Srikanth, 2026-11-30: "Requirement is how many recruiters are there
        and who has closed how many positions — that becomes the leaderboard
        they would be interested in."

        WHY THIS CREDITS THE DECIDER, NOT THE OWNER
        -------------------------------------------
        The team leaderboard groups by `Requirement.owner_user_id`, because
        until roles can be assigned to individual recruiters the owner is the
        only person a requirement names. Within one requirement that is
        useless — every seat would credit the same person.

        `RequirementPosition.decided_by_user_id` is already the truthful
        field: it records who actually judged the seat. Nothing new is stored
        to support this.

        HONEST LIMIT
        ------------
        This shows who DECIDED seats, which is not yet the same as who was
        ASSIGNED to work them — assignment does not exist (a recruiter cannot
        be put on a role). A recruiter who worked three seats and closed none
        is invisible here, and that is a real gap, not a rounding error: it is
        exactly the comparison Srikanth wants ("the others closed 5, you
        closed zero"). It needs per-role assignment to be answerable, and is
        reported as absent rather than approximated from ownership.
        """
        self._assert_staffing()
        req = await self._get_req(req_id)
        rows = (
            await self.session.execute(
                select(
                    RequirementPosition.decided_by_user_id,
                    RequirementPosition.outcome,
                    func.count(),
                )
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.requirement_id == req.id)
                .where(RequirementPosition.outcome.in_(["won", "lost"]))
                .group_by(RequirementPosition.decided_by_user_id, RequirementPosition.outcome)
            )
        ).all()

        by_user: dict[uuid.UUID | None, dict[str, int]] = {}
        for uid, outcome, n in rows:
            acc = by_user.setdefault(uid, {"won": 0, "lost": 0})
            acc[outcome] += int(n)

        names = await self._user_names({uid for uid in by_user if uid})
        people = [
            {
                "user_id": str(uid) if uid else None,
                # A seat decided before `decided_by_user_id` existed, or by the
                # system actor. Named as unattributed rather than dropped: the
                # counts must still add up to the requirement's seats.
                "name": names.get(uid) if uid else "Unattributed",
                "positions_won": v["won"],
                "positions_lost": v["lost"],
            }
            for uid, v in by_user.items()
        ]
        # Most wins first; losses break a tie upward (fewer is better), then
        # name, so the order is stable between two identical rows.
        people.sort(key=lambda r: (-r["positions_won"], r["positions_lost"], r["name"] or ""))

        all_outcomes = (
            (
                await self.session.execute(
                    select(RequirementPosition.outcome)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.requirement_id == req.id)
                )
            )
            .scalars()
            .all()
        )
        seats = rules.count_seats(all_outcomes)
        return {
            "requirement_id": str(req.id),
            "title": req.title,
            "status": req.status,
            "recruiters": len(people),
            "people": people,
            "seats": {
                "total": seats.total,
                "open": seats.open,
                "won": seats.won,
                "lost": seats.lost,
            },
            # Stated, not implied. See the docstring: there is no assignment
            # model yet, so "who is working this and has closed nothing" is a
            # question this cannot answer.
            "honest_gaps": ["assignment"],
        }

    async def _prior_wins_by_owner(
        self, *, since: datetime | None, prior_since: datetime | None
    ) -> dict[uuid.UUID, int]:
        """Seats won by each owner in the period BEFORE `since`.

        Shared by the leaderboard and the Today dashboard, which build their
        people tables separately. Two copies of this would be two chances to
        get the window boundary wrong, and a comparison whose two halves are
        measured differently is worse than no comparison at all.

        Empty for "all time", which has no period before it.
        """
        if since is None or prior_since is None:
            return {}
        q = (
            select(Requirement.owner_user_id, func.count(RequirementPosition.id))
            .select_from(RequirementPosition)
            .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.is_deleted.is_(False))
            .where(RequirementPosition.outcome == "won")
            .where(RequirementPosition.decided_at >= prior_since)
            .where(RequirementPosition.decided_at < since)
            .group_by(Requirement.owner_user_id)
        )
        return {owner: int(n) for owner, n in (await self.session.execute(q)).all() if owner}

    #: How many recruiters the recruiter leaderboard lists (the viewer's own
    #: row is added below it when they are not in the top).
    RECRUITER_BOARD_SIZE = 10

    async def _top_recruiters_won(
        self, *, since: datetime | None, prior_since: datetime | None
    ) -> list[dict[str, Any]]:
        """The RECRUITERS ranked by positions won on the roles they work on
        (2026-12-10, at the org's request - a recruiter's "Top by positions
        won" listed the Account Executives who OWN opportunities, i.e. not
        their own league).

        Credit = a seat marked Won on a role the recruiter is assigned to
        (`role_assignments`); several recruiters on one role each get it,
        because the role's seats are the team's work. Who clicked Won
        (`decided_by`) is usually the Account Executive and is not the
        measure. Every active recruiter is listed, with zero when they won
        nothing - a board that hid the zeros would never show a recruiter
        their own row. Limit: assignment is the CURRENT team; a recruiter
        taken off a role loses that role's wins here."""
        from src.models.requirement import RoleAssignment

        people = (
            await self.session.execute(
                select(User.id, User.first_name, User.last_name)
                .where(User.org_id == self.org_id)
                .where(User.is_deleted.is_(False))
                .where(User.is_active.is_(True))
                .where(User.division == STAFFING)
                .where(User.role == UserRole(RECRUITER))
            )
        ).all()

        def won_between(start: datetime | None, end: datetime | None):
            q = (
                select(RoleAssignment.user_id, func.count(RequirementPosition.id))
                .select_from(RequirementPosition)
                .join(RoleAssignment, RoleAssignment.role_id == RequirementPosition.role_id)
                .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
                .where(RequirementPosition.org_id == self.org_id)
                .where(RoleAssignment.org_id == self.org_id)
                .where(Requirement.is_deleted.is_(False))
                .where(RequirementPosition.outcome == "won")
            )
            if start is not None:
                q = q.where(RequirementPosition.decided_at >= start)
            if end is not None:
                q = q.where(RequirementPosition.decided_at < end)
            return q.group_by(RoleAssignment.user_id)

        now_won = {u: int(n) for u, n in (await self.session.execute(won_between(since, None))).all()}
        before = (
            {u: int(n) for u, n in (await self.session.execute(won_between(prior_since, since))).all()}
            if since is not None and prior_since is not None
            else None
        )
        ordered = sorted(
            people, key=lambda p: (-now_won.get(p[0], 0), _name(p[1], p[2]).lower())
        )
        rows, prev, rank = [], None, 0
        for i, (uid, first, last) in enumerate(ordered, start=1):
            n = now_won.get(uid, 0)
            if n != prev:
                rank, prev = i, n
            was = None if before is None else before.get(uid, 0)
            rows.append(
                {
                    "rank": rank,
                    "user_id": str(uid),
                    "name": _name(first, last),
                    "count": n,
                    "count_prior": was,
                    "delta": None if was is None else n - was,
                    "is_you": uid == self.actor.user_id,
                }
            )
        top = rows[: self.RECRUITER_BOARD_SIZE]
        mine = next((r for r in rows[self.RECRUITER_BOARD_SIZE :] if r["is_you"]), None)
        return [*top, mine] if mine else top

    async def leaderboard(self, *, period: str = "month") -> dict[str, Any]:
        """The Staffing Today page: who filled the most positions, and the
        team's numbers. Read-only, computed from the position rows — the
        position is the unit of outcome, so every number here is a count of
        real decisions, never an estimate."""
        self._assert_staffing()
        now = datetime.now(UTC)
        try:
            since, prior_since = rules.period_window(now, period)
        except ValueError:
            raise Validation(
                "Period must be week, month, quarter, year or all.",
                details={"field": "period"},
            ) from None

        team = (
            await self.session.execute(
                select(User.id, User.first_name, User.last_name, User.role)
                .where(User.org_id == self.org_id)
                .where(User.is_deleted.is_(False))
                .where(User.is_active.is_(True))
                .where(User.division == STAFFING)
                .where(User.role.in_([UserRole(r) for r in sorted(STAFFING_ROLES)]))
            )
        ).all()
        rows: dict[uuid.UUID, rules.LeaderRow] = {
            uid: rules.LeaderRow(
                user_id=str(uid), name=_name(f, last), role=getattr(role, "value", role)
            )
            for uid, f, last, role in team
        }

        def row_for(uid: uuid.UUID) -> rules.LeaderRow | None:
            return rows.get(uid)

        req_base = (
            select(Requirement.id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.is_deleted.is_(False))
        )
        req_base = self.apply_region_scope(req_base, Requirement.region_id)

        decided = (
            select(
                Requirement.owner_user_id,
                Requirement.staffing_type,
                RequirementPosition.outcome,
                func.count(),
            )
            .select_from(RequirementPosition)
            .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.id.in_(req_base))
            .where(RequirementPosition.outcome.in_(["won", "lost"]))
        )
        if since is not None:
            decided = decided.where(RequirementPosition.decided_at >= since)
        decided = decided.group_by(
            Requirement.owner_user_id, Requirement.staffing_type, RequirementPosition.outcome
        )
        won_by_type: dict[str, int] = {k: 0 for k in rules.STAFFING_TYPES}
        team_won = team_lost = 0
        for owner, stype, outcome, n in (await self.session.execute(decided)).all():
            n = int(n)
            r = row_for(owner)
            if outcome == "won":
                team_won += n
                if stype in won_by_type:
                    won_by_type[stype] += n
                if r:
                    r.positions_won += n
                    r.by_type[stype] = r.by_type.get(stype, 0) + n
            else:
                team_lost += n
                if r:
                    r.positions_lost += n

        # The PREVIOUS period of the same length, for the comparison Srikanth
        # asked for. Same query, same scope, different window — so the two
        # numbers beside each other are measured the same way. Skipped for
        # "all", which has nothing before it.
        for owner, n in (
            await self._prior_wins_by_owner(since=since, prior_since=prior_since)
        ).items():
            r = row_for(owner)
            if r:
                r.positions_won_prior += n

        open_q = (
            select(
                Requirement.owner_user_id,
                func.count(func.distinct(Requirement.id)),
                func.count(RequirementPosition.id),
            )
            .select_from(Requirement)
            .join(RequirementPosition, RequirementPosition.requirement_id == Requirement.id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.id.in_(req_base))
            .where(RequirementPosition.outcome == "open")
            .group_by(Requirement.owner_user_id)
        )
        team_open_reqs = team_open_pos = 0
        for owner, nreq, npos in (await self.session.execute(open_q)).all():
            team_open_reqs += int(nreq)
            team_open_pos += int(npos)
            r = row_for(owner)
            if r:
                r.open_requirements += int(nreq)
                r.open_positions += int(npos)

        lead_q = self._lead_scope(
            select(Lead.owner_user_id, Lead.status, func.count(Lead.id)).where(
                Lead.org_id == self.org_id
            )
        )
        if since is not None:
            lead_q = lead_q.where(Lead.created_at >= since)
        lead_q = lead_q.group_by(Lead.owner_user_id, Lead.status)
        team_leads = team_converted = 0
        for owner, st, n in (await self.session.execute(lead_q)).all():
            n = int(n)
            team_leads += n
            converted = getattr(st, "value", st) == "converted"
            if converted:
                team_converted += n
            r = row_for(owner)
            if r:
                r.leads_created += n
                if converted:
                    r.leads_converted += n

        active_leads = (
            await self.session.execute(
                self._lead_scope(
                    select(func.count(Lead.id)).where(Lead.org_id == self.org_id)
                ).where(
                    Lead.status.in_(
                        [
                            LeadStatus.NEW,
                            LeadStatus.ENGAGED,
                            LeadStatus.ATTEMPTING_CONTACT,
                            LeadStatus.QUALIFIED,
                        ]
                    )
                )
            )
        ).scalar_one()

        ranked = rules.rank_leaderboard(list(rows.values()))
        decided_total = team_won + team_lost
        return {
            "period": period,
            "since": since,
            "team": {
                "positions_won": team_won,
                "positions_lost": team_lost,
                "fill_rate": round(team_won / decided_total, 4) if decided_total else None,
                "open_requirements": team_open_reqs,
                "open_positions": team_open_pos,
                "active_leads": int(active_leads or 0),
                "leads_created": team_leads,
                "leads_converted": team_converted,
            },
            "won_by_type": [
                {"staffing_type": k, "label": rules.STAFFING_TYPES[k], "won": v}
                for k, v in won_by_type.items()
            ],
            "leaders": [
                {
                    "rank": r.rank,
                    "user_id": r.user_id,
                    "name": r.name,
                    "role": r.role,
                    "positions_won": r.positions_won,
                    "positions_lost": r.positions_lost,
                    "fill_rate": r.fill_rate,
                    "open_requirements": r.open_requirements,
                    "open_positions": r.open_positions,
                    "leads_created": r.leads_created,
                    "leads_converted": r.leads_converted,
                    # The same count for the period before this one, and the
                    # plain difference. `None` for "all", which has no period
                    # before it — a zero there would read as "no change".
                    "positions_won_prior": None if period == "all" else r.positions_won_prior,
                    "won_delta": None if period == "all" else r.won_delta,
                    "is_me": r.user_id == str(self.actor.user_id),
                }
                for r in ranked
            ],
        }

    # ================================================================ screens
    # Read models for the signed-off V1 screens (2026-11-25). Every number is
    # a COUNT of real rows — nothing is estimated, and nothing here writes.

    _ACTIVE_LEAD = (
        LeadStatus.NEW,
        LeadStatus.ATTEMPTING_CONTACT,
        LeadStatus.ENGAGED,
        LeadStatus.QUALIFIED,
    )

    def _accounts_q(self, *cols):
        stmt = (
            select(*cols).where(Account.org_id == self.org_id).where(Account.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Account.region_id)
        return self.apply_ownership_scope(stmt, Account.owner_user_id)

    def _contacts_q(self, *cols):
        return (
            select(*cols).where(Contact.org_id == self.org_id).where(Contact.is_deleted.is_(False))
        )

    async def _leads_q(self, *cols):
        """Every stat and roll-up over leads, scoped like the LIST is.

        Async because the restricted-partner overlay is. It used to be applied
        only by the list endpoints, so a partner's money card summed the whole
        org while the list that card opened showed their allow-listed accounts
        alone. A card that disagrees with its own drill-down is worse than
        either number by itself, and this is the one place to fix it.
        """
        stmt = self._lead_scope(select(*cols).where(Lead.org_id == self.org_id))
        return await self.apply_restricted_partner_scope(stmt, Lead.account_id)

    async def _reqs_q(self, *cols):
        """Every stat and roll-up over requirements, scoped like the LIST is.

        See `_leads_q` - same missing overlay, same reason.
        """
        stmt = self._req_scope(select(*cols).where(Requirement.org_id == self.org_id))
        return await self.apply_restricted_partner_scope(stmt, Requirement.account_id)

    async def _last_touch_by_account(
        self, account_ids: list[uuid.UUID] | None
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """The latest PAST activity per account — logged on the account, on
        one of its contacts, or on one of its leads. Last contact must move
        whichever of the three a person logged against, and a scheduled
        (future) activity is not contact yet."""
        eff = func.coalesce(Activity.account_id, Contact.account_id, Lead.account_id)
        stmt = (
            select(
                eff.label("acct"), Activity.subject, Activity.activity_type, Activity.occurred_at
            )
            .select_from(Activity)
            .outerjoin(Contact, Contact.id == Activity.contact_id)
            .outerjoin(Lead, Lead.id == Activity.lead_id)
            .where(Activity.org_id == self.org_id)
            .where(Activity.occurred_at <= datetime.now(UTC))
            .where(eff.is_not(None))
            .order_by(eff, Activity.occurred_at.desc())
            .distinct(eff)
        )
        if account_ids is not None:
            stmt = stmt.where(eff.in_(account_ids))
        out = {}
        for acct, subject, typ, at in (await self.session.execute(stmt)).all():
            out[acct] = {"at": at, "subject": subject, "type": getattr(typ, "value", typ)}
        return out

    async def _last_touch_by_contact(self, contact_ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
        eff = func.coalesce(Activity.contact_id, Lead.hiring_manager_contact_id)
        stmt = (
            select(eff, func.max(Activity.occurred_at))
            .select_from(Activity)
            .outerjoin(Lead, Lead.id == Activity.lead_id)
            .where(Activity.org_id == self.org_id)
            .where(Activity.occurred_at <= datetime.now(UTC))
            .where(eff.in_(contact_ids))
            .group_by(eff)
        )
        return {c: at for c, at in (await self.session.execute(stmt)).all()}

    # ------------------------------------------------------------ per-row stats

    async def account_stats(self, account_ids: list[uuid.UUID]) -> dict[str, dict[str, Any]]:
        """Hiring managers · open leads · open reqs · won · last activity ·
        status, for the rows of one Accounts page."""
        self._assert_staffing()
        if not account_ids:
            return {}
        ids = list(account_ids)
        hm = dict(
            (
                await self.session.execute(
                    self._contacts_q(Contact.account_id, func.count(Contact.id))
                    .where(Contact.account_id.in_(ids))
                    .where(Contact.is_hiring_manager.is_(True))
                    .group_by(Contact.account_id)
                )
            ).all()
        )
        lead_rows = (
            await self.session.execute(
                (await self._leads_q(Lead.account_id, Lead.status, func.count(Lead.id)))
                .where(Lead.account_id.in_(ids))
                .group_by(Lead.account_id, Lead.status)
            )
        ).all()
        leads: dict[uuid.UUID, dict[str, int]] = {}
        for acct, st, n in lead_rows:
            d = leads.setdefault(acct, {"total": 0, "open": 0, "converted": 0})
            d["total"] += int(n)
            if st in self._ACTIVE_LEAD:
                d["open"] += int(n)
            if st == LeadStatus.CONVERTED:
                d["converted"] += int(n)
        req_rows = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        Requirement.account_id,
                        func.count(func.distinct(Requirement.id)),
                        func.count(func.distinct(Requirement.id)).filter(
                            Requirement.status == "open"
                        ),
                        func.count(RequirementPosition.id),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "won"
                        ),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "lost"
                        ),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "open"
                        ),
                    )
                )
                .outerjoin(
                    RequirementPosition, RequirementPosition.requirement_id == Requirement.id
                )
                .where(Requirement.account_id.in_(ids))
                .group_by(Requirement.account_id)
            )
        ).all()
        reqs = {r[0]: [int(x or 0) for x in r[1:]] for r in req_rows}
        touch = await self._last_touch_by_account(ids)
        accts = (
            await self.session.execute(
                self._accounts_q(
                    Account.id, Account.agreement_status, Account.agreement_end_date
                ).where(Account.id.in_(ids))
            )
        ).all()
        money = await self._money_by(Requirement.account_id, Requirement.account_id.in_(ids))
        lead_est = await self._lead_est_by(Lead.account_id, Lead.account_id.in_(ids))
        now = datetime.now(UTC)
        today = now.date()
        out: dict[str, dict[str, Any]] = {}
        for aid, ag_status, ag_end in accts:
            r = reqs.get(aid, [0, 0, 0, 0, 0, 0])
            ld = leads.get(aid, {"total": 0, "open": 0, "converted": 0})
            t = touch.get(aid)
            dormant = t is None or t["at"] < now - timedelta(days=rules.DORMANT_AFTER_DAYS)
            out[str(aid)] = {
                "hiring_managers": int(hm.get(aid, 0)),
                "leads_total": ld["total"],
                "open_leads": ld["open"],
                "converted_leads": ld["converted"],
                "requirements": r[0],
                "open_requirements": r[1],
                "positions": r[2],
                "won": r[3],
                "lost": r[4],
                "open_positions": r[5],
                "last_activity_at": t["at"] if t else None,
                "last_activity_subject": t["subject"] if t else None,
                "last_activity_type": t["type"] if t else None,
                "status": "dormant" if dormant else "active",
                "agreement_state": rules.agreement_state(ag_status, ag_end, today),
                "money": _money_with_leads(
                    money.get(aid, _empty_money()), lead_est.get(aid, _empty_lead_est())
                ),
            }
        return out

    async def contact_stats(self, contact_ids: list[uuid.UUID]) -> dict[str, dict[str, Any]]:
        """Open leads · reqs · won · last contact, per contact on one page."""
        self._assert_staffing()
        if not contact_ids:
            return {}
        ids = list(contact_ids)
        open_leads = dict(
            (
                await self.session.execute(
                    (await self._leads_q(Lead.hiring_manager_contact_id, func.count(Lead.id)))
                    .where(Lead.hiring_manager_contact_id.in_(ids))
                    .where(Lead.status.in_(self._ACTIVE_LEAD))
                    .group_by(Lead.hiring_manager_contact_id)
                )
            ).all()
        )
        all_leads = dict(
            (
                await self.session.execute(
                    (await self._leads_q(Lead.hiring_manager_contact_id, func.count(Lead.id)))
                    .where(Lead.hiring_manager_contact_id.in_(ids))
                    .group_by(Lead.hiring_manager_contact_id)
                )
            ).all()
        )
        req_rows = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        Requirement.hiring_manager_contact_id,
                        func.count(func.distinct(Requirement.id)),
                        func.count(RequirementPosition.id),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "won"
                        ),
                        func.count(func.distinct(Requirement.id)).filter(
                            Requirement.status == "open"
                        ),
                    )
                )
                .outerjoin(
                    RequirementPosition, RequirementPosition.requirement_id == Requirement.id
                )
                .where(Requirement.hiring_manager_contact_id.in_(ids))
                .group_by(Requirement.hiring_manager_contact_id)
            )
        ).all()
        reqs = {r[0]: [int(x or 0) for x in r[1:]] for r in req_rows}
        touch = await self._last_touch_by_contact(ids)
        money = await self._money_by(
            Requirement.hiring_manager_contact_id, Requirement.hiring_manager_contact_id.in_(ids)
        )
        lead_est = await self._lead_est_by(
            Lead.hiring_manager_contact_id, Lead.hiring_manager_contact_id.in_(ids)
        )
        out: dict[str, dict[str, Any]] = {}
        for cid in ids:
            r = reqs.get(cid, [0, 0, 0, 0])
            out[str(cid)] = {
                "open_leads": int(open_leads.get(cid, 0)),
                "leads": int(all_leads.get(cid, 0)),
                "requirements": r[0],
                "positions": r[1],
                "won": r[2],
                "open_requirements": r[3],
                "last_contact_at": touch.get(cid),
                "money": _money_with_leads(
                    money.get(cid, _empty_money()), lead_est.get(cid, _empty_lead_est())
                ),
            }
        return out

    # ------------------------------------------------------------ list cards

    async def accounts_summary(self) -> dict[str, Any]:
        self._assert_staffing()
        acct_ids = [a for (a,) in (await self.session.execute(self._accounts_q(Account.id))).all()]
        today = datetime.now(UTC).date()
        ag = (
            await self.session.execute(
                self._accounts_q(Account.agreement_status, Account.agreement_end_date)
            )
        ).all()
        with_agreement = sum(
            1 for s, e in ag if rules.agreement_state(s, e, today) in ("active", "expiring")
        )
        none_id = [uuid.uuid4()]
        touch = await self._last_touch_by_account(acct_ids or none_id)
        cutoff = datetime.now(UTC) - timedelta(days=rules.DORMANT_AFTER_DAYS)
        dormant = sum(1 for a in acct_ids if a not in touch or touch[a]["at"] < cutoff)
        with_open_leads = (
            await self.session.execute(
                (await self._leads_q(func.count(func.distinct(Lead.account_id))))
                .where(Lead.status.in_(self._ACTIVE_LEAD))
                .where(Lead.account_id.in_(acct_ids or none_id))
            )
        ).scalar_one()
        open_req = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        func.count(func.distinct(Requirement.account_id)),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "open"
                        ),
                    )
                )
                .outerjoin(
                    RequirementPosition, RequirementPosition.requirement_id == Requirement.id
                )
                .where(Requirement.status == "open")
            )
        ).one()
        return {
            "total": len(acct_ids),
            "with_agreement": with_agreement,
            "dormant": dormant,
            "dormant_after_days": rules.DORMANT_AFTER_DAYS,
            "with_open_leads": int(with_open_leads or 0),
            "with_open_requirements": int(open_req[0] or 0),
            "open_positions": int(open_req[1] or 0),
        }

    async def contacts_summary(self) -> dict[str, Any]:
        self._assert_staffing()
        rows = (
            await self.session.execute(
                self._contacts_q(Contact.id, Contact.account_id, Contact.is_hiring_manager)
            )
        ).all()
        hms = [cid for cid, _a, is_hm in rows if is_hm]
        none_id = [uuid.uuid4()]
        on_lead = (
            await self.session.execute(
                (await self._leads_q(func.count(func.distinct(Lead.hiring_manager_contact_id))))
                .where(Lead.status.in_(self._ACTIVE_LEAD))
                .where(Lead.hiring_manager_contact_id.in_(hms or none_id))
            )
        ).scalar_one()
        on_req = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        func.count(func.distinct(Requirement.hiring_manager_contact_id))
                    )
                )
                .where(Requirement.status == "open")
                .where(Requirement.hiring_manager_contact_id.in_(hms or none_id))
            )
        ).scalar_one()
        touch = await self._last_touch_by_contact(hms or none_id)
        cutoff = datetime.now(UTC) - timedelta(days=rules.DORMANT_AFTER_DAYS)
        not_contacted = sum(1 for c in hms if c not in touch or touch[c] < cutoff)
        return {
            "contacts": len(rows),
            "accounts": len({a for _c, a, _h in rows if a}),
            "hiring_managers": len(hms),
            "hm_on_open_lead": int(on_lead or 0),
            "hm_on_open_requirement": int(on_req or 0),
            "hm_not_contacted": not_contacted,
            "not_contacted_days": rules.DORMANT_AFTER_DAYS,
        }

    async def leads_summary(self) -> dict[str, Any]:
        self._assert_staffing()
        rows = (
            await self.session.execute(
                (
                    await self._leads_q(
                        Lead.status,
                        Lead.staffing_type,
                        Lead.owner_user_id,
                        Lead.estimated_positions,
                        Lead.account_id,
                        Lead.id,
                        Lead.created_at,
                    )
                )
            )
        ).all()
        from types import SimpleNamespace

        from src.services.staffing_ramp_rules import LEAD_MARKETS

        # 2026-12-10: leads per stage split Net-new / Existing MSA / Existing,
        # no MSA - the SAME tag the list's column and filter chip read
        # (`_lead_markets`), so a segment and the list it filters agree.
        markets = await self._lead_markets(
            [SimpleNamespace(id=r[5], account_id=r[4], created_at=r[6]) for r in rows]
        )
        by_stage_market = {s: {m: 0 for m in LEAD_MARKETS} for s in rules.LEAD_STATUS_LABELS}
        by_status = {k: 0 for k in rules.LEAD_STATUS_LABELS}
        by_type = {k: 0 for k in rules.STAFFING_TYPES}
        unassigned = est_open = 0
        for st, typ, owner, est, _acct, lid, _at in rows:
            s = rules.staffing_status(getattr(st, "value", st))
            by_status[s] += 1
            m = markets.get(lid)
            if m in by_stage_market[s]:
                by_stage_market[s][m] += 1
            if typ in by_type:
                by_type[typ] += 1
            if s in ("new", "working"):
                est_open += int(est or 0)
                if owner is None:
                    unassigned += 1
        converted_reqs = (
            await self.session.execute(
                (await self._reqs_q(func.count(Requirement.id)))
                .join(Lead, Lead.id == Requirement.lead_id)
                .where(Lead.status == LeadStatus.CONVERTED)
            )
        ).scalar_one()
        total_accounts = (
            await self.session.execute(self._accounts_q(func.count(Account.id)))
        ).scalar_one()
        return {
            "total": len(rows),
            "open": by_status["new"] + by_status["working"],
            "new": by_status["new"],
            "working": by_status["working"],
            # Renamed with the status vocabulary (2026-11-30). Emitting
            # `converted` here while `by_status` says `closed_won` would make
            # one payload speak two vocabularies, which is how a card and the
            # list it opens end up disagreeing.
            "closed_won": by_status["closed_won"],
            "closed_lost": by_status["closed_lost"],
            "unassigned": unassigned,
            "converted_into_requirements": int(converted_reqs or 0),
            "estimated_positions_open": est_open,
            "accounts_with_leads": len({r[4] for r in rows if r[4]}),
            "total_accounts": int(total_accounts or 0),
            "by_status": by_status,
            "by_type": by_type,
            "by_stage_market": by_stage_market,
            "status_labels": rules.LEAD_STATUS_LABELS,
            "market_labels": LEAD_MARKETS,
            # What the open leads might be worth — the sum of the same
            # per-lead estimates the list rows show.
            **_lead_est_view(
                (await self._lead_est_by(Lead.org_id)).get(self.org_id, _empty_lead_est())
            ),
        }

    async def requirements_summary(self) -> dict[str, Any]:
        self._assert_staffing()
        reqs = (
            await self.session.execute(
                (await self._reqs_q(Requirement.id, Requirement.status, Requirement.staffing_type))
            )
        ).all()
        by_type = {k: 0 for k in rules.STAFFING_TYPES}
        by_status = {"open": 0, "closed": 0}
        for _i, st, typ in reqs:
            by_status[st if st in by_status else "open"] += 1
            if typ in by_type:
                by_type[typ] += 1
        ids = [r[0] for r in reqs] or [uuid.uuid4()]
        pos = dict(
            (
                await self.session.execute(
                    self._with_visible_roles(
                        select(RequirementPosition.outcome, func.count(RequirementPosition.id))
                        .where(RequirementPosition.org_id == self.org_id)
                        .where(RequirementPosition.requirement_id.in_(ids)),
                        RequirementPosition.role_id,
                    ).group_by(RequirementPosition.outcome)
                )
            ).all()
        )
        won, lost, open_ = int(pos.get("won", 0)), int(pos.get("lost", 0)), int(pos.get("open", 0))
        return {
            "total": len(reqs),
            "open": by_status["open"],
            "closed": by_status["closed"],
            "positions": won + lost + open_,
            "open_positions": open_,
            "won": won,
            "lost": lost,
            "by_type": by_type,
            "by_status": by_status,
            "money": _money_view(
                (await self._money_by(Requirement.org_id)).get(self.org_id, _empty_money())
            ),
        }

    # ------------------------------------------------------------ the dashboard

    def _period_start(self, period: str) -> datetime | None:
        """Start of the current period, from the ONE window implementation.

        This used to be a third copy of that maths (the leaderboard had its
        own, and `rules.period_window` is the shared one). It is how `week`
        reached the route, passed its pattern, and was then refused by the
        service with "Period must be month, quarter, year or all" — a period
        the API accepted and the code below it had never heard of.
        """
        try:
            start, _prior = rules.period_window(datetime.now(UTC), period)
        except ValueError:
            raise Validation(
                "Period must be week, month, quarter, year or all.",
                details={"field": "period"},
            ) from None
        return start

    async def _created_since(self, model: Any, since: datetime | None) -> int | None:
        """Leads / opportunities CREATED since the period began - through the
        same scoped query the totals use (`_leads_q` / `_reqs_q`), so "new
        this month" counts records the lists show. None for all time: there
        every record is "new", which says nothing."""
        if since is None:
            return None
        q = self._leads_q if model is Lead else self._reqs_q
        stmt = (await q(func.count(model.id))).where(model.created_at >= since)
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def _meeting_cards(self, period: str) -> dict[str, Any]:
        """Meetings held in the chosen period, and how many were NET-NEW
        (Manny's review, 2026-12-11: "how many meetings they did by week and
        by month ... and how many are new meetings"; item 3: the cards follow
        the page's Period dropdown).

        A meeting is an activity of type meeting whose time has come (a
        planned one is not held yet). "New" is the AE scorecard's rule - the
        server-set source is the net-new lead list - so this card and the
        scorecard's net-new column can never disagree. The Head of Operations
        and admins count the whole team; an Account Executive counts their own
        (`meetings_scope` says which, and the Activities list behind the card
        takes the same `mine` flag). Periods: activity_service.meeting_period_start."""
        from src.services import staffing_ramp_rules as ramp
        from src.services.activity_service import meeting_period_start

        now = datetime.now(UTC)
        since = meeting_period_start(period, now)
        mine = self.actor.role not in STAFFING_MANAGER_ROLES  # head + admins see the team
        net_new = Activity.meeting_source == ramp.NET_NEW_SOURCE
        stmt = (
            select(func.count(Activity.id), func.count(Activity.id).filter(net_new))
            .where(Activity.org_id == self.org_id)
            .where(Activity.activity_type == ActivityType.MEETING)
            .where(Activity.occurred_at <= now)
        )
        if since is not None:
            stmt = stmt.where(Activity.occurred_at >= since)
        if mine:
            stmt = stmt.where(Activity.owner_user_id == self.actor.user_id)
        held, new = (await self.session.execute(stmt)).one()
        return {"meetings_scope": "mine" if mine else "team", "meetings": int(held or 0), "new_meetings": int(new or 0)}

    async def dashboard(self, *, period: str = "month") -> dict[str, Any]:
        """Today. A RECRUITER gets the leaderboard only (2026-12-10, at the
        org's request — Srikanth: "they will just see the positions assigned
        to them, and a leaderboard"): the company's accounts, leads, money and
        top accounts are not theirs, and "Your work" has its own endpoint.
        The other sections come back EMPTY (None), never zero — zero would be
        a claim about the company, not an absence."""
        full = await self._dashboard_full(period=period)
        if self.actor.role != RECRUITER:
            return full
        return {
            "period": full["period"],
            "since": full["since"],
            "recruiter_view": True,
            "cards": None,
            "requirements_by_type": None,
            "leads_by_status": None,
            "positions": None,
            "money": None,
            "top_starts": [],
            "top_accounts_open": [],
            # 2026-12-10: the RECRUITERS ranked, not the opportunity owners -
            # a recruiter's league is other recruiters. No money.
            "top_positions_won_by": "recruiter",
            "top_positions_won": await self._top_recruiters_won(
                since=full["since"],
                prior_since=rules.period_window(datetime.now(UTC), period)[1],
            ),
        }

    async def _dashboard_full(self, *, period: str = "month") -> dict[str, Any]:
        """Today — the Staffing snapshot (screen 1). Cards, requirements by
        type, leads by status, the positions donut, and three top-N tables.
        Won / lost and both people leaderboards follow the PERIOD; the
        snapshot counts (accounts, open work, the donut) are as of now."""
        self._assert_staffing()
        since = self._period_start(period)
        # The same window maths the leaderboard uses, so "won this period" and
        # "won last period" mean the same thing on both screens.
        _, prior_since = rules.period_window(datetime.now(UTC), period)
        acc = await self.accounts_summary()
        lds = await self.leads_summary()
        rqs = await self.requirements_summary()

        decided = (
            select(RequirementPosition.outcome, func.count(RequirementPosition.id))
            .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.is_deleted.is_(False))
            .where(RequirementPosition.outcome.in_(["won", "lost"]))
        )
        if since is not None:
            decided = decided.where(RequirementPosition.decided_at >= since)
        dec = dict(
            (await self.session.execute(decided.group_by(RequirementPosition.outcome))).all()
        )

        top_won_q = (
            select(Requirement.owner_user_id, func.count(RequirementPosition.id))
            .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.is_deleted.is_(False))
            .where(RequirementPosition.outcome == "won")
        )
        if since is not None:
            top_won_q = top_won_q.where(RequirementPosition.decided_at >= since)
        top_won = (
            await self.session.execute(
                top_won_q.group_by(Requirement.owner_user_id)
                .order_by(func.count(RequirementPosition.id).desc())
                .limit(5)
            )
        ).all()

        # STARTS (2026-12-14, Manny: "starts leaders - who's making the most
        # starts", T&M and Full-Time too; SOW included at the org's choice).
        # A start = a WON position whose start date has ARRIVED inside the
        # period - the date typed when it was won, so it is the PLANNED start
        # (nothing confirms a consultant turned up yet; the board says "by
        # start date"). A future start counts when its day comes. Credited to
        # the opportunity owner, like positions won; the type mix comes with it.
        today = datetime.now(UTC).date()
        starts_q = (
            select(Requirement.owner_user_id, RequirementRole.staffing_type, func.count(RequirementPosition.id))
            .join(Requirement, Requirement.id == RequirementPosition.requirement_id)
            .join(RequirementRole, RequirementRole.id == RequirementPosition.role_id)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.is_deleted.is_(False))
            .where(Requirement.owner_user_id.is_not(None))
            .where(RequirementPosition.outcome == "won")
            .where(RequirementPosition.start_date.is_not(None))
            .where(RequirementPosition.start_date <= today)
        )
        if since is not None:
            starts_q = starts_q.where(RequirementPosition.start_date >= since.date())
        starts_by: dict[uuid.UUID, dict[str, int]] = {}
        for uid, typ, n in (
            await self.session.execute(starts_q.group_by(Requirement.owner_user_id, RequirementRole.staffing_type))
        ).all():
            starts_by.setdefault(uid, {})[typ] = int(n)
        top_starts = sorted(
            ((u, sum(m.values())) for u, m in starts_by.items()), key=lambda r: -r[1]
        )[:5]

        # OPEN REQS BY ACCOUNT (2026-12-14, Manny). A req (requisition) is a
        # job opening = our ROLE; it is open while any of its positions is.
        # Ranked by open reqs, then open positions (the old number, kept
        # beside it - "15 open reqs" would have been 3 roles x 5 seats). The
        # type mix counts reqs, by the ROLE's type.
        top_acct = (
            await self.session.execute(
                (
                    await self._reqs_q(
                        Requirement.account_id,
                        RequirementRole.staffing_type,
                        func.count(func.distinct(RequirementPosition.role_id)),
                        func.count(RequirementPosition.id),
                    )
                )
                .join(RequirementPosition, RequirementPosition.requirement_id == Requirement.id)
                .join(RequirementRole, RequirementRole.id == RequirementPosition.role_id)
                .where(RequirementPosition.outcome == "open")
                .group_by(Requirement.account_id, RequirementRole.staffing_type)
            )
        ).all()
        per_acct: dict[uuid.UUID, dict[str, Any]] = {}
        for acct, typ, reqs, n in top_acct:
            d = per_acct.setdefault(acct, {"reqs": 0, "open": 0, "types": {}})
            d["reqs"] += int(reqs)
            d["open"] += int(n)
            d["types"][typ] = d["types"].get(typ, 0) + int(reqs)
        acct_rank = sorted(per_acct.items(), key=lambda kv: (-kv[1]["reqs"], -kv[1]["open"]))[:5]

        names = await self._user_names(
            {u for u, _ in top_won} | {u for u, _ in top_starts}
        )
        anames = await self._account_names({a for a, _ in acct_rank})
        # Money (0101). Leaderboard profit follows the PERIOD like the won
        # count beside it; the cards and the open-positions table are "as of
        # now", like the donut.
        owner_money = await self._money_by(
            Requirement.owner_user_id,
            Requirement.owner_user_id.in_([u for u, _ in top_won] or [uuid.uuid4()]),
            won_since=since,
        )
        acct_money = await self._money_by(
            Requirement.account_id,
            Requirement.account_id.in_([a for a, _ in acct_rank] or [uuid.uuid4()]),
        )
        money = await self.money_overview()

        def ranked(rows):
            out, prev, rank = [], None, 0
            for i, (uid, n) in enumerate(rows, start=1):
                if n != prev:
                    rank, prev = i, n
                out.append(
                    {
                        "rank": rank,
                        "user_id": str(uid),
                        "name": names.get(uid, "—"),
                        "count": int(n),
                    }
                )
            return out

        top_won_rows = ranked(top_won)
        prior_wins = await self._prior_wins_by_owner(since=since, prior_since=prior_since)
        for row in top_won_rows:
            uid = uuid.UUID(row["user_id"])
            m = owner_money.get(uid)
            row["monthly_profit"] = _f(m["monthly_profit_won"]) if m else 0.0
            row["hiring_fees"] = _f(m["hiring_fees_won"]) if m else 0.0
            # None, not 0, for all-time: "no change since last period" is a
            # different claim from "there is no last period".
            if since is None:
                row["count_prior"] = None
                row["delta"] = None
            else:
                was = prior_wins.get(uid, 0)
                row["count_prior"] = was
                row["delta"] = row["count"] - was

        return {
            "period": period,
            "since": since,
            "cards": {
                "accounts": acc["total"],
                "with_agreement": acc["with_agreement"],
                "dormant": acc["dormant"],
                "dormant_after_days": acc["dormant_after_days"],
                "open_leads": lds["open"],
                "unassigned_leads": lds["unassigned"],
                "open_requirements": rqs["open"],
                "open_positions": rqs["open_positions"],
                "positions_won": int(dec.get("won", 0)),
                "positions_lost": int(dec.get("lost", 0)),
                # Created in the chosen period (Manny: "what has happened in a
                # week, in a month, in three months"). The big number stays
                # what is OPEN now; this says what is new. None for all time.
                "new_leads": await self._created_since(Lead, since),
                "new_requirements": await self._created_since(Requirement, since),
                **(await self._meeting_cards(period)),
            },
            "requirements_by_type": {
                "rows": [
                    {"staffing_type": k, "label": rules.STAFFING_TYPES[k], "count": v}
                    for k, v in rqs["by_type"].items()
                ],
                "requirements": rqs["total"],
                "positions": rqs["positions"],
            },
            "leads_by_status": {
                "rows": [
                    {"status": k, "label": rules.LEAD_STATUS_LABELS[k], "count": v}
                    for k, v in lds["by_status"].items()
                ],
                "leads": lds["total"],
                "accounts": lds["accounts_with_leads"],
            },
            "positions": {
                "won": rqs["won"],
                "lost": rqs["lost"],
                "open": rqs["open_positions"],
                "total": rqs["positions"],
            },
            "top_positions_won": top_won_rows,
            "top_starts": [
                {
                    **row,
                    "mix": [
                        {"type": t, "label": label, "count": starts_by[uuid.UUID(row["user_id"])][t]}
                        # T&M, Enterprise, Full-Time, SOW - the order the boards use.
                        for t in ("tm_consulting", "enterprise_account", "full_time", "sow_package")
                        for label in (rules.STAFFING_TYPE_SHORT[t],)
                        if starts_by[uuid.UUID(row["user_id"])].get(t)
                    ],
                }
                for row in ranked(top_starts)
            ],
            "top_accounts_open": [
                {
                    "account_id": str(a),
                    "name": anames.get(a, "—"),
                    "open_reqs": d["reqs"],
                    "open": d["open"],
                    # Reqs by type, T&M · Enterprise · Full-Time · SOW.
                    "mix": [
                        {"type": t, "label": rules.STAFFING_TYPE_SHORT[t], "count": d["types"][t]}
                        for t in ("tm_consulting", "enterprise_account", "full_time", "sow_package")
                        if d["types"].get(t)
                    ],
                    "possible_monthly_profit": _f(
                        acct_money.get(a, _empty_money())["monthly_profit_open"]
                    ),
                }
                for a, d in acct_rank
            ],
            "money": money,
        }

    # ------------------------------------------------------------ the timeline

    async def _position_labels_for(self, audits: list[Any]) -> dict[str, str]:
        """position_id -> "Position 2 of .NET Developer" for the audit rows
        that name a position: every seat of those roles, numbered per role."""
        ids: set[uuid.UUID] = set()
        for a in audits:
            ctx = a.context if isinstance(a.context, dict) else {}
            try:
                if ctx.get("position_id"):
                    ids.add(uuid.UUID(str(ctx["position_id"])))
            except ValueError:
                continue
        if not ids:
            return {}
        role_ids = [
            r
            for (r,) in (
                await self.session.execute(
                    select(RequirementPosition.role_id)
                    .where(RequirementPosition.org_id == self.org_id)
                    .where(RequirementPosition.id.in_(ids))
                    .distinct()
                )
            ).all()
        ]
        if not role_ids:
            return {}
        seats = (
            await self.session.execute(
                select(RequirementPosition.id, RequirementPosition.role_id, RequirementPosition.seq)
                .where(RequirementPosition.org_id == self.org_id)
                .where(RequirementPosition.role_id.in_(role_ids))
            )
        ).all()
        titles = dict(
            (
                await self.session.execute(
                    select(RequirementRole.id, RequirementRole.title)
                    .where(RequirementRole.org_id == self.org_id)
                    .where(RequirementRole.id.in_(role_ids))
                )
            ).all()
        )
        numbers = rules.position_numbers(seats)
        role_of = {pid: rid for pid, rid, _ in seats}
        return {
            str(pid): rules.position_label(numbers[pid], titles.get(role_of[pid]))
            for pid in ids
            if pid in numbers
        }

    async def timeline(self, *, kind: str, entity_id: uuid.UUID) -> list[dict[str, Any]]:
        """The Activity panel on an account, contact or lead page: every call,
        meeting and note PLUS what happened to the records — lead created,
        hiring manager identified, converted, requirements closed — newest
        first. Composed from `activities` and the audit trail; nothing new is
        stored."""
        self._assert_staffing()
        if self.actor.role == RECRUITER and kind != "requirement":
            # 2026-12-10: a recruiter's screens are their opportunities; an
            # account's, contact's or lead's story is not (and would name
            # leads they are not shown anywhere else).
            raise PermissionDenied(
                "Recruiters see the activity of the opportunities they work on.",
                details={"code": "timeline_not_for_recruiters"},
            )
        none_id = [uuid.uuid4()]
        lead_ids: list[uuid.UUID] = []
        contact_ids: list[uuid.UUID] = []
        req_ids: list[uuid.UUID] = []
        follow_up: dict[str, Any] | None = None
        if kind == "lead":
            lead = await self._get_lead(entity_id)
            lead_ids = [lead.id]
            # The lead's own story ends at conversion; how each requirement
            # then closed belongs to the requirement and the account.
            act_filter = Activity.lead_id == lead.id
        elif kind == "contact":
            c = (
                await self.session.execute(self._contacts_q(Contact).where(Contact.id == entity_id))
            ).scalar_one_or_none()
            if c is None:
                raise NotFound("Contact not found.")
            contact_ids = [c.id]
            lead_ids = [
                lid
                for (lid,) in (
                    await self.session.execute(
                        (await self._leads_q(Lead.id)).where(Lead.hiring_manager_contact_id == c.id)
                    )
                ).all()
            ]
            act_filter = or_(Activity.contact_id == c.id, Activity.lead_id.in_(lead_ids or none_id))
            if c.next_follow_up_on:
                follow_up = {
                    "kind": "follow_up",
                    "icon": "follow_up",
                    "title": "Follow-up due",
                    "detail": c.next_follow_up_note,
                    "actor": None,
                    "at": datetime.combine(c.next_follow_up_on, datetime.min.time(), tzinfo=UTC),
                    "is_future": True,
                }
        elif kind == "account":
            await self.assert_account_visible(entity_id)
            contact_ids = [
                cid
                for (cid,) in (
                    await self.session.execute(
                        self._contacts_q(Contact.id).where(Contact.account_id == entity_id)
                    )
                ).all()
            ]
            lead_ids = [
                lid
                for (lid,) in (
                    await self.session.execute(
                        (await self._leads_q(Lead.id)).where(Lead.account_id == entity_id)
                    )
                ).all()
            ]
            req_ids = [
                r
                for (r,) in (
                    await self.session.execute(
                        (await self._reqs_q(Requirement.id)).where(
                            Requirement.account_id == entity_id
                        )
                    )
                ).all()
            ]
            act_filter = or_(
                Activity.account_id == entity_id,
                Activity.contact_id.in_(contact_ids or none_id),
                Activity.lead_id.in_(lead_ids or none_id),
            )
        elif kind == "requirement":
            req = await self._get_req(entity_id)
            req_ids = [req.id]
            act_filter = Activity.requirement_id == req.id
        else:
            raise Validation(
                "Timeline is for an account, contact, lead or opportunity.",
                details={"field": "kind"},
            )

        acts = (
            (
                await self.session.execute(
                    select(Activity)
                    .where(Activity.org_id == self.org_id)
                    .where(act_filter)
                    .order_by(Activity.occurred_at.desc())
                    .limit(40)
                )
            )
            .scalars()
            .all()
        )

        targets = []
        if lead_ids:
            targets.append((AuditLog.entity_type == "leads") & AuditLog.entity_id.in_(lead_ids))
        if req_ids and kind == "requirement":
            # The requirement's own story: created, every seat decided or
            # reopened, seats added, reassigned, closed / reopened.
            targets.append(
                (AuditLog.entity_type == "requirements")
                & AuditLog.entity_id.in_(req_ids)
                & AuditLog.action.in_(_REQ_TIMELINE_ACTIONS)
            )
        elif req_ids:
            targets.append(
                (AuditLog.entity_type == "requirements")
                & AuditLog.entity_id.in_(req_ids)
                & (AuditLog.action == "staffing.requirement_closed")
            )
        if kind == "contact" and contact_ids:
            targets.append(
                (AuditLog.entity_type == "contacts")
                & AuditLog.entity_id.in_(contact_ids)
                & (AuditLog.action == "contact.created")
            )
        audits = []
        if targets:
            audits = (
                (
                    await self.session.execute(
                        select(AuditLog)
                        .where(AuditLog.org_id == self.org_id)
                        .where(or_(*targets))
                        .order_by(AuditLog.created_at.desc())
                        .limit(40)
                    )
                )
                .scalars()
                .all()
            )

        if self.actor.role == RECRUITER and req_ids:
            # Only the lines about the roles and positions they are on.
            vis_roles = {
                str(i)
                for i in (
                    await self.session.execute(
                        self._with_visible_roles(
                            select(RequirementRole.id)
                            .where(RequirementRole.org_id == self.org_id)
                            .where(RequirementRole.requirement_id.in_(req_ids)),
                            RequirementRole.id,
                        )
                    )
                ).scalars()
            }
            vis_pos = {
                str(i)
                for i in (
                    await self.session.execute(
                        self._with_visible_roles(
                            select(RequirementPosition.id)
                            .where(RequirementPosition.org_id == self.org_id)
                            .where(RequirementPosition.requirement_id.in_(req_ids)),
                            RequirementPosition.role_id,
                        )
                    )
                ).scalars()
            }
            keep = {
                id(r["_a"])
                for r in self._only_visible_history(
                    [{"_a": a, "context": a.context if isinstance(a.context, dict) else {}} for a in audits],
                    vis_roles,
                    vis_pos,
                )
            }
            audits = [a for a in audits if id(a) in keep]

        reassigned_to: set[uuid.UUID] = set()
        for a in audits:
            ctx = a.context if isinstance(a.context, dict) else {}
            if a.action in ("staffing.requirement_reassigned", "staffing.lead_reassigned") and ctx.get("to"):
                try:
                    reassigned_to.add(uuid.UUID(ctx["to"]))
                except ValueError:
                    pass
        users = await self._user_names(
            {a.owner_user_id for a in acts} | {a.user_id for a in audits} | reassigned_to
        )
        lead_names = {
            i: s
            for i, s in (
                await self.session.execute(
                    select(Lead.id, Lead.subject)
                    .where(Lead.org_id == self.org_id)
                    .where(Lead.id.in_(lead_ids or none_id))
                )
            ).all()
        }
        req_names = {
            i: f"{t}: {w} won, {lo} lost"
            for i, t, w, lo in (
                await self.session.execute(
                    select(
                        Requirement.id,
                        Requirement.title,
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "won"
                        ),
                        func.count(RequirementPosition.id).filter(
                            RequirementPosition.outcome == "lost"
                        ),
                    )
                    .outerjoin(
                        RequirementPosition, RequirementPosition.requirement_id == Requirement.id
                    )
                    .where(Requirement.org_id == self.org_id)
                    .where(Requirement.id.in_(req_ids or none_id))
                    .group_by(Requirement.id, Requirement.title)
                )
            ).all()
        }
        hm_ids = set()
        for a in audits:
            ctx = a.context if isinstance(a.context, dict) else {}
            if a.action in ("staffing.lead_created", "staffing.lead_updated") and ctx.get(
                "hiring_manager_contact_id"
            ):
                hm_ids.add(uuid.UUID(ctx["hiring_manager_contact_id"]))
        hm_detail = {
            i: ", ".join(x for x in (f"{f or ''} {ln or ''}".strip(), d) if x)
            for i, f, ln, d in (
                await self.session.execute(
                    select(
                        Contact.id,
                        Contact.first_name,
                        Contact.last_name,
                        Contact.contact_department,
                    )
                    .where(Contact.org_id == self.org_id)
                    .where(Contact.id.in_(hm_ids or none_id))
                )
            ).all()
        }

        def first(n: str | None) -> str | None:
            return n.split(" ")[0] if n else None

        now = datetime.now(UTC)
        items: list[dict[str, Any]] = []
        from src.services.staffing_ramp_rules import MEETING_SOURCES

        for a in acts:
            typ = getattr(a.activity_type, "value", a.activity_type)
            # 0113: a meeting says where it came from, and what was learned.
            parts = [
                MEETING_SOURCES.get(a.meeting_source or "") or None,
                f"Pain points: {a.pain_points}" if a.pain_points else None,
                f"Upcoming: {a.upcoming_projects}" if a.upcoming_projects else None,
                a.body or None,
            ]
            detail = " · ".join(p for p in parts if p)
            items.append(
                {
                    "kind": "activity",
                    "icon": typ,
                    "title": a.subject or str(typ).title(),
                    "detail": detail[:200] or None,
                    "meeting_source": a.meeting_source,
                    "actor": first(users.get(a.owner_user_id)),
                    "actor_name": users.get(a.owner_user_id),
                    "at": a.occurred_at,
                    "is_future": a.occurred_at > now,
                }
            )

        def ev(icon: str, title: str, detail: str | None, audit: AuditLog) -> dict[str, Any]:
            return {
                "kind": "event",
                "icon": icon,
                "title": title,
                "detail": detail,
                "actor": first(users.get(audit.user_id)),
                "actor_name": users.get(audit.user_id),
                "at": audit.created_at,
                "is_future": False,
            }

        # A position event names the position by its number WITHIN ITS ROLE,
        # read now from the position the row points at (the screens' number);
        # a row whose position is gone keeps the number it was written with.
        pos_label = await self._position_labels_for(audits)

        def pos_name(ctx: dict[str, Any]) -> str:
            return pos_label.get(str(ctx.get("position_id"))) or f"Position {ctx.get('seq')}"

        for a in audits:
            ctx = a.context if isinstance(a.context, dict) else {}
            if a.action == "staffing.lead_created":
                items.append(
                    ev(
                        "lead",
                        "Lead created",
                        None if kind == "lead" else lead_names.get(a.entity_id),
                        a,
                    )
                )
                hm = ctx.get("hiring_manager_contact_id")
                if hm and kind == "lead":
                    items.append(
                        ev(
                            "hiring_manager",
                            "Hiring manager identified",
                            hm_detail.get(uuid.UUID(hm)),
                            a,
                        )
                    )
            elif a.action == "staffing.lead_updated":
                hm = ctx.get("hiring_manager_contact_id")
                if hm:
                    items.append(
                        ev(
                            "hiring_manager",
                            "Hiring manager identified",
                            hm_detail.get(uuid.UUID(hm)),
                            a,
                        )
                    )
            elif a.action == "staffing.lead_converted":
                n, p = ctx.get("requirements"), ctx.get("positions")
                # `roles` is absent on rows written before 2026-12-01, when a
                # row WAS a requirement and the two counts were the same
                # number. Those rows say what they always said rather than
                # borrowing `n` and claiming a level that did not exist yet.
                roles = ctx.get("roles")
                detail = f"{p} positions"
                if roles:
                    detail = f"{roles} requirement{'s' if roles != 1 else ''} · {detail}"
                if kind == "lead":
                    items.append(
                        ev(
                            "convert",
                            f"Converted to {n} opportunit{'ies' if n != 1 else 'y'}",
                            detail,
                            a,
                        )
                    )
                else:
                    items.append(
                        ev(
                            "convert",
                            "Lead converted",
                            f"{lead_names.get(a.entity_id, '')} → {n} opportunities",
                            a,
                        )
                    )
            elif a.action == "staffing.lead_discovery_started":
                # 2026-12-10: the first meeting moved the lead - the actor is
                # who held (logged) it.
                items.append(
                    ev("status", "Moved to First meeting / Discovery", "First meeting logged", a)
                )
            elif a.action == "staffing.lead_reassigned":
                to_name = None
                try:
                    to_name = users.get(uuid.UUID(ctx.get("to") or ""))
                except ValueError:
                    to_name = None
                items.append(ev("user", "Assigned", f"to {to_name}" if to_name else None, a))
            elif a.action == "staffing.lead_status_changed":
                to = ctx.get("to")
                items.append(
                    ev(
                        "status",
                        f"Marked {rules.LEAD_STATUS_LABELS.get(to, to)}",
                        ctx.get("reason"),
                        a,
                    )
                )
            elif a.action == "staffing.requirement_closed":
                items.append(ev("closed", "Opportunity closed", req_names.get(a.entity_id), a))
            elif a.action == "staffing.requirement_created":
                n = ctx.get("positions")
                items.append(
                    ev(
                        "requirement",
                        "Opportunity created",
                        f"{n} position{'s' if n != 1 else ''}" if n else None,
                        a,
                    )
                )
            elif a.action in ("staffing.position_won", "staffing.position_lost"):
                won = a.action.endswith("_won")
                if won:
                    detail = (
                        f"starts {ctx['start_date']}" if ctx.get("start_date") else ctx.get("reason")
                    )
                else:
                    label = _LOSS_LABELS.get(ctx.get("loss_reason") or "")
                    detail = " · ".join(x for x in (label, ctx.get("reason")) if x) or None
                items.append(
                    ev(
                        "won" if won else "lost",
                        f"{pos_name(ctx)} {'won' if won else 'lost'}",
                        detail,
                        a,
                    )
                )
            elif a.action in ("staffing.role_event_logged", "staffing.role_event_removed"):
                from src.services.staffing_ramp_rules import EVENT_KINDS

                n = ctx.get("candidates") or 0
                what = EVENT_KINDS.get(ctx.get("kind") or "", "Entry")
                removed = a.action.endswith("_removed")
                items.append(
                    ev(
                        "status",
                        f"{what}{' (removed)' if removed else ''}",
                        f"{n} candidate{'s' if n != 1 else ''} · {ctx.get('occurred_on')}",
                        a,
                    )
                )
            elif a.action == "staffing.position_reopened":
                items.append(
                    ev("status", f"{pos_name(ctx)} reopened", ctx.get("reason"), a)
                )
            elif a.action == "staffing.positions_added":
                n = ctx.get("count") or 0
                items.append(
                    ev(
                        "status",
                        f"{n} position{'s' if n != 1 else ''} added",
                        ctx.get("reason"),
                        a,
                    )
                )
            elif a.action == "staffing.requirement_reassigned":
                to_name = None
                try:
                    to_name = users.get(uuid.UUID(ctx.get("to") or ""))
                except ValueError:
                    to_name = None
                items.append(ev("user", "Reassigned", f"to {to_name}" if to_name else None, a))
            elif a.action == "staffing.requirement_reopened":
                items.append(ev("status", "Opportunity reopened", None, a))
            elif a.action in (
                "staffing.requirement_stage_changed",
                "staffing.role_stage_changed",
            ):
                to = ctx.get("to")
                frm = ctx.get("from")
                # A requirement's stage is a roll-up of its roles' (0104), so
                # its own change is bookkeeping and says only "from X". The
                # ROLE's change is the event with a cause, and names which
                # role moved — "Mainframe Developer" reaching Offer tells you
                # something that "the requirement" reaching Offer does not.
                role_title = ctx.get("title")
                label = f"Stage: {rules.STAGE_LABELS.get(to, to)}"
                if role_title:
                    label = f"{role_title} — {label}"
                items.append(
                    ev(
                        "status",
                        label,
                        (
                            f"from {rules.STAGE_LABELS.get(frm, frm)}"
                            + {
                                "reopened": " — opportunity reopened",
                                "position_won": " — position won",
                                "rolled_up_from_roles": " — rolled up from its requirements",
                            }.get(ctx.get("reason") or "", "")
                        )
                        if frm
                        else None,
                        a,
                    )
                )
            elif a.action == "contact.created":
                items.append(ev("contact", "Contact added", None, a))
        items.sort(key=lambda x: x["at"], reverse=True)
        items = items[:30]
        if follow_up is not None:
            items.insert(0, follow_up)
        return items
