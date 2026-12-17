
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.exceptions import PermissionDenied, Validation
from src.core.logging import get_logger
from src.core.secret_box import decrypt_for_org, encrypt_for_org
from src.models.org_integration_config import (
    FALLBACK_MODES,
    FALLBACK_PLATFORM,
    OrgIntegrationConfig,
)
from src.models.organization import Organization
from src.services import integration_config_rules as rules
from src.services.base import TenantScopedService

log = get_logger(__name__)

_PLATFORM_ENV: dict[str, dict[str, str]] = {
    "email": {"from_address": "SMTP_FROM_ADDRESS", "host": "SMTP_HOST",
              "username": "SMTP_USERNAME", "password": "SMTP_PASSWORD"},
    "teams": {"default_team_id": "GRAPH_OPPORTUNITY_TEAM_ID"},
    "microsoft_graph": {"tenant_id": "GRAPH_TENANT_ID", "client_id": "GRAPH_CLIENT_ID",
                        "client_secret": "GRAPH_CLIENT_SECRET"},
    "entra_sso": {"tenant_id": "ENTRA_TENANT_ID", "client_id": "ENTRA_CLIENT_ID",
                  "client_secret": "ENTRA_CLIENT_SECRET"},
    "llm": {"api_key": "ANTHROPIC_API_KEY"},
    "clm": {"base_url": "CLAIM_BASE_URL", "api_token": "CLAIM_API_TOKEN"},
    "delivery_pmo": {"base_url": "DELIVERY_PMO_BASE_URL",
                     "api_token": "DELIVERY_PMO_API_TOKEN"},
    "dynamics": {"base_url": "DYNAMICS_BASE_URL", "client_id": "DYNAMICS_CLIENT_ID",
                 "client_secret": "DYNAMICS_CLIENT_SECRET"},
    "fireflies": {"api_key": "FIREFLIES_API_KEY"},
    "notion": {"api_key": "NOTION_API_KEY"},
    "exa": {"api_key": "EXA_API_KEY"},
}


ORG_ENV_PREFIX = "ORGCFG"


def _org_env_values(
    slug: str, spec: rules.ConnectorSpec
) -> tuple[dict[str, Any], dict[str, str]]:
    key = (slug or "").strip().upper().replace("-", "_")
    if not key:
        return {}, {}
    config: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for f in spec.fields:
        name = f"{ORG_ENV_PREFIX}__{key}__{spec.key.upper()}__{f.name.upper()}"
        value = os.environ.get(name, "")
        if not value:
            continue
        if f.is_secret:
            secrets[f.name] = value
        else:
            config[f.name] = value
    return config, secrets


class IntegrationNotConfigured(Exception):  # noqa: N818 - reads as a state, not an error

    def __init__(self, connector: str, detail: str):
        self.connector = connector
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class ResolvedConnector:
    connector: str
    org_id: uuid.UUID
    source: str
    config: dict[str, Any]
    _secrets: dict[str, str]

    def secret(self, name: str) -> str:
        return self._secrets.get(name, "")

    @property
    def from_platform(self) -> bool:
        return self.source == "platform"


async def resolve_for_org(
    session: AsyncSession, org_id: uuid.UUID, connector: str
) -> ResolvedConnector:
    spec = rules.spec(connector)
    settings = get_settings()
    is_prod = settings.APP_ENV == "production"
    row = (
        await session.execute(
            select(OrgIntegrationConfig)
            .where(OrgIntegrationConfig.org_id == org_id)
            .where(OrgIntegrationConfig.connector == connector)
        )
    ).scalar_one_or_none()

    if row is not None and row.enabled:
        secrets = {
            name: decrypt_for_org(str(org_id), blob)
            for name, blob in (row.secrets_encrypted or {}).items()
        }
        missing = spec.missing(row.config or {}, secrets)
        if not missing:
            return ResolvedConnector(
                connector=connector, org_id=org_id, source="org",
                config=dict(row.config or {}), _secrets=secrets,
            )
        log.warning(
            "integration.org_config_incomplete",
            connector=connector, org_id=str(org_id), missing=list(missing),
        )

    org = (
        await session.execute(select(Organization.slug).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if org:
        env_config, env_secrets = _org_env_values(org, spec)
        if env_config or env_secrets:
            missing = spec.missing(env_config, env_secrets)
            if not missing:
                log.info(
                    "integration.org_env_used",
                    connector=connector, org_id=str(org_id), slug=org,
                )
                return ResolvedConnector(
                    connector=connector, org_id=org_id, source="org_env",
                    config=env_config, _secrets=env_secrets,
                )
            wanted = [
                f"{ORG_ENV_PREFIX}__{org.upper().replace('-', '_')}"
                f"__{spec.key.upper()}__{m.upper()}"
                for m in missing
            ]
            log.warning(
                "integration.org_env_incomplete",
                connector=connector, org_id=str(org_id), slug=org, missing=wanted,
            )
            raise IntegrationNotConfigured(
                connector,
                f"{spec.display_name} is partly configured for your "
                f"organization and cannot be used until it is complete. "
                f"Missing: {', '.join(wanted)}.",
            )

    granted = rules.spec(connector).ownership == rules.PLATFORM_OWNED or (
        row is not None and row.fallback_mode == FALLBACK_PLATFORM
    )
    if granted and rules.fallback_permitted(connector, is_production=is_prod):
        env = _PLATFORM_ENV.get(connector, {})
        config = {k: getattr(settings, v, "") for k, v in env.items()}
        secrets = {
            name: str(getattr(settings, env[name], "") or "")
            for name in spec.secret_names() if name in env
        }
        if not spec.missing(config, secrets):
            log.info(
                "integration.platform_fallback_used",
                connector=connector, org_id=str(org_id),
            )
            return ResolvedConnector(
                connector=connector, org_id=org_id, source="platform",
                config=config, _secrets=secrets,
            )

    if granted and not rules.fallback_permitted(connector, is_production=is_prod):
        log.warning(
            "integration.fallback_refused_in_production",
            connector=connector, org_id=str(org_id),
        )

    raise IntegrationNotConfigured(
        connector,
        f"{spec.display_name} is not configured for your organization. "
        f"{spec.capabilities_gated}",
    )


class IntegrationConfigService(TenantScopedService):

    ADMIN_ROLES = frozenset({"org_admin", "super_admin"})

    async def _row(self, connector: str) -> OrgIntegrationConfig | None:
        return (
            await self.session.execute(
                select(OrgIntegrationConfig)
                .where(OrgIntegrationConfig.org_id == self.org_id)
                .where(OrgIntegrationConfig.connector == connector)
            )
        ).scalar_one_or_none()

    async def resolve(self, connector: str) -> ResolvedConnector:
        return await resolve_for_org(self.session, self.org_id, connector)


    def _require_admin(self, connector: str) -> None:
        spec = rules.spec(connector)
        if not spec.is_tenant_owned:
            raise PermissionDenied(
                f"{spec.display_name} is configured by the platform, not by an "
                "organization.",
            )
        if self.actor.role not in self.ADMIN_ROLES:
            raise PermissionDenied(
                "Configuring integrations requires org_admin or super_admin.",
                details={"actor_role": self.actor.role},
            )

    async def save(
        self,
        connector: str,
        *,
        config: dict[str, Any] | None = None,
        secrets: dict[str, str | None] | None = None,
        enabled: bool | None = None,
    ) -> OrgIntegrationConfig:
        self._require_admin(connector)
        spec = rules.spec(connector)

        row = await self._row(connector)
        if row is None:
            row = OrgIntegrationConfig(org_id=self.org_id, connector=connector)
            self.session.add(row)
            await self.session.flush()

        if config is not None:
            row.config = {**(row.config or {}), **config}

        changed: list[str] = []
        if secrets:
            store = dict(row.secrets_encrypted or {})
            meta = dict(row.secret_meta or {})
            for name, value in secrets.items():
                if name not in spec.secret_names():
                    raise Validation(
                        f"{name!r} is not a secret of {spec.display_name}.",
                        details={"known": list(spec.secret_names())},
                    )
                if value is None:
                    continue
                if value == "":
                    store.pop(name, None)
                    meta.pop(name, None)
                else:
                    store[name] = encrypt_for_org(str(self.org_id), value)
                    meta[name] = {
                        "set_at": datetime.now(UTC).isoformat(),
                        "set_by_user_id": str(self.actor.user_id),
                    }
                changed.append(name)
            row.secrets_encrypted = store
            row.secret_meta = meta

        if enabled is not None:
            row.enabled = enabled

        if changed:
            row.last_test_at = None
            row.last_test_ok = None
            row.last_test_message = ""

        await self.session.flush()
        await self.write_audit(
            action="integration_config.saved",
            entity_type="org_integration_configs",
            entity_id=row.id,
            context={"connector": connector, "secrets_changed": sorted(changed),
                     "enabled": row.enabled},
        )
        return row

    async def set_fallback_mode(self, connector: str, mode: str) -> OrgIntegrationConfig:
        if mode not in FALLBACK_MODES:
            raise Validation(
                f"Unknown fallback mode {mode!r}.",
                details={"allowed": list(FALLBACK_MODES)},
            )
        row = await self._row(connector)
        if row is None:
            row = OrgIntegrationConfig(org_id=self.org_id, connector=connector)
            self.session.add(row)
        previous = row.fallback_mode
        row.fallback_mode = mode
        await self.session.flush()
        await self.write_audit(
            action="integration_config.fallback_changed",
            entity_type="org_integration_configs",
            entity_id=row.id,
            context={"connector": connector, "previous": previous, "new": mode},
        )
        return row

    async def describe_all(self) -> list[dict]:
        rows = {
            r.connector: r
            for r in (
                await self.session.execute(
                    select(OrgIntegrationConfig).where(
                        OrgIntegrationConfig.org_id == self.org_id
                    )
                )
            ).scalars().all()
        }
        out = []
        for entry in rules.describe():
            row = rows.get(entry["key"])
            out.append({
                **entry,
                "configured": bool(row and row.enabled),
                "fallback_mode": row.fallback_mode if row else "fail_closed",
                "secrets_set": sorted((row.secrets_encrypted or {}).keys()) if row else [],
                "config": dict(row.config or {}) if row else {},
                "last_test_at": row.last_test_at.isoformat() if row and row.last_test_at else None,
                "last_test_ok": row.last_test_ok if row else None,
                "last_test_message": row.last_test_message if row else "",
            })
        return out
