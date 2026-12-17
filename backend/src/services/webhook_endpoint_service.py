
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

ROTATION_OVERLAP = timedelta(days=14)


def new_public_token() -> str:
    return secrets.token_urlsafe(32)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


async def ensure_endpoint(
    session: AsyncSession, *, org_id: uuid.UUID, kind: str, secret: str | None = None
) -> tuple[OrgWebhookEndpoint, str | None]:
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
        log.info(
            "webhook.refused_org_status",
            org_id=str(row.org_id), status=getattr(org, "status", "missing"),
        )
        return None

    row.last_called_at = datetime.now(UTC)
    row.call_count = (row.call_count or 0) + 1
    row.last_status = "accepted"
    return org
