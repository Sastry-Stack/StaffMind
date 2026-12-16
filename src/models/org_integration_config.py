"""Per-organization integration configuration — the one place credentials live.

THE PROBLEM
-----------
Every outbound integration read a global environment variable and took no org
parameter: CLM, Delivery PMO, Dynamics, Microsoft Graph, Entra, Fireflies,
Notion, SMTP. Eight connectors, one set of credentials, no way for a second
customer to use their own. Worse than inconvenient: with one global Entra app,
AppsTek's staff could not sign in from their own directory at all, and with one
global Teams team their deal names would post into Pinacca's.

WHY THIS SHAPE, AND NOT A NINTH MECHANISM
-----------------------------------------
Two per-org configuration stores already existed and disagreed:

  * `llm_configs` — a proper table: tenant-scoped, encrypted, masked on read.
  * `organizations.settings` JSONB — which had quietly accumulated an
    `email_integration` block *containing an encrypted SMTP password*.

This generalises the first and drains the second. `llm_configs` folds in behind
a facade so its API and settings screen are untouched; `organizations.settings`
goes back to being what it is good at — bounded business tunables like
`fiscal_year_start_month` — and a tripwire test keeps credentials out of it.

A third store would have been the easy thing and the wrong one (rule 12).

THE `fallback_mode` COLUMN IS THE MIGRATION STRATEGY
----------------------------------------------------
Pinacca's integrations work today on global environment variables. Switching
every connector to per-org config in one step would break them all at once. So
each org x connector carries a mode:

  fail_closed  — no configuration means an honest refusal naming the connector.
                 The ONLY mode a new tenant is ever created in.
  platform     — fall back to the deployment's environment variables. Granted
                 to Pinacca per connector, audited, visible on their own
                 settings screen, and removed one connector at a time.

The asymmetry is deliberate and is the whole plan: the OLD tenant loses its
fallback gradually, with a rollback at each step; the NEW tenant never has one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

#: Fall back to the deployment's env vars when this org has no config.
FALLBACK_PLATFORM = "platform"
#: Refuse honestly instead. The default, and the only mode a new tenant gets.
FALLBACK_FAIL_CLOSED = "fail_closed"
FALLBACK_MODES = (FALLBACK_FAIL_CLOSED, FALLBACK_PLATFORM)


class OrgIntegrationConfig(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "org_integration_configs"

    #: Which connector this row configures. A string rather than an enum
    #: because the catalogue lives in `integration_config_rules` — a pure
    #: module a reviewer can read — and adding a connector should not need a
    #: migration.
    connector: Mapped[str] = mapped_column(String(40), nullable=False)

    #: Park a configuration without deleting its credentials. The `LlmConfig`
    #: precedent: an operator turning something off for an afternoon should not
    #: have to re-enter a secret to turn it back on.
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    #: NON-SECRET settings: base urls, tenant ids, client ids, team ids,
    #: from-addresses, region→channel maps, model routes.
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    #: `{secret_name: ciphertext}`. One row can hold several — a client secret
    #: AND an api token — which is why this is a map rather than a column.
    secrets_encrypted: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    #: `{secret_name: {set_at, set_by_user_id, rotation_due_at}}`.
    #: Audit-grade facts that masking cannot give: a masked value tells you a
    #: secret exists, not when it was last rotated or by whom.
    secret_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}", default=dict
    )

    #: See the module docstring. Platform-role-only to set to `platform`.
    fallback_mode: Mapped[str] = mapped_column(
        String(16), nullable=False,
        server_default=FALLBACK_FAIL_CLOSED, default=FALLBACK_FAIL_CLOSED,
    )

    #: Result of the last real call. The settings screen shows truth, not hope
    #: — and rotating a secret clears it, because a stale green tick beside a
    #: changed credential is a lie.
    last_test_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str] = mapped_column(
        String(500), nullable=False, default=""
    )

    __table_args__ = (
        UniqueConstraint("org_id", "connector", name="uq_org_integration_org_connector"),
    )

    def __repr__(self) -> str:
        return f"<OrgIntegrationConfig {self.connector} org={self.org_id}>"


class OrgWebhookEndpoint(Base, IdMixin, TenantMixin, TimestampMixin):
    """An inbound webhook endpoint belonging to ONE organization.

    WHY A SEPARATE TABLE
    --------------------
    Inbound is a different access pattern from outbound. It is looked up by an
    unguessable public token rather than by (org, connector), and rotation
    needs TWO live secrets at once so a caller is not cut off mid-rotation.
    Forcing that into the config row above would have meant a nullable token
    column and a second secret map on every outbound connector too.

    Same service module, same secret box, same masking, same audit vocabulary —
    one capability, two persistence shapes (rule 12).

    WHAT IT FIXES
    -------------
    Finding C-1, the cross-tenant WRITE vector. `_verify_shared_secret`
    compared against a deployment-wide env var, and the tenant came from an
    `org_slug` field in the request BODY. The secret proved "you are an
    integration", never "you are THIS tenant's integration" — so any holder of
    the CLM, PMO or lead-capture secret could write into any tenant by changing
    one string.
    """

    __tablename__ = "org_webhook_endpoints"

    #: `clm` | `pmo_actuals` | `lead_capture` | `teams_message` | `teams_meeting`
    kind: Mapped[str] = mapped_column(String(40), nullable=False)

    #: The URL segment. 32 random bytes, urlsafe. Unguessable, and globally
    #: unique because it is what identifies the tenant — the whole point is
    #: that the credential names the org, not the payload.
    public_token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")

    #: The PREVIOUS secret, still accepted until it expires. Rotation without
    #: an outage: a caller that has not picked up the new value yet keeps
    #: working for the overlap window instead of failing at 3am.
    prev_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prev_secret_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    #: `hmac_sha256` (API-12 wants a signature) or `shared_secret` for callers
    #: that cannot sign. Per endpoint, so one legacy caller does not hold every
    #: other integration back.
    signature_scheme: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="hmac_sha256", default="hmac_sha256"
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    #: EVT-09 asks for per-tenant webhook LOGS. These four answer "is this
    #: integration alive?" without opening the tenant's data.
    last_called_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_status: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    last_error: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    call_count: Mapped[int] = mapped_column(
        nullable=False, server_default="0", default=0
    )

    __table_args__ = (
        UniqueConstraint("org_id", "kind", name="uq_org_webhook_org_kind"),
    )

    def __repr__(self) -> str:
        return f"<OrgWebhookEndpoint {self.kind} org={self.org_id}>"
