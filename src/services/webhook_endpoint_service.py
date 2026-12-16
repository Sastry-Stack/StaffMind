"""Per-tenant inbound webhook credentials.

THE DEFECT (finding C-1, the cross-tenant WRITE vector)
-------------------------------------------------------
`_verify_shared_secret` compared a presented secret against a deployment-wide
environment variable. The ORGANIZATION was then taken from an `org_slug` field
in the request BODY.

Those two facts are unrelated to each other, and that is the whole bug. The
secret proved "you are an integration". It never proved "you are THIS tenant's
integration". So any holder of `CLAIM_WEBHOOK_SECRET`, `PMO_ACTUALS_WEBHOOK_SECRET`
or `LEAD_CAPTURE_WEBHOOK_SECRET` — which means every system integrated with the
first tenant — could write leads, revenue actuals and contract statuses into
any other tenant by changing one string in a payload. Under a system actor with
leadership scope.

THE FIX: THE CREDENTIAL IDENTIFIES THE ORG
------------------------------------------
A per-org endpoint carries an unguessable `public_token` in its URL and a
secret of its own. The org is resolved from the token; the secret authenticates
against THAT org's row. `org_slug` in the body becomes a validated selector — a
mismatch is a refusal and an audit row, never a silent accept (RES-03).

ROTATION IS NOT AN OUTAGE
-------------------------
`prev_secret_encrypted` stays valid for an overlap window, so a caller that has
not picked up the new value keeps working rather than failing at 3am. Without
it, "rotate the secret" and "break the integration" are the same operation, and
secrets that cannot be rotated safely do not get rotated.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger
from src.core.secret_box import decrypt_for_org, encrypt_for_org
from src.models.org_integration_config import OrgWebhookEndpoint
from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization

log = get_logger(__name__)

WEBHOOK_KINDS = (
    "clm", "pmo_actuals", "lead_capture", "teams_message", "teams_meeting",
)

#: How long a rotated-out secret stays valid. Long enough for an operator to
#: update a caller during a working day; short enough that a leaked old secret
#: is not useful for long.
ROTATION_OVERLAP = timedelta(days=14)


def new_public_token() -> str:
    return secrets.token_urlsafe(32)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


async def ensure_endpoint(
    session: AsyncSession, *, org_id: uuid.UUID, kind: str, secret: str | None = None
) -> tuple[OrgWebhookEndpoint, str | None]:
    """Create this org's endpoint for `kind` if absent. Idempotent.

    Returns (row, plaintext_secret_or_None). The plaintext comes back exactly
    ONCE, at creation — it is never readable again, which is what SEC-04's
    "write-only" means in practice.
    """
    if kind not in WEBHOOK_KINDS:
        raise ValueError(f"Unknown webhook kind {kind!r}.")

    row = (
        await session.execute(
            select(OrgWebhookEndpoint)
            .where(OrgWebhookEndpoint.org_id == org_id)
            .where(OrgWebhookEndpoint.kind == kind)
        )
    ).scalar_one_or_none()
    if row is not None:
        return row, None

    plaintext = secret or new_secret()
    row = OrgWebhookEndpoint(
        org_id=org_id,
        kind=kind,
        public_token=new_public_token(),
        secret_encrypted=encrypt_for_org(str(org_id), plaintext),
    )
    session.add(row)
    await session.flush()
    log.info("webhook.endpoint_created", org_id=str(org_id), kind=kind)
    return row, plaintext


async def rotate_secret(
    session: AsyncSession, *, org_id: uuid.UUID, kind: str
) -> tuple[OrgWebhookEndpoint, str]:
    """Issue a new secret, keeping the previous one valid for the overlap."""
    row = (
        await session.execute(
            select(OrgWebhookEndpoint)
            .where(OrgWebhookEndpoint.org_id == org_id)
            .where(OrgWebhookEndpoint.kind == kind)
        )
    ).scalar_one()

    plaintext = new_secret()
    row.prev_secret_encrypted = row.secret_encrypted
    row.prev_secret_expires_at = datetime.now(UTC) + ROTATION_OVERLAP
    row.secret_encrypted = encrypt_for_org(str(org_id), plaintext)
    await session.flush()
    log.info("webhook.secret_rotated", org_id=str(org_id), kind=kind)
    return row, plaintext


async def resolve_org_from_credential(
    session: AsyncSession, *, public_token: str, presented_secret: str, kind: str
) -> Organization | None:
    """The organization this credential belongs to, or None.

    The ORDER is the fix. Token identifies the org; the secret then
    authenticates against THAT org's row. Nothing in the request body
    participates in choosing a tenant.

    Comparison is constant-time, and a wrong token and a wrong secret are
    indistinguishable to the caller — otherwise a prober could enumerate valid
    endpoint tokens by timing or by response.
    """
    if not public_token or not presented_secret:
        return None

    row = (
        await session.execute(
            select(OrgWebhookEndpoint)
            .where(OrgWebhookEndpoint.public_token == public_token)
            .where(OrgWebhookEndpoint.kind == kind)
            .where(OrgWebhookEndpoint.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if row is None:
        return None

    current = decrypt_for_org(str(row.org_id), row.secret_encrypted)
    ok = bool(current) and hmac.compare_digest(current, presented_secret)

    if not ok and row.prev_secret_encrypted and row.prev_secret_expires_at:
        if row.prev_secret_expires_at > datetime.now(UTC):
            previous = decrypt_for_org(str(row.org_id), row.prev_secret_encrypted)
            ok = bool(previous) and hmac.compare_digest(previous, presented_secret)
            if ok:
                log.info(
                    "webhook.previous_secret_accepted",
                    org_id=str(row.org_id), kind=kind,
                    expires_at=row.prev_secret_expires_at.isoformat(),
                )
    if not ok:
        log.warning("webhook.secret_mismatch", kind=kind)
        return None

    org = (
        await session.execute(
            select(Organization).where(Organization.id == row.org_id)
        )
    ).scalar_one_or_none()
    if org is None or org.status not in ORG_STATUSES_ADMITTING_USERS:
        # A suspended tenant does not accept inbound writes either (LIF-05).
        # This is the widest door in the product: unauthenticated routes that
        # create leads and record revenue under a leadership-scoped actor.
        log.info(
            "webhook.refused_org_status",
            org_id=str(row.org_id), status=getattr(org, "status", "missing"),
        )
        return None

    row.last_called_at = datetime.now(UTC)
    row.call_count = (row.call_count or 0) + 1
    row.last_status = "accepted"
    return org
