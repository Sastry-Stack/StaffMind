"""Resolve an integration's configuration for ONE organization.

Every integration asks this module the same question — "what are my
credentials?" — and gets one of three answers:

  * the ORG's own configuration,
  * the PLATFORM's env vars, but only where that is explicitly granted and
    permitted, and never silently,
  * a refusal naming what has stopped working.

THE RULING THIS MODULE EXISTS TO ENFORCE
----------------------------------------
There is no implicit fallback. `email_rules` argued the opposite — that falling
back to the deployment mailbox was kinder than failing — and that reasoning was
correct for one tenant and dangerous for two. With a second customer the
failure mode stops being "no mail" and becomes "mail from the wrong company".

Every leak in the Phase 9 finding list is a silent fallback doing exactly what
it was written to do: `GRAPH_OPPORTUNITY_TEAM_ID or "default-team"` posting a
customer's stalled deals into the vendor's Teams; `SMTP_FROM_ADDRESS` sending
their proposal from the vendor's mailbox; `get_llm_client()` running their
agents on the vendor's Anthropic account.

So fail-closed is the default and the only state a new tenant is created in.
`fallback_mode='platform'` exists solely as the migration lever for the ONE
tenant that predates this: per connector, platform-granted, audited on every
use, and removed connector by connector.
"""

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

#: Env var names a connector falls back to, when fallback is granted. The ONLY
#: place the old global names are still written down — so "which connectors
#: still depend on deployment-wide credentials" is one list, not a grep.
_PLATFORM_ENV: dict[str, dict[str, str]] = {
    "email": {"from_address": "SMTP_FROM_ADDRESS", "host": "SMTP_HOST",
              "username": "SMTP_USERNAME", "password": "SMTP_PASSWORD"},
    "teams": {"default_team_id": "GRAPH_OPPORTUNITY_TEAM_ID"},
    "microsoft_graph": {"tenant_id": "GRAPH_TENANT_ID", "client_id": "GRAPH_CLIENT_ID",
                        "client_secret": "GRAPH_CLIENT_SECRET"},
    # The incumbent's SSO credentials, which have always lived here. This
    # mapping is what lets Pinacca keep signing in through the new per-org
    # code path without a single env value changing (Phase 8). It is read
    # ONLY for an org whose `fallback_mode` is `platform`.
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


#: Prefix for PER-ORGANIZATION environment configuration.
#:
#:     ORGCFG__<ORG_SLUG>__<CONNECTOR>__<FIELD>
#:
#: for example
#:
#:     ORGCFG__APPSTEK__ENTRA_SSO__TENANT_ID
#:     ORGCFG__APPSTEK__ENTRA_SSO__CLIENT_ID
#:     ORGCFG__APPSTEK__ENTRA_SSO__CLIENT_SECRET
#:
#: WHY THIS EXISTS ALONGSIDE THE DATABASE ROW
#: ------------------------------------------
#: The `org_integration_configs` table is the self-service path: a tenant
#: administrator types their own credentials into their own settings screen.
#: That is where this ends up. It is not where it starts, for two reasons.
#:
#: First, `secret_box` still derives its data-encryption key from the
#: token-signing key (M-6), which SEC-04 prohibits. Until that is separated,
#: a client secret is better held by the deployment's secret store than
#: encrypted with a key that is not supposed to be protecting it.
#:
#: Second, onboarding an organization should not require a working admin UI
#: for every connector before the organization can sign in at all.
#:
#: Deliberately NOT read from pydantic settings: the names are not known at
#: class-definition time, because they contain an org slug. The slug is the
#: key because it is immutable (TEN-01) — an org id would be unreadable in a
#: deployment config and a display name can change.
ORG_ENV_PREFIX = "ORGCFG"


def _org_env_values(
    slug: str, spec: rules.ConnectorSpec
) -> tuple[dict[str, Any], dict[str, str]]:
    """This org's connector values from the environment, if any.

    Returns `(config, secrets)` split the same way the database row splits
    them, so the caller treats all sources identically.
    """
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
    """This organization has no usable configuration for this connector.

    Carries the human sentence rather than the connector key, because the
    person who sees it is a tenant administrator who did not choose our
    internal names. `capabilities_gated` tells them what stopped, which is the
    thing they actually noticed.
    """

    def __init__(self, connector: str, detail: str):
        self.connector = connector
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class ResolvedConnector:
    connector: str
    org_id: uuid.UUID
    #: 'org' or 'platform'. Anything consuming this should log which.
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
    """The credentials an organization should use, or an honest refusal.

    THE ONE IMPLEMENTATION. `IntegrationConfigService.resolve` delegates here.

    WHY IT TAKES AN ORG ID RATHER THAN LIVING ONLY ON THE SERVICE
    -------------------------------------------------------------
    Every other consumer of a connector runs inside a request that already has
    an `ActorContext`, so a tenant-scoped service was the natural home. Entra
    SSO is the exception, and it is not an oversight: at `/auth/sso/start`
    there IS no actor. Nobody has authenticated — authenticating is the thing
    we are about to do. All we have is an organization, resolved from the
    email domain the visitor typed.

    The alternative was to mint a synthetic actor just to read a config row,
    which would mean inventing a principal on the anonymous edge of the auth
    flow and giving it a tenant. That is a worse idea than a function that
    takes the org id it actually needs.

    So the scoping here is the ARGUMENT, and every caller must have earned
    that org id from something trustworthy. `resolve_org_by_email_domain` is
    the only path that produces one before authentication.
    """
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

    # PER-ORG ENVIRONMENT — the onboarding path (see ORG_ENV_PREFIX).
    #
    # Sits BELOW the database row on purpose. A tenant administrator who has
    # typed credentials into their own settings screen should see those
    # credentials used; if the environment silently outranked them, the screen
    # would be showing one thing while the product did another.
    #
    # It sits ABOVE the platform fallback for the opposite reason: values
    # named for THIS org are never a shared default, so using them can never
    # make one tenant act as another.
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
            # HALF A CONFIGURATION REFUSES. It does not fall through.
            #
            # The first cut logged this and carried on to the platform
            # fallback, and a test caught what that means: an organization
            # with two of its three Entra variables set was handed the
            # DEPLOYMENT's credentials and sent to another company's directory
            # to authenticate. The operator who set those two variables would
            # have had no reason to look again — it worked.
            #
            # Partial presence is evidence of intent to self-configure, and
            # that intent outranks any fallback grant. A warning in a log is
            # not a control; nobody reads logs during onboarding.
            #
            # The missing NAMES are reported because they are variable names,
            # not secrets, and the person reading this needs them.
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

    # Platform fallback — granted, permitted, and never silent.
    #
    # OWNERSHIP SAYS WHOSE CREDENTIAL IT IS; `fallback_mode` IS A MIGRATION
    # LEVER FOR THE TENANT-OWNED ONES. A PLATFORM_OWNED connector has no
    # tenant credential to migrate away from, so requiring a per-tenant row
    # before the platform may use its OWN vendor key is incoherent: it makes
    # a capability the install pays for unreachable until someone writes a
    # row by hand, for every org, through a screen that does not exist.
    #
    # This is NOT the leak the fail-closed default exists to stop. That leak
    # is ACTING AS THE WRONG COMPANY — mail from the vendor's domain, auth
    # against the vendor's directory, a customer's agents billed to the
    # vendor's Anthropic account. It is a property of connectors that speak
    # or authenticate ON A TENANT'S BEHALF, which is why every one of those
    # stays TENANT_OWNED and still needs its row.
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
            # Audited on EVERY use, so "we are still on the shared
            # credential" is a number on a dashboard rather than a
            # forgotten state nobody revisits.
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
    """Read and write this org's integration configuration."""

    #: Who may configure a TENANT-owned connector. Deliberately the same set
    #: `llm_config_service` already used — consolidating, not inventing.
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
        """The credentials this org should use, or an honest refusal.

        Delegates to the module-level `resolve_for_org`, which is the one
        implementation. See its docstring for why it exists separately.
        """
        return await resolve_for_org(self.session, self.org_id, connector)

    # ------------------------------------------------------------ writing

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
        """Write configuration. Secrets follow the three-case convention.

        `None` for a secret means LEAVE IT ALONE; `""` means CLEAR IT; a value
        replaces it. That convention already existed in two places
        (`llm_config_service`, `email_integration`) and is standardised here —
        without it, every save would have to re-send every secret, which means
        the UI has to hold plaintext it should never have.
        """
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
            # A green tick beside a credential that has since changed is a lie.
            row.last_test_at = None
            row.last_test_ok = None
            row.last_test_message = ""

        await self.session.flush()
        await self.write_audit(
            action="integration_config.saved",
            entity_type="org_integration_configs",
            entity_id=row.id,
            # Never the secret. Only WHICH secrets moved.
            context={"connector": connector, "secrets_changed": sorted(changed),
                     "enabled": row.enabled},
        )
        return row

    async def set_fallback_mode(self, connector: str, mode: str) -> OrgIntegrationConfig:
        """Grant or revoke the platform fallback. PLATFORM ROLES ONLY.

        Not gated here — the route layer owns the platform/tenant boundary and
        this module refuses to invent a second one. What it does enforce is
        that the mode is real and that the grant is audited with the actor
        named, because "who turned the shared credential back on" is the
        question that gets asked after an incident.
        """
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
        """The catalogue plus this org's status for each. Masks only."""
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
