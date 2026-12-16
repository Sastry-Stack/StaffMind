"""Staffing API — /api/v1/staffing/*.

The Staffing division's own surface: leads (Staffing lifecycle), requirements
and their positions, the account snapshot and the Today leaderboard. Accounts
and contacts are NOT here — the Staffing screens use the shared
/accounts and /contacts routes, which the division partition already confines.

Every route requires a Staffing actor (an administrator viewing Staffing counts
as one); the service refuses anybody else. Server pagination everywhere.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.division import RECRUITER
from src.core.exceptions import PermissionDenied
from src.routers._filters import parse_csv_str, parse_csv_uuid
from src.services.staffing_ramp_service import StaffingRampService
from src.services.staffing_service import StaffingService

router = APIRouter(prefix="/api/v1/staffing", tags=["staffing"])


def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# ---------------------------------------------------------------- schemas


Money = Annotated[float | None, Field(default=None, ge=0, le=1_000_000_000)]


class LeadEstimates(BaseModel):
    """A lead's optional money estimates (0101). Which apply depends on the
    lead's type; the service keeps only those."""

    est_bill_rate: Money = None
    est_pay_rate: Money = None
    est_salary: Money = None
    est_fee_pct: Money = None
    est_project_value: Money = None
    est_project_cost: Money = None


class RequirementMoney(BaseModel):
    """A requirement's rates (0101) — per type: bill/pay (T&M, Enterprise,
    + optional VMS fee), salary/fee % (Full-Time), value/cost (SOW)."""

    bill_rate: Money = None
    pay_rate: Money = None
    vms_fee_pct: Money = None
    salary: Money = None
    fee_pct: Money = None
    project_value: Money = None
    project_cost: Money = None


_EST = tuple(LeadEstimates.model_fields)


def _split_estimates(d: dict[str, Any]) -> dict[str, Any]:
    """Move the est_* fields into one `estimates` dict (un-prefixed)."""
    est = {k[len("est_") :]: d.pop(k) for k in list(d) if k in _EST}
    if est:
        d["estimates"] = est
    return d


class StaffingLeadCreate(LeadEstimates):
    subject: str = Field(min_length=3, max_length=500)
    account_id: uuid.UUID
    staffing_type: str
    lead_origin: str
    hiring_manager_contact_id: uuid.UUID | None = None
    estimated_positions: int | None = Field(default=None, ge=1, le=100)
    description: str | None = Field(default=None, max_length=4000)
    owner_user_id: uuid.UUID | None = None
    #: Leave the lead "Not assigned" for the team to take (0099).
    unassigned: bool = False
    #: Where the lead starts (0115): account · contact · account_hm · new_company.
    lead_start: str | None = None
    #: The contact a `contact` lead starts from (a contact on the account).
    contact_id: uuid.UUID | None = None


class StaffingLeadUpdate(LeadEstimates):
    subject: str | None = Field(default=None, min_length=3, max_length=500)
    staffing_type: str | None = None
    lead_origin: str | None = None
    hiring_manager_contact_id: uuid.UUID | None = None
    estimated_positions: int | None = Field(default=None, ge=1, le=100)
    description: str | None = Field(default=None, max_length=4000)


class LeadStatusChange(BaseModel):
    status: str
    reason: str | None = Field(default=None, max_length=2000)


class OwnerChange(BaseModel):
    owner_user_id: uuid.UUID


class RequirementDraft(RequirementMoney):
    title: str | None = Field(default=None, max_length=255)
    staffing_type: str | None = None
    positions: int | None = None
    location: str | None = Field(default=None, max_length=150)
    work_mode: str | None = None
    skills: str | None = Field(default=None, max_length=4000)
    description: str | None = Field(default=None, max_length=4000)
    start_date: date | None = None
    duration_months: int | None = Field(default=None, ge=1, le=120)
    owner_user_id: uuid.UUID | None = None
    #: Who works this role ("Working this role"), set as it is created.
    assignee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=25)


class LeadConvert(BaseModel):
    """What a lead becomes: ONE requirement holding the roles that were agreed.

    `roles` is the field; `requirements` is the name it had while a row WAS a
    requirement, kept so an older client is not met with a 422. Both mean the
    same thing now — roles of one engagement — which is the whole point of the
    change (see `StaffingService._create_requirement`).
    """

    #: The engagement's name. Defaults to the lead's subject.
    title: str | None = Field(default=None, max_length=255)
    roles: list[RequirementDraft] = Field(default_factory=list, max_length=25)
    requirements: list[RequirementDraft] = Field(default_factory=list, max_length=25)
    #: The hiring manager who confirmed the need, when the lead had none yet.
    hiring_manager_contact_id: uuid.UUID | None = None

    @property
    def role_rows(self) -> list[RequirementDraft]:
        return self.roles or self.requirements


class RequirementCreate(RequirementDraft):
    account_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    hiring_manager_contact_id: uuid.UUID | None = None
    #: The roles beneath this engagement. When absent, the draft fields above
    #: ARE the one role — the shape every caller sent before 2026-12-01.
    roles: list[RequirementDraft] | None = Field(default=None, max_length=25)


class RequirementUpdate(RequirementMoney):
    title: str | None = Field(default=None, max_length=255)
    staffing_type: str | None = None
    location: str | None = Field(default=None, max_length=150)
    work_mode: str | None = None
    skills: str | None = Field(default=None, max_length=4000)
    description: str | None = Field(default=None, max_length=4000)
    start_date: date | None = None
    duration_months: int | None = Field(default=None, ge=1, le=120)
    hiring_manager_contact_id: uuid.UUID | None = None


class StageChange(BaseModel):
    stage: str


class MoneyPreviewRow(RequirementMoney):
    staffing_type: str | None = None
    duration_months: int | None = Field(default=None, ge=1, le=120)
    positions: int | None = Field(default=None, ge=1, le=100)


class MoneyPreview(BaseModel):
    rows: list[MoneyPreviewRow] = Field(default_factory=list, max_length=25)


class PositionDecision(BaseModel):
    outcome: str
    reason: str | None = Field(default=None, max_length=2000)
    #: 0113 — a won seat's dates (Full-Time: start only) and a lost seat's
    #: countable reason (rate · competitor · client_hold · other).
    start_date: date | None = None
    end_date: date | None = None
    loss_reason: str | None = Field(default=None, max_length=20)


class PositionReopen(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class RoleCreate(BaseModel):
    """One role of a requirement. The money fields are optional in the API
    (imports and legacy rows have none) and required by the forms."""

    title: str = Field(min_length=1, max_length=255)
    staffing_type: str
    positions: int = Field(ge=1, le=100)
    start_date: str | None = None
    duration_months: int | None = Field(default=None, ge=1, le=120)
    skills: str | None = Field(default=None, max_length=4000)
    work_mode: str | None = None
    location: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
    bill_rate: float | None = None
    pay_rate: float | None = None
    vms_fee_pct: float | None = None
    salary: float | None = None
    fee_pct: float | None = None
    project_value: float | None = None
    project_cost: float | None = None

    def money(self) -> dict[str, Any]:
        return {
            f: getattr(self, f)
            for f in (
                "bill_rate",
                "pay_rate",
                "vms_fee_pct",
                "salary",
                "fee_pct",
                "project_value",
                "project_cost",
            )
        }


class RoleUpdate(BaseModel):
    """A partial edit. Only the keys SENT are changed, which is why every
    field is optional and the service reads `model_dump(exclude_unset=True)`
    rather than the whole model — otherwise an omitted field would be read as
    "clear it"."""

    model_config = {"extra": "forbid"}

    title: str | None = None
    staffing_type: str | None = None
    start_date: str | None = None
    duration_months: int | None = Field(default=None, ge=1, le=120)
    skills: str | None = None
    work_mode: str | None = None
    location: str | None = None
    description: str | None = None
    bill_rate: float | None = None
    pay_rate: float | None = None
    vms_fee_pct: float | None = None
    salary: float | None = None
    fee_pct: float | None = None
    project_value: float | None = None
    project_cost: float | None = None


class RoleAssign(BaseModel):
    """WHO should be on this role — the whole set, not a delta.

    An empty list is legitimate and means "nobody": a role can be unassigned
    while it waits for capacity, and refusing that would force a fake
    assignment to express it."""

    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class RequirementClose(BaseModel):
    """Ending a requirement early. The reason is REQUIRED (unlike a reopen's,
    which is optional) because this decides seats nobody judged individually —
    it is the only record of why they read lost."""

    reason: str = Field(min_length=1, max_length=2000)
    loss_reason: str | None = Field(default=None, max_length=20)


class RoleEventCreate(BaseModel):
    """A submittal or a client interview on a role (0113): counts and dates
    only — never who the candidates are."""

    kind: str = Field(max_length=30)
    occurred_on: date
    candidates: int = Field(ge=1, le=100)
    interview_round: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=2000)
    #: The position this is about (0114); omit for one covering the whole role.
    position_id: uuid.UUID | None = None


class PositionsAdd(BaseModel):
    count: int = Field(ge=1, le=100)
    reason: str | None = Field(default=None, max_length=2000)


# ---------------------------------------------------------------- screens


@router.get("/dashboard")
async def dashboard(
    actor: CurrentActor,
    session: DbSession,
    period: Annotated[str, Query(pattern="^(week|month|quarter|year|all)$")] = "month",
) -> dict[str, Any]:
    return await StaffingService(session, actor).dashboard(period=period)


@router.get("/dashboard/export.{fmt}")
async def export_dashboard(
    actor: CurrentActor,
    session: DbSession,
    fmt: str,
    period: Annotated[str, Query(pattern="^(week|month|quarter|year|all)$")] = "month",
):
    """The Today snapshot as a file — through the ONE audited export exit
    (ExportService.render writes the `export.generated` row)."""
    from src.routers.exports import _check_format, _stream
    from src.services.export_service import ExportService

    fmt_norm = _check_format(fmt)
    if actor.role == RECRUITER:
        # The file is the company snapshot; a recruiter's Today is not.
        raise PermissionDenied(
            "The Today export is the company snapshot - not part of a recruiter's view.",
            details={"code": "dashboard_export_not_for_recruiters"},
        )
    d = await StaffingService(session, actor).dashboard(period=period)
    c = d["cards"]
    rows: list[dict[str, Any]] = [
        {"Section": "Cards", "Item": "Accounts", "Value": c["accounts"]},
        {"Section": "Cards", "Item": "With agreement", "Value": c["with_agreement"]},
        {"Section": "Cards", "Item": "Dormant", "Value": c["dormant"]},
        {"Section": "Cards", "Item": "Open leads", "Value": c["open_leads"]},
        {"Section": "Cards", "Item": "Open opportunities", "Value": c["open_requirements"]},
        {"Section": "Cards", "Item": "Open positions", "Value": c["open_positions"]},
        {"Section": "Cards", "Item": "Positions won", "Value": c["positions_won"]},
        {"Section": "Cards", "Item": "Positions lost", "Value": c["positions_lost"]},
    ]
    rows += [
        {"Section": "Opportunities by type", "Item": r["label"], "Value": r["count"]}
        for r in d["requirements_by_type"]["rows"]
    ]
    rows += [
        {"Section": "Leads by status", "Item": r["label"], "Value": r["count"]}
        for r in d["leads_by_status"]["rows"]
    ]
    rows += [
        {"Section": "Positions", "Item": k.title(), "Value": d["positions"][k]}
        for k in ("won", "lost", "open")
    ]
    rows += [
        {"Section": "Top by positions won", "Item": r["name"], "Value": r["count"]}
        for r in d["top_positions_won"]
    ]
    rows += [
        {"Section": "Starts leaders (by start date)", "Item": r["name"], "Value": r["count"]}
        for r in d["top_starts"]
    ]
    rows += [
        {"Section": "Open reqs by account", "Item": r["name"], "Value": r["open_reqs"]}
        for r in d["top_accounts_open"]
    ]
    payload = await ExportService(session, actor).render(
        dataset="staffing_today",
        fmt=fmt_norm,
        headers=["Section", "Item", "Value"],
        rows=rows,
        filters={"period": period},
    )
    return _stream(payload, "staffing_today", fmt_norm)


@router.get("/summary/{entity}")
async def summary(actor: CurrentActor, session: DbSession, entity: str) -> dict[str, Any]:
    svc = StaffingService(session, actor)
    fn = {
        "accounts": svc.accounts_summary,
        "contacts": svc.contacts_summary,
        "leads": svc.leads_summary,
        "requirements": svc.requirements_summary,
    }.get(entity)
    if fn is None:
        from src.core.exceptions import NotFound

        raise NotFound("No such summary.")
    return await fn()


@router.get("/stats/accounts")
async def account_stats(
    actor: CurrentActor, session: DbSession, ids: Annotated[str, Query(max_length=8000)] = ""
) -> dict[str, Any]:
    return await StaffingService(session, actor).account_stats(parse_csv_uuid(ids, "ids") or [])


@router.get("/stats/contacts")
async def contact_stats(
    actor: CurrentActor, session: DbSession, ids: Annotated[str, Query(max_length=8000)] = ""
) -> dict[str, Any]:
    return await StaffingService(session, actor).contact_stats(parse_csv_uuid(ids, "ids") or [])


@router.get("/timeline")
async def timeline(
    actor: CurrentActor,
    session: DbSession,
    kind: Annotated[str, Query(pattern="^(account|contact|lead|requirement)$")],
    id: uuid.UUID,
) -> list[dict[str, Any]]:
    return await StaffingService(session, actor).timeline(kind=kind, entity_id=id)


# ---------------------------------------------------------------- summary


@router.get("/accounts/snapshot")
async def account_snapshot(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await StaffingService(session, actor).account_snapshot()


@router.get("/my-work")
async def my_work(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """The signed-in person's own queue — the roles they are on with seats
    still open, and the requirements they own. Self-scoped; read-only."""
    return await StaffingService(session, actor).my_work()


@router.get("/leaderboard")
async def leaderboard(
    actor: CurrentActor,
    session: DbSession,
    period: Annotated[str, Query(pattern="^(week|month|quarter|year|all)$")] = "month",
) -> dict[str, Any]:
    return await StaffingService(session, actor).leaderboard(period=period)


# ---------------------------------------------------------------- leads


@router.get("/leads")
async def list_leads(
    actor: CurrentActor,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
    status_: Annotated[str | None, Query(alias="status")] = None,
    owner_user_id: str | None = None,
    staffing_type: str | None = None,
    account_id: str | None = None,
    hiring_manager_contact_id: uuid.UUID | None = None,
    unassigned: bool = False,
    has_estimate: bool | None = None,
    market: Annotated[str | None, Query(pattern="^(net_new|existing_msa|existing_no_msa)$")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: str | None = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
) -> dict[str, Any]:
    items, total = await StaffingService(session, actor).list_leads(
        market=market,
        status=parse_csv_str(status_),
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        staffing_type=parse_csv_str(staffing_type),
        account_id=parse_csv_uuid(account_id, "account_id"),
        hiring_manager_contact_id=hiring_manager_contact_id,
        unassigned=unassigned,
        has_estimate=has_estimate,
        q=q,
        sort=sort,
        order=order,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return _page(items, total, page, page_size)


@router.get("/leads/counts")
async def lead_counts(actor: CurrentActor, session: DbSession) -> dict[str, int]:
    return await StaffingService(session, actor).lead_counts()


@router.post("/leads", status_code=status.HTTP_201_CREATED)
async def create_lead(
    actor: CurrentActor, session: DbSession, payload: StaffingLeadCreate
) -> dict[str, Any]:
    return await StaffingService(session, actor).create_lead(
        **_split_estimates(payload.model_dump())
    )


@router.get("/leads/{lead_id}/discovery")
async def lead_discovery(actor: CurrentActor, session: DbSession, lead_id: uuid.UUID) -> dict[str, Any]:
    """The lead's discovery meetings - who held them and what was learned."""
    return await StaffingService(session, actor).lead_discovery(lead_id)


@router.get("/leads/{lead_id}")
async def get_lead(actor: CurrentActor, session: DbSession, lead_id: uuid.UUID) -> dict[str, Any]:
    return await StaffingService(session, actor).get_lead(lead_id)


@router.patch("/leads/{lead_id}")
async def update_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, payload: StaffingLeadUpdate
) -> dict[str, Any]:
    return await StaffingService(session, actor).update_lead(
        lead_id, _split_estimates(payload.model_dump(exclude_unset=True))
    )


@router.post("/leads/{lead_id}/status")
async def change_lead_status(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, payload: LeadStatusChange
) -> dict[str, Any]:
    return await StaffingService(session, actor).set_lead_status(
        lead_id, status=payload.status, reason=payload.reason
    )


@router.post("/leads/{lead_id}/reassign")
async def reassign_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, payload: OwnerChange
) -> dict[str, Any]:
    return await StaffingService(session, actor).reassign_lead(lead_id, payload.owner_user_id)


@router.post("/leads/{lead_id}/convert")
async def convert_lead(
    actor: CurrentActor, session: DbSession, lead_id: uuid.UUID, payload: LeadConvert
) -> dict[str, Any]:
    return await StaffingService(session, actor).convert_lead(
        lead_id,
        [r.model_dump() for r in payload.role_rows],
        hiring_manager_contact_id=payload.hiring_manager_contact_id,
        title=payload.title,
    )


@router.delete("/leads/{lead_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_lead(actor: CurrentActor, session: DbSession, lead_id: uuid.UUID) -> None:
    await StaffingService(session, actor).delete_lead(lead_id)


# ---------------------------------------------------------------- requirements


@router.get("/requirements")
async def list_requirements(
    actor: CurrentActor,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
    status_: Annotated[str | None, Query(alias="status")] = None,
    owner_user_id: str | None = None,
    staffing_type: str | None = None,
    account_id: str | None = None,
    lead_id: str | None = None,
    hiring_manager_contact_id: uuid.UUID | None = None,
    position_outcome: Annotated[str | None, Query(pattern="^(won|lost|open)$")] = None,
    stage: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: str | None = None,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
) -> dict[str, Any]:
    items, total = await StaffingService(session, actor).list_requirements(
        position_outcome=position_outcome,
        role_stage=parse_csv_str(stage),
        status=parse_csv_str(status_),
        owner_user_id=parse_csv_uuid(owner_user_id, "owner_user_id"),
        staffing_type=parse_csv_str(staffing_type),
        account_id=parse_csv_uuid(account_id, "account_id"),
        lead_id=parse_csv_uuid(lead_id, "lead_id"),
        hiring_manager_contact_id=hiring_manager_contact_id,
        q=q,
        sort=sort,
        order=order,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return _page(items, total, page, page_size)


@router.post("/requirements", status_code=status.HTTP_201_CREATED)
async def create_requirement(
    actor: CurrentActor, session: DbSession, payload: RequirementCreate
) -> dict[str, Any]:
    return await StaffingService(session, actor).create_requirement(payload.model_dump())


@router.get("/requirements/{req_id}")
async def get_requirement(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID
) -> dict[str, Any]:
    return await StaffingService(session, actor).get_requirement(req_id)


@router.patch("/requirements/{req_id}")
async def update_requirement(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, payload: RequirementUpdate
) -> dict[str, Any]:
    return await StaffingService(session, actor).update_requirement(
        req_id, payload.model_dump(exclude_unset=True)
    )


@router.post("/requirements/{req_id}/stage")
async def set_requirement_stage(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, payload: StageChange
) -> dict[str, Any]:
    return await StaffingService(session, actor).set_requirement_stage(req_id, payload.stage)


@router.post("/money/preview")
async def money_preview(
    actor: CurrentActor, session: DbSession, payload: MoneyPreview
) -> dict[str, Any]:
    """What the rates a person is typing would earn — the forms' live profit,
    from the Formula Library (the browser never does the arithmetic)."""
    return StaffingService(session, actor).money_preview([r.model_dump() for r in payload.rows])


@router.post("/requirements/{req_id}/reassign")
async def reassign_requirement(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, payload: OwnerChange
) -> dict[str, Any]:
    return await StaffingService(session, actor).reassign_requirement(req_id, payload.owner_user_id)


@router.get("/requirements/{req_id}/leaderboard")
async def requirement_leaderboard(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID
) -> dict[str, Any]:
    """Who closed how many seats on this requirement. Credits the person who
    DECIDED each seat, not the requirement's owner."""
    return await StaffingService(session, actor).requirement_leaderboard(req_id)


@router.post("/requirements/{req_id}/roles", status_code=201)
async def add_role(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, payload: RoleCreate
) -> dict[str, Any]:
    """Add a role to a requirement — "this one also needs a QA"."""
    return await StaffingService(session, actor).add_role(
        req_id,
        title=payload.title,
        staffing_type=payload.staffing_type,
        positions=payload.positions,
        start_date=payload.start_date,
        duration_months=payload.duration_months,
        skills=payload.skills,
        work_mode=payload.work_mode,
        location=payload.location,
        description=payload.description,
        money=payload.money(),
    )


@router.patch("/requirements/{req_id}/roles/{role_id}")
async def update_role(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: RoleUpdate,
) -> dict[str, Any]:
    """Edit one role. Only the fields sent are touched."""
    return await StaffingService(session, actor).update_role(
        req_id, role_id, payload.model_dump(exclude_unset=True)
    )


@router.delete("/requirements/{req_id}/roles/{role_id}")
async def remove_role(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, role_id: uuid.UUID
) -> dict[str, Any]:
    """Delete a role nobody has worked yet. Refused once a seat is decided."""
    return await StaffingService(session, actor).remove_role(req_id, role_id)


@router.put("/requirements/{req_id}/roles/{role_id}/assignees")
async def assign_role(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: RoleAssign,
) -> dict[str, Any]:
    """Set who is working this role. PUT, not POST: the body is the complete
    set of people, so sending it twice leaves the same state."""
    return await StaffingService(session, actor).assign_role(req_id, role_id, payload.user_ids)


@router.post("/requirements/{req_id}/roles/{role_id}/stage")
async def set_role_stage(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: StageChange,
) -> dict[str, Any]:
    """Move ONE role along. The requirement's own stage follows from its
    roles, so there is nothing to set there."""
    return await StaffingService(session, actor).set_requirement_stage(
        req_id, payload.stage, role_id=role_id
    )


@router.post("/requirements/{req_id}/close")
async def close_requirement(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    payload: RequirementClose,
) -> dict[str, Any]:
    """The project is on hold or gone: close the requirement and decide every
    seat still open. Won seats keep their outcome."""
    return await StaffingService(session, actor).close_requirement(
        req_id, reason=payload.reason, loss_reason=payload.loss_reason
    )


@router.post("/requirements/{req_id}/positions/{position_id}/decide")
async def decide_position(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    position_id: uuid.UUID,
    payload: PositionDecision,
) -> dict[str, Any]:
    return await StaffingService(session, actor).decide_position(
        req_id,
        position_id,
        outcome=payload.outcome,
        reason=payload.reason,
        start_date=payload.start_date,
        end_date=payload.end_date,
        loss_reason=payload.loss_reason,
    )


@router.post("/requirements/{req_id}/positions/{position_id}/reopen")
async def reopen_position(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    position_id: uuid.UUID,
    payload: PositionReopen,
) -> dict[str, Any]:
    return await StaffingService(session, actor).reopen_position(
        req_id, position_id, reason=payload.reason
    )


@router.post("/requirements/{req_id}/positions")
async def add_positions(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, payload: PositionsAdd
) -> dict[str, Any]:
    return await StaffingService(session, actor).add_positions(
        req_id, count=payload.count, reason=payload.reason
    )


@router.delete(
    "/requirements/{req_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None
)
async def delete_requirement(actor: CurrentActor, session: DbSession, req_id: uuid.UUID) -> None:
    await StaffingService(session, actor).delete_requirement(req_id)


# ---------------------------------------------------------------- AE ramp & recency (0113)
#
# The client's "StaffMind Dashboard Outline". Every figure is composed from records
# that already exist, by StaffingRampService; the rules are
# staffing_ramp_rules and the money is revenue_formulas.


class BenchmarksUpdate(BaseModel):
    config: dict[str, Any]


@router.get("/requirements/{req_id}/events")
async def list_role_events(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Every submittal and interview logged on a requirement's roles."""
    return await StaffingRampService(session, actor).role_events(req_id)


@router.post("/requirements/{req_id}/roles/{role_id}/events", status_code=status.HTTP_201_CREATED)
async def log_role_event(
    actor: CurrentActor,
    session: DbSession,
    req_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: RoleEventCreate,
) -> dict[str, Any]:
    """Log submittals sent, or a client interview scheduled / completed.
    Returns the refreshed requirement."""
    return await StaffingRampService(session, actor).log_event(
        req_id,
        role_id,
        kind=payload.kind,
        occurred_on=payload.occurred_on,
        candidates=payload.candidates,
        interview_round=payload.interview_round,
        note=payload.note,
        position_id=payload.position_id,
    )


@router.delete("/requirements/{req_id}/events/{event_id}")
async def delete_role_event(
    actor: CurrentActor, session: DbSession, req_id: uuid.UUID, event_id: uuid.UUID
) -> dict[str, Any]:
    return await StaffingRampService(session, actor).delete_event(req_id, event_id)


@router.get("/meeting-source/suggest")
async def suggest_meeting_source(
    actor: CurrentActor,
    session: DbSession,
    account_id: uuid.UUID | None = None,
    contact_id: uuid.UUID | None = None,
    lead_id: uuid.UUID | None = None,
    requirement_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The likely meeting source for a meeting about to be logged, and why."""
    return await StaffingRampService(session, actor).suggest_meeting_source(
        account_id=account_id, contact_id=contact_id, lead_id=lead_id, requirement_id=requirement_id
    )


@router.get("/accounts/{account_id}/placements")
async def account_placements(
    actor: CurrentActor, session: DbSession, account_id: uuid.UUID
) -> dict[str, Any]:
    """Last interview, last deal, people working, roll-offs, Full-Time and SOW money."""
    return await StaffingRampService(session, actor).account_placements(account_id)


@router.get("/benchmarks")
async def get_benchmarks(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await StaffingRampService(session, actor).benchmarks()


@router.put("/benchmarks")
async def save_benchmarks(
    actor: CurrentActor, session: DbSession, payload: BenchmarksUpdate
) -> dict[str, Any]:
    """The whole config (PUT): targets, red flags, win %, alert limits."""
    return await StaffingRampService(session, actor).save_benchmarks(payload.config)


@router.get("/ramp/scorecard")
async def ramp_scorecard(
    actor: CurrentActor,
    session: DbSession,
    period: Annotated[str, Query(pattern="^(week|mtd|qtd)$")] = "week",
    team: Annotated[str, Query(pattern="^(all|mine)$")] = "all",
    staffing_type: str | None = None,
) -> dict[str, Any]:
    return await StaffingRampService(session, actor).scorecard(
        period=period, team=team, staffing_type=staffing_type
    )


@router.get("/ramp/pipeline")
async def ramp_pipeline(
    actor: CurrentActor, session: DbSession, staffing_type: str | None = None, period: str = "week"
) -> dict[str, Any]:
    return await StaffingRampService(session, actor).pipeline(
        staffing_type=staffing_type, period=period
    )


@router.get("/ramp/pipeline/roles")
async def ramp_pipeline_roles(
    actor: CurrentActor,
    session: DbSession,
    stage: str,
    staffing_type: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """The roles behind one opportunity bar of the pipeline funnel."""
    return await StaffingRampService(session, actor).pipeline_roles(
        stage=stage, staffing_type=staffing_type, page=page, page_size=page_size
    )


@router.get("/ramp/attention")
async def ramp_attention(actor: CurrentActor, session: DbSession, team: str = "all") -> dict[str, Any]:
    return await StaffingRampService(session, actor).attention(team=team)
