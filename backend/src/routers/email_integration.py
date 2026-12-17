
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.models.organization import Organization
from src.notifications.templates import BRAND_NAME
from src.services.base import humanize_role

router = APIRouter(prefix="/api/v1/org/email-integration", tags=["org-email-integration"])

_KEY = "email_integration"
_WRITE_ROLES = frozenset({"org_admin", "super_admin"})


class EmailIntegrationConfig(BaseModel):
    provider: str = Field(..., min_length=1, max_length=40)
    from_address: EmailStr
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None, max_length=500)
    smtp_use_starttls: bool = Field(default=True)
    notes: str | None = Field(default=None, max_length=500)


class EmailIntegrationState(BaseModel):
    is_connected: bool
    provider: str | None = None
    from_address: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_username: str | None = None
    smtp_use_starttls: bool = True
    smtp_auth_configured: bool = False
    notes: str | None = None
    connected_at: datetime | None = None
    connected_by_user_id: str | None = None


async def _load_org(session, org_id) -> Organization:
    org = (await session.execute(
        select(Organization).where(Organization.id == org_id)
    )).scalar_one_or_none()
    if org is None:
        raise RuntimeError(f"Organization {org_id} not found.")
    return org


def _to_state(raw: dict | None) -> EmailIntegrationState:
    if not raw:
        return EmailIntegrationState(is_connected=False)
    return EmailIntegrationState(
        is_connected=True,
        provider=raw.get("provider"),
        from_address=raw.get("from_address"),
        smtp_host=raw.get("smtp_host"),
        smtp_port=raw.get("smtp_port"),
        smtp_username=raw.get("smtp_username"),
        smtp_use_starttls=bool(raw.get("smtp_use_starttls", True)),
        smtp_auth_configured=bool(raw.get("smtp_password_encrypted")),
        notes=raw.get("notes"),
        connected_at=raw.get("connected_at"),
        connected_by_user_id=raw.get("connected_by_user_id"),
    )


@router.get("", response_model=EmailIntegrationState)
async def get_integration(
    actor: CurrentActor, session: DbSession
) -> EmailIntegrationState:
    org = await _load_org(session, actor.org_id)
    settings = org.settings or {}
    return _to_state(settings.get(_KEY))


@router.post("", response_model=EmailIntegrationState)
async def save_integration(
    actor: CurrentActor, session: DbSession, payload: EmailIntegrationConfig
) -> EmailIntegrationState:
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to configure email integration.",
            details={"required": sorted(_WRITE_ROLES)},
        )
    org = await _load_org(session, actor.org_id)
    settings = dict(org.settings or {})
    prior = settings.get(_KEY) or {}

    from src.core.secret_box import encrypt_str
    if payload.smtp_password is None:
        smtp_password_encrypted = prior.get("smtp_password_encrypted", "")
    elif payload.smtp_password == "":
        smtp_password_encrypted = ""
    else:
        smtp_password_encrypted = encrypt_str(payload.smtp_password)

    settings[_KEY] = {
        "provider":               payload.provider,
        "from_address":           str(payload.from_address),
        "smtp_host":              payload.smtp_host,
        "smtp_port":              payload.smtp_port,
        "smtp_username":          payload.smtp_username,
        "smtp_password_encrypted": smtp_password_encrypted,
        "smtp_use_starttls":      payload.smtp_use_starttls,
        "notes":                  payload.notes,
        "connected_at":           datetime.now(UTC).isoformat(),
        "connected_by_user_id":   str(actor.user_id),
    }
    org.settings = settings
    flag_modified(org, "settings")
    await session.flush()
    return _to_state(settings[_KEY])


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def clear_integration(
    actor: CurrentActor, session: DbSession
) -> None:
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to clear email integration.",
            details={"required": sorted(_WRITE_ROLES)},
        )
    org = await _load_org(session, actor.org_id)
    if not org.settings or _KEY not in org.settings:
        return
    settings = dict(org.settings)
    settings.pop(_KEY, None)
    org.settings = settings
    flag_modified(org, "settings")
    await session.flush()


class TestSendResult(BaseModel):
    delivered: bool
    to_address: str
    channel: str
    message_id: str
    note: str = ""


def _test_bodies() -> tuple[str, str]:
    from src.notifications.templates import message

    return message(
        title="Email configuration test",
        heading="Your CRM email is working",
        paragraphs=[
            "This is a test message from your CRM.",
            "If you are reading it, outbound email works: proposals, "
            "follow-ups and notifications will reach their recipients "
            "through this same channel.",
        ],
    )


@router.post("/test", response_model=TestSendResult)
async def send_test_email(
    actor: CurrentActor, session: DbSession
) -> TestSendResult:
    from src.models.user import User
    from src.services.email_service import EmailService

    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied("Only an org admin can send a test email.")
    me = (await session.execute(
        select(User).where(User.id == actor.user_id)
    )).scalar_one_or_none()
    if me is None or not me.email:
        raise PermissionDenied("Your account has no email address to test with.")

    outcome = await EmailService(session, actor).send(
        to_address=me.email,
        subject=f"{BRAND_NAME} — email configuration test",
        text_body=_test_bodies()[1],
        html_body=_test_bodies()[0],
        purpose="configuration_test",
        entity_type="organizations",
        entity_id=actor.org_id,
    )
    return TestSendResult(
        delivered=outcome.delivered,
        to_address=outcome.to_address,
        channel=outcome.channel_source,
        message_id=outcome.message_id,
        note=outcome.note,
    )
