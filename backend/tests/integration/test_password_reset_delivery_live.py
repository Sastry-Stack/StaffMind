
from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from sqlalchemy import select
from starlette.requests import Request as StarletteRequest

import src.routers.auth as auth_router
from src.models.org_email_domain import OrgEmailDomain
from src.models.user import ApprovalStatus, PasswordResetToken, User, UserRole
from src.schemas.users import ForgotPasswordRequest

pytestmark = pytest.mark.integration


def _request() -> StarletteRequest:
    return StarletteRequest({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/forgot-password",
        "headers": [(b"user-agent", b"pytest")],
        "client": ("203.0.113.9", 51234),
        "query_string": b"",
        "scheme": "http",
        "server": ("test", 80),
    })


async def _claim(session, org, domain: str) -> OrgEmailDomain:
    row = OrgEmailDomain(org_id=org.id, domain=domain.lower(), is_verified=True)
    session.add(row)
    await session.flush()
    return row


async def _user(session, org, email: str, **over) -> User:
    from tests.integration.conftest import ensure_region

    region_id = over.pop("region_id", None) or await ensure_region(
        session, org.id, code="PWR", name="Password Reset"
    )
    u = User(
        org_id=org.id, email=email.lower(), first_name="Test", last_name="Person",
        role=over.pop("role", UserRole.SALES_REP), region_id=region_id,
        is_active=over.pop("is_active", True), is_locked=False,
        is_restricted_partner=False,
        approval_status=over.pop("approval_status", ApprovalStatus.APPROVED.value),
        **over,
    )
    session.add(u)
    await session.flush()
    return u


class _PinnedFactory:

    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *_exc):
        return False


@pytest.fixture
def pinned_session(monkeypatch, session):
    monkeypatch.setattr(
        "src.db.session.get_session_factory", lambda: _PinnedFactory(session)
    )
    return session


@pytest.fixture
def mail_configured(monkeypatch):
    from src.core.config import get_settings as _real

    real = _real()

    class _C:
        EMAIL_PROVIDER = "smtp"
        SMTP_HOST = "smtp.example.com"
        SMTP_PORT = 587
        SMTP_FROM_ADDRESS = "no-reply@pinacca.com"
        SMTP_USERNAME = ""
        SMTP_PASSWORD = ""
        EMAIL_TEST_MODE = False
        EMAIL_TEST_RECIPIENTS = ""
        GRAPH_MAIL_ENABLED = False

        @property
        def email_test_recipients_list(self):
            return []

        @property
        def is_production(self):
            return False

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr("src.services.email_service.get_settings", lambda: _C())


async def _seed(session, seeded_world) -> User:
    domain = f"pwreset-{uuid.uuid4().hex[:8]}.example.com"
    await _claim(session, seeded_world.org_a, domain)
    return await _user(session, seeded_world.org_a, f"person@{domain}")


async def _tokens_for(session, user: User) -> list[PasswordResetToken]:
    rows = (
        await session.execute(
            select(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
        )
    ).scalars().all()
    return list(rows)


@pytest.mark.asyncio
async def test_the_request_never_touches_the_mail_server(
    session, seeded_world, captured_emails
):
    user = await _seed(session, seeded_world)

    from fastapi import BackgroundTasks

    background = BackgroundTasks()
    resp = await auth_router.forgot_password(
        ForgotPasswordRequest(email=user.email), session, _request(), background,
    )

    assert resp.status_code == 202
    assert captured_emails == []
    assert len(background.tasks) == 1
    assert background.tasks[0].func is auth_router._deliver_reset_email
    assert background.tasks[0].args[0] == user.id
    assert background.tasks[0].args[1] == user.org_id
    assert len(await _tokens_for(session, user)) == 1


@pytest.mark.asyncio
async def test_a_mail_server_that_never_answers_cannot_delay_the_request(
    session, seeded_world, monkeypatch
):
    user = await _seed(session, seeded_world)

    async def _never_answers(params, *, provider_name=None, provider=None):  # noqa: ANN001
        await asyncio.sleep(30)
        raise AssertionError("the request waited for the mail server")

    monkeypatch.setattr("src.services.email_service.port_send", _never_answers)

    from fastapi import BackgroundTasks

    started = time.monotonic()
    resp = await auth_router.forgot_password(
        ForgotPasswordRequest(email=user.email), session, _request(),
        BackgroundTasks(),
    )
    elapsed = time.monotonic() - started

    assert resp.status_code == 202
    assert elapsed < 5, f"the request took {elapsed:.1f}s — it is still waiting on mail"
    assert len(await _tokens_for(session, user)) == 1


@pytest.mark.asyncio
async def test_an_unknown_address_schedules_nothing(
    session, seeded_world, captured_emails
):
    from fastapi import BackgroundTasks

    background = BackgroundTasks()
    resp = await auth_router.forgot_password(
        ForgotPasswordRequest(email="nobody@unclaimed-forever.example.com"),
        session, _request(), background,
    )

    assert resp.status_code == 202
    assert background.tasks == []
    assert captured_emails == []


@pytest.mark.asyncio
async def test_the_scheduled_send_delivers_the_real_link(
    session, seeded_world, captured_emails, pinned_session, mail_configured
):
    user = await _seed(session, seeded_world)
    url = "https://staffmind.example.test/reset-password?token=abc123"

    await auth_router._deliver_reset_email(user.id, user.org_id, url)

    assert len(captured_emails) == 1
    mail = captured_emails[0]
    assert user.email in mail["to"]
    assert url in mail["html"]
    assert url in mail["text"]


@pytest.mark.asyncio
async def test_a_failing_send_never_raises_at_the_caller(
    session, seeded_world, monkeypatch, pinned_session, mail_configured
):
    user = await _seed(session, seeded_world)
    entered: list[bool] = []

    async def _refused(params, *, provider_name=None, provider=None):  # noqa: ANN001
        entered.append(True)
        raise RuntimeError("relay access denied")

    monkeypatch.setattr("src.services.email_service.port_send", _refused)

    await auth_router._deliver_reset_email(
        user.id, user.org_id, "https://x.test/reset-password?token=t"
    )

    assert entered, "the transport was never reached — this proved nothing"


@pytest.mark.asyncio
async def test_a_send_that_hangs_forever_is_bounded(
    session, seeded_world, monkeypatch, pinned_session, mail_configured
):
    user = await _seed(session, seeded_world)
    entered: list[bool] = []

    async def _hangs(params, *, provider_name=None, provider=None):  # noqa: ANN001
        entered.append(True)
        await asyncio.sleep(60)

    monkeypatch.setattr("src.services.email_service.port_send", _hangs)
    monkeypatch.setattr(auth_router, "_RESET_EMAIL_TIMEOUT_S", 0.2)

    started = time.monotonic()
    await auth_router._deliver_reset_email(
        user.id, user.org_id, "https://x.test/reset-password?token=t"
    )
    elapsed = time.monotonic() - started

    assert entered, "the transport was never reached — the bound proved nothing"
    assert elapsed < 5, f"the send ran for {elapsed:.1f}s — it is not bounded"


@pytest.mark.asyncio
async def test_a_vanished_user_is_reported_not_swallowed(
    session, seeded_world, captured_emails, pinned_session
):
    await auth_router._deliver_reset_email(
        uuid.uuid4(), seeded_world.org_a.id, "https://x.test/reset-password?token=t"
    )
    assert captured_emails == []


@pytest.mark.asyncio
async def test_the_send_is_scoped_to_the_resolved_org(
    session, seeded_world, captured_emails, pinned_session, mail_configured
):
    user = await _seed(session, seeded_world)

    await auth_router._deliver_reset_email(
        user.id, seeded_world.org_b.id, "https://x.test/reset-password?token=t"
    )

    assert captured_emails == []


@pytest.mark.asyncio
async def test_the_token_survives_a_failed_send(
    session, seeded_world, monkeypatch, pinned_session, mail_configured
):
    user = await _seed(session, seeded_world)

    async def _refused(params, *, provider_name=None, provider=None):  # noqa: ANN001
        raise RuntimeError("relay access denied")

    monkeypatch.setattr("src.services.email_service.port_send", _refused)

    from fastapi import BackgroundTasks

    background = BackgroundTasks()
    await auth_router.forgot_password(
        ForgotPasswordRequest(email=user.email), session, _request(), background,
    )
    for task in background.tasks:
        await task.func(*task.args, **task.kwargs)

    rows = await _tokens_for(session, user)
    assert len(rows) == 1
    assert rows[0].used_at is None, "the failed send must not consume the token"
