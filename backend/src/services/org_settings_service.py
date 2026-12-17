
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from src.core.config import get_settings as _platform_settings
from src.core.exceptions import NotFound, Validation
from src.models.organization import Organization
from src.services.base import TenantScopedService


@dataclass(frozen=True, slots=True)
class _SettingSpec:
    key: str
    default: Any
    min_value: Any
    max_value: Any
    type_: type
    description: str


_REGISTRY: dict[str, _SettingSpec] = {
    s.key: s
    for s in (
        _SettingSpec(
            key="dedup_auto_merge_threshold",
            default=0.92,
            min_value=0.5,
            max_value=1.0,
            type_=float,
            description="pg_trgm similarity above which Dynamics ingest auto-merges.",
        ),
        _SettingSpec(
            key="dedup_suggest_threshold",
            default=0.6,
            min_value=0.3,
            max_value=0.95,
            type_=float,
            description="pg_trgm similarity above which a dedup candidate is surfaced.",
        ),
        _SettingSpec(
            key="down_size_approval_threshold",
            default=25.0,
            min_value=0.0,
            max_value=100.0,
            type_=float,
            description="TCV reduction % above which sales_manager+ approval is required.",
        ),
        _SettingSpec(
            key="fiscal_year_start_month",
            default=1,
            min_value=1,
            max_value=12,
            type_=int,
            description="Month (1-12) the fiscal year starts on.",
        ),
        _SettingSpec(
            key="research_enabled",
            default=False,
            min_value=False,
            max_value=True,
            type_=bool,
            description="Switches company research on for the whole organization.",
        ),
        _SettingSpec(
            key="person_research_enabled",
            default=True,
            min_value=False,
            max_value=True,
            type_=bool,
            description="Allows research about people (read only while company research is on).",
        ),
        _SettingSpec(
            key="research_budget_usd_month",
            default=50.0,
            min_value=0.0,
            max_value=_platform_settings().RESEARCH_BUDGET_CEILING_USD,
            type_=float,
            description="Monthly USD the organization may spend on company research.",
        ),
        _SettingSpec(
            key="research_subject_cap_usd_month",
            default=5.0,
            min_value=0.0,
            max_value=100.0,
            type_=float,
            description="Monthly USD cap on research spent on any one company or person.",
        ),
    )
}


@dataclass(frozen=True, slots=True)
class OrgSettings:

    dedup_auto_merge_threshold: float
    dedup_suggest_threshold: float
    down_size_approval_threshold: float
    fiscal_year_start_month: int
    research_enabled: bool
    person_research_enabled: bool
    research_budget_usd_month: float
    research_subject_cap_usd_month: float


class OrgSettingsService(TenantScopedService):

    async def _load_org(self) -> Organization:
        stmt = select(Organization).where(Organization.id == self.org_id)
        org = (await self.session.execute(stmt)).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        return org

    async def get_settings(self) -> OrgSettings:
        org = await self._load_org()
        raw: dict[str, Any] = org.settings or {}
        return OrgSettings(
            dedup_auto_merge_threshold=float(
                raw.get("dedup_auto_merge_threshold",
                        _REGISTRY["dedup_auto_merge_threshold"].default)
            ),
            dedup_suggest_threshold=float(
                raw.get("dedup_suggest_threshold",
                        _REGISTRY["dedup_suggest_threshold"].default)
            ),
            down_size_approval_threshold=float(
                raw.get("down_size_approval_threshold",
                        _REGISTRY["down_size_approval_threshold"].default)
            ),
            fiscal_year_start_month=int(
                raw.get("fiscal_year_start_month",
                        _REGISTRY["fiscal_year_start_month"].default)
            ),
            research_enabled=raw.get(
                "research_enabled", _REGISTRY["research_enabled"].default
            ) is True,
            person_research_enabled=raw.get(
                "person_research_enabled", _REGISTRY["person_research_enabled"].default
            ) is True,
            research_budget_usd_month=float(
                raw.get("research_budget_usd_month",
                        _REGISTRY["research_budget_usd_month"].default)
            ),
            research_subject_cap_usd_month=float(
                raw.get("research_subject_cap_usd_month",
                        _REGISTRY["research_subject_cap_usd_month"].default)
            ),
        )

    async def update_settings(self, updates: dict[str, Any]) -> OrgSettings:
        self.require_role("org_admin", "super_admin", "exec")
        org = await self._load_org()
        new_settings: dict[str, Any] = dict(org.settings or {})

        for key, value in updates.items():
            spec = _REGISTRY.get(key)
            if spec is None:
                raise Validation(f"Unknown setting: {key!r}.")
            if spec.type_ is bool and not isinstance(value, bool):
                raise Validation(f"Setting {key!r} must be true or false.")
            try:
                coerced = spec.type_(value)
            except (TypeError, ValueError) as e:
                raise Validation(
                    f"Setting {key!r} must be {spec.type_.__name__}; got {value!r}."
                ) from e
            if not (spec.min_value <= coerced <= spec.max_value):
                raise Validation(
                    f"Setting {key!r} must be in [{spec.min_value}, {spec.max_value}]; "
                    f"got {coerced!r}."
                )
            new_settings[key] = coerced

        org.settings = new_settings
        flag_modified(org, "settings")
        await self.session.flush()
        await self.write_audit(
            action="org_settings.updated",
            entity_type="organizations",
            entity_id=org.id,
            context={"updated_keys": list(updates.keys())},
        )
        return await self.get_settings()

    @staticmethod
    def known_keys() -> list[str]:
        return list(_REGISTRY.keys())

    @staticmethod
    def describe() -> list[dict[str, Any]]:
        return [
            {
                "key": s.key,
                "default": s.default,
                "min": s.min_value,
                "max": s.max_value,
                "type": s.type_.__name__,
                "description": s.description,
            }
            for s in _REGISTRY.values()
        ]
