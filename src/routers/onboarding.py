"""Day-0 onboarding checklist — the org_admin's "is this org ready?" card.

Provision-on-view: loading the checklist runs `ensure_org_bootstrap`, so the
seeded catalogs (regions / service offerings / lead sources / statuses) are
always present and render as "done — review & customize". What remains
genuinely actionable are the human-judgment items seeding can't decide:
revenue targets and inviting the team.

Admin surface — org_admin / super_admin only (reps get 403).
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.models.lead_source import LeadSource
from src.models.lead_status_display import LeadStatusDisplay
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.models.target_bob_forecast import GtmTarget
from src.models.user import ApprovalStatus, User
from src.schemas.onboarding import ChecklistItem, OnboardingChecklist
from src.services.org_provisioning_service import ensure_org_bootstrap
from src.services.org_settings_service import OrgSettingsService

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])

_ADMIN_ROLES = frozenset({"org_admin", "super_admin"})
_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


@router.get("/checklist", response_model=OnboardingChecklist)
async def onboarding_checklist(
    actor: CurrentActor, session: DbSession
) -> OnboardingChecklist:
    """Return the Day-0 setup checklist for the actor's org.

    Provisions the org's catalogs on view (idempotent), then reports the real
    config state of each setup step with a deep-link to where it's fixed.
    """
    if actor.role not in _ADMIN_ROLES:
        raise PermissionDenied(
            "The onboarding checklist is available to org admins only.",
            details={"actor_role": actor.role, "required_any_of": sorted(_ADMIN_ROLES)},
        )

    # Provision-on-view: fill any empty catalog (idempotent, manual config wins).
    await ensure_org_bootstrap(session, actor.org_id)

    async def _count(model, *where) -> int:
        stmt = select(func.count()).select_from(model)
        for w in where:
            stmt = stmt.where(w)
        return (await session.execute(stmt)).scalar_one()

    regions = await _count(Region)  # global
    offerings = await _count(
        ServiceOffering,
        ServiceOffering.org_id == actor.org_id,
        ServiceOffering.is_active.is_(True),
    )
    sources = await _count(LeadSource, LeadSource.org_id == actor.org_id)
    statuses = await _count(
        LeadStatusDisplay, LeadStatusDisplay.org_id == actor.org_id
    )
    targets = await _count(GtmTarget, GtmTarget.org_id == actor.org_id)

    # Whether THIS org is the vendor's own. Decides whether the service-offering
    # step is something seeding does for you or something only you can answer.
    is_platform_org = bool(
        (
            await session.execute(
                select(Organization.is_platform).where(Organization.id == actor.org_id)
            )
        ).scalar_one_or_none()
    )
    team = await _count(
        User,
        User.org_id == actor.org_id,
        User.is_active.is_(True),
        User.approval_status == ApprovalStatus.APPROVED.value,
    )

    settings = await OrgSettingsService(session, actor).get_settings()
    fy = settings.fiscal_year_start_month
    fy_month = _MONTHS[fy - 1] if 1 <= fy <= 12 else str(fy)

    items = [
        # Fiscal year always has a value (defaults to January); it's a confirm,
        # not an empty-check — hence done + a "Change" affordance.
        ChecklistItem(
            key="fiscal_year", label="Fiscal year",
            done=True, detail=f"Starts {fy_month}",
            href="/settings", action="Change", auto=True,
        ),
        ChecklistItem(
            key="regions", label="Regions & currencies",
            done=regions > 0, detail=_plural(regions, "region"),
            href="/settings/regions", action="Review", auto=True,
        ),
        # Service offerings are auto-seeded for the PLATFORM org only — the
        # defaults are the vendor's own product lines, and seeding those into a
        # customer tenant fills their pickers with services they do not sell.
        # So for a customer this is a human-judgment item like targets: nobody
        # but them can say what they sell. `auto` follows that, otherwise the
        # checklist would promise an automatic step that never happens and the
        # org would sit at "6 of 7" with no explanation.
        ChecklistItem(
            key="service_offerings", label="Service offerings",
            done=offerings > 0,
            detail=(
                _plural(offerings, "offering")
                if offerings
                else "Add the services you sell"
            ),
            href="/settings/service-offerings",
            action="Review" if offerings else "Add offerings",
            auto=is_platform_org,
        ),
        ChecklistItem(
            key="lead_sources", label="Lead sources",
            done=sources > 0, detail=_plural(sources, "source"),
            href="/settings/lead-sources", action="Review", auto=True,
        ),
        ChecklistItem(
            key="lead_statuses", label="Lead statuses",
            done=statuses > 0, detail=f"{statuses} status{'es' if statuses != 1 else ''}",
            href="/settings/lead-statuses", action="Review", auto=True,
        ),
        # Human-judgment items — seeding can't decide these.
        ChecklistItem(
            key="targets", label="Revenue targets",
            done=targets > 0,
            detail=_plural(targets, "target") if targets else "No targets set yet",
            href="/revenue-attainment/targets", action="Set targets", auto=False,
        ),
        ChecklistItem(
            key="team", label="Invite your team",
            done=team > 1,
            detail=_plural(team, "active user"),
            href="/settings/users", action="Invite", auto=False,
        ),
    ]

    done_count = sum(1 for i in items if i.done)
    return OnboardingChecklist(
        complete=all(i.done for i in items),
        done_count=done_count,
        total=len(items),
        items=items,
    )
