"""Org-settings HTTP routes — read + patch tunables. Spec: NFR-11."""

from __future__ import annotations

from fastapi import APIRouter

from src.core.deps import CurrentActor, DbSession
from src.core.division import research_open, route_allowed
from src.schemas.org_settings import (
    OrgSettingsRead,
    OrgSettingsSchemaItem,
    OrgSettingsSchemaResponse,
    OrgSettingsUpdate,
)
from src.services.base import ActorContext
from src.services.org_settings_service import OrgSettings, OrgSettingsService

router = APIRouter(prefix="/api/v1/org/settings", tags=["org-settings"])


def _read(s: OrgSettings, actor: ActorContext) -> OrgSettingsRead:
    division = actor.access_policy.division
    return OrgSettingsRead(
        dedup_auto_merge_threshold=s.dedup_auto_merge_threshold,
        dedup_suggest_threshold=s.dedup_suggest_threshold,
        down_size_approval_threshold=s.down_size_approval_threshold,
        fiscal_year_start_month=s.fiscal_year_start_month,
        research_enabled=s.research_enabled,
        person_research_enabled=s.person_research_enabled,
        research_budget_usd_month=s.research_budget_usd_month,
        research_subject_cap_usd_month=s.research_subject_cap_usd_month,
        # On, open to this division, AND reachable by this role: a recruiter's
        # routes do not include research, so a research link must not show.
        research_available=(
            s.research_enabled
            and research_open(division)
            and route_allowed(division, actor.role, "/api/v1/research")
        ),
    )


@router.get("", response_model=OrgSettingsRead)
async def get_settings(actor: CurrentActor, session: DbSession) -> OrgSettingsRead:
    svc = OrgSettingsService(session, actor)
    return _read(await svc.get_settings(), actor)


@router.patch("", response_model=OrgSettingsRead)
async def patch_settings(
    actor: CurrentActor, session: DbSession, body: OrgSettingsUpdate
) -> OrgSettingsRead:
    svc = OrgSettingsService(session, actor)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    return _read(await svc.update_settings(updates), actor)


@router.get("/schema", response_model=OrgSettingsSchemaResponse)
async def get_settings_schema(
    actor: CurrentActor, session: DbSession
) -> OrgSettingsSchemaResponse:
    items = [OrgSettingsSchemaItem(**i) for i in OrgSettingsService.describe()]
    return OrgSettingsSchemaResponse(items=items)
