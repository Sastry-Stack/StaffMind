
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
    if actor.role not in _ADMIN_ROLES:
        raise PermissionDenied(
            "The onboarding checklist is available to org admins only.",
            details={"actor_role": actor.role, "required_any_of": sorted(_ADMIN_ROLES)},
        )

    await ensure_org_bootstrap(session, actor.org_id)

    async def _count(model, *where) -> int:
        stmt = select(func.count()).select_from(model)
        for w in where:
            stmt = stmt.where(w)
        return (await session.execute(stmt)).scalar_one()

    regions = await _count(Region)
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
