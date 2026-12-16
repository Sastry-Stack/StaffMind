"""Email integration setup — captures the org's email-provider config so
the Contacts page "Connect your email" banner can read/dismiss org-wide.

This endpoint does NOT yet perform a Microsoft 365 / Gmail OAuth handshake
or wire up actual SMTP sending — that's a separate engineering project.
What it does:
  - Persist the org's chosen provider + from-address + a free-form notes
    field so the UI knows the integration is "configured"
  - Record who configured it and when (audit-logged)
  - Let an admin clear the config (DELETE) to re-show the banner

Storage: piggy-backs on `organizations.settings` JSONB under the
`email_integration` key, so no new migration is required.

Spec: this thread — Contacts redesign Step 1, Connect-email banner.
"""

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
    """Per-org email integration config. `provider` is free-text but the
    UI offers a fixed picker (outlook_365 / gmail / smtp / other).

    SMTP credentials are accepted on POST and encrypted at rest. Writes
    that omit `smtp_password` leave the existing stored password
    untouched (so admins can update host/port/username without re-typing
    the password every time). Pass an empty string to explicitly clear.
    """
    provider: str = Field(..., min_length=1, max_length=40)
    from_address: EmailStr
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None, max_length=500)
    smtp_use_starttls: bool = Field(default=True)
    notes: str | None = Field(default=None, max_length=500)


class EmailIntegrationState(BaseModel):
    """Read shape — adds the audit metadata captured server-side.

    NEVER returns the encrypted password. `smtp_auth_configured` is a
    boolean that tells the UI whether to render the password field as
    populated (without ever sending the actual bytes back).
    """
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
        # This is impossible for an authenticated actor (they wouldn't have
        # an actor context without an org). 500 if it ever happens.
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
        # Don't return the actual ciphertext — just a flag the UI uses to
        # show "password set" without ever sending the bytes back.
        smtp_auth_configured=bool(raw.get("smtp_password_encrypted")),
        notes=raw.get("notes"),
        connected_at=raw.get("connected_at"),
        connected_by_user_id=raw.get("connected_by_user_id"),
    )


@router.get("", response_model=EmailIntegrationState)
async def get_integration(
    actor: CurrentActor, session: DbSession
) -> EmailIntegrationState:
    """Return the current email integration state. Any authenticated actor
    can read it (the banner needs it on every page load)."""
    org = await _load_org(session, actor.org_id)
    settings = org.settings or {}
    return _to_state(settings.get(_KEY))


@router.post("", response_model=EmailIntegrationState)
async def save_integration(
    actor: CurrentActor, session: DbSession, payload: EmailIntegrationConfig
) -> EmailIntegrationState:
    """Save the org's email integration config. Admin-only."""
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to configure email integration.",
            details={"required": sorted(_WRITE_ROLES)},
        )
    org = await _load_org(session, actor.org_id)
    settings = dict(org.settings or {})
    prior = settings.get(_KEY) or {}

    # Password handling — three cases:
    #   1. payload.smtp_password is None  → caller is updating other fields
    #      without re-typing the password. Preserve the existing ciphertext.
    #   2. payload.smtp_password == ''    → caller is EXPLICITLY clearing.
    #   3. payload.smtp_password != ''    → caller supplied a new password.
    #      Encrypt + store; never log the plaintext.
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
    """Clear the email integration config — banner reappears for everyone
    in the org. Admin-only."""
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
    """What actually happened, in the words the UI shows."""
    delivered: bool
    to_address: str
    channel: str
    message_id: str
    note: str = ""


def _test_bodies() -> tuple[str, str]:
    """(html, text) for the admin test send — the same shell as real mail, so
    a successful test proves what a customer would actually receive."""
    from src.notifications.templates import message

    return message(
        title="Email configuration test",
        heading="Your StaffMind email is working",
        paragraphs=[
            "This is a test message from your StaffMind.",
            "If you are reading it, outbound email works: proposals, "
            "follow-ups and notifications will reach their recipients "
            "through this same channel.",
        ],
    )


@router.post("/test", response_model=TestSendResult)
async def send_test_email(
    actor: CurrentActor, session: DbSession
) -> TestSendResult:
    """Send a test email to the ACTING ADMIN, through the real send path.

    Why this exists: until now the only way to find out whether a provider
    worked was to send a customer a proposal. That is a terrible test
    instrument — it puts a real relationship behind a configuration guess.
    This uses the same EmailService, channel resolution, audit row and
    live-data redirect as a proposal, so a green result here means a proposal
    will work.

    Deliberately hard-wired to the caller's own mailbox: a "send test to
    <anyone>" field would be a spam gadget with an authenticated endpoint in
    front of it.
    """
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
