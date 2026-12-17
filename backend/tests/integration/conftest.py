
from __future__ import annotations

import os
import uuid
from typing import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

INTEGRATION_DB_URL = os.environ.get("INTEGRATION_DB_URL", "")


def pytest_collection_modifyitems(config, items):
    if INTEGRATION_DB_URL:
        return
    skip = pytest.mark.skip(reason="INTEGRATION_DB_URL not set; integration tests skipped.")
    for item in items:
        if "tests/integration/" in str(item.fspath).replace("\\", "/"):
            item.add_marker(skip)


@pytest_asyncio.fixture
async def engine():
    from sqlalchemy.pool import NullPool

    eng = create_async_engine(INTEGRATION_DB_URL, poolclass=NullPool, echo=False)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        trans = await conn.begin()
        factory = async_sessionmaker(
            bind=conn, expire_on_commit=False, autoflush=False
        )
        async with factory() as s:
            yield s
        await trans.rollback()


@pytest_asyncio.fixture
async def seeded_world(session):
    from src.models.organization import Organization
    from src.models.region import Region
    from src.models.user import User, UserRole
    from src.models.account import Account
    from src.models.sister_partner import RestrictedPartner

    class W:
        pass

    w = W()
    w.org_a = Organization(name="Org A", slug=f"org-a-{uuid.uuid4().hex[:6]}")
    w.org_b = Organization(name="Org B", slug=f"org-b-{uuid.uuid4().hex[:6]}")
    session.add_all([w.org_a, w.org_b])
    await session.flush()

    sfx = uuid.uuid4().hex[:4].upper()
    w.region_a1 = Region(org_id=w.org_a.id, name="A-Region-1",
                         code=f"A1{sfx}", default_currency="USD")
    w.region_a2 = Region(org_id=w.org_a.id, name="A-Region-2",
                         code=f"A2{sfx}", default_currency="USD")
    w.region_b1 = Region(org_id=w.org_b.id, name="B-Region-1",
                         code=f"B1{sfx}", default_currency="USD")
    session.add_all([w.region_a1, w.region_a2, w.region_b1])
    await session.flush()

    w.user_rep_a1 = User(
        org_id=w.org_a.id, email=f"rep-a1-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Rep", last_name="A1", role=UserRole.SALES_REP,
        region_id=w.region_a1.id,
    )
    w.user_rep_a2 = User(
        org_id=w.org_a.id, email=f"rep-a2-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Rep", last_name="A2", role=UserRole.SALES_REP,
        region_id=w.region_a2.id,
    )
    w.user_exec_a = User(
        org_id=w.org_a.id, email=f"exec-a-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Exec", last_name="A", role=UserRole.EXEC,
        region_id=w.region_a1.id,
    )
    w.user_rp = User(
        org_id=w.org_a.id, email=f"rp-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Restricted", last_name="Partner",
        role=UserRole.RESTRICTED_PARTNER,
        region_id=w.region_a1.id, is_restricted_partner=True,
    )
    w.user_pre_sales_a1 = User(
        org_id=w.org_a.id, email=f"pre-a1-{uuid.uuid4().hex[:6]}@example.com",
        first_name="PreSales", last_name="A1", role=UserRole.PRE_SALES,
        region_id=w.region_a1.id,
    )
    w.user_pre_sales_a2 = User(
        org_id=w.org_a.id, email=f"pre-a2-{uuid.uuid4().hex[:6]}@example.com",
        first_name="PreSales", last_name="A2", role=UserRole.PRE_SALES,
        region_id=w.region_a2.id,
    )
    session.add_all(
        [w.user_rep_a1, w.user_rep_a2, w.user_exec_a, w.user_rp,
         w.user_pre_sales_a1, w.user_pre_sales_a2]
    )
    await session.flush()

    w.account_a1 = Account(
        org_id=w.org_a.id, name="A1 Inc",
        normalized_name="a1", region_id=w.region_a1.id,
        owner_user_id=w.user_rep_a1.id,
    )
    w.account_a2 = Account(
        org_id=w.org_a.id, name="A2 Inc",
        normalized_name="a2", region_id=w.region_a2.id,
        owner_user_id=w.user_rep_a2.id,
    )
    w.account_b1 = Account(
        org_id=w.org_b.id, name="B1 Inc",
        normalized_name="b1", region_id=w.region_b1.id,
    )
    session.add_all([w.account_a1, w.account_a2, w.account_b1])
    await session.flush()

    w.rp = RestrictedPartner(
        org_id=w.org_a.id, name="App-Stack",
        allowed_account_ids=[w.account_a1.id],
        allowed_user_ids=[w.user_rp.id],
    )
    session.add(w.rp)
    await session.flush()
    return w


async def ensure_region(session, org_id, *, code="US", name="United States",
                        currency="USD"):
    from sqlalchemy import func, select

    from src.models.region import Region

    rid = (
        await session.execute(
            select(Region.id)
            .where(Region.org_id == org_id)
            .where(func.lower(Region.code) == code.lower())
        )
    ).scalar_one_or_none()
    if rid:
        return rid
    r = Region(org_id=org_id, code=code, name=name, default_currency=currency)
    session.add(r)
    await session.flush()
    return r.id

@pytest.fixture
def actor_for():
    from src.services.base import ActorContext

    def _make(user):
        return ActorContext(
            org_id=user.org_id,
            user_id=user.id,
            role=user.role.value,
            region_id=user.region_id,
            is_restricted_partner=user.is_restricted_partner,
        )

    return _make


@pytest.fixture
def research_open_to_services(monkeypatch):
    from src.core import division

    monkeypatch.setattr(
        division, "RESEARCH_DIVISIONS", frozenset({division.SERVICES, division.STAFFING})
    )


@pytest.fixture
def captured_emails(monkeypatch):
    sent: list[dict] = []

    async def _fake_send(params, *, provider_name=None, provider=None):  # noqa: ANN001
        sent.append({
            "to": ", ".join(params.to),
            "subject": params.subject,
            "from": params.from_address,
            "reply_to": params.reply_to,
            "provider": provider_name,
            "html": params.html or "",
            "text": params.text or "",
            "attachments": [a.filename for a in params.attachments],
            "content_types": (
                ["text/plain"] + (["text/html"] if params.html else [])
                + [a.content_type for a in params.attachments]
            ),
        })
        from src.notifications.email import SendResult

        return SendResult(id="test-message-id", provider=provider_name or "test")

    monkeypatch.setattr("src.services.email_service.port_send", _fake_send)
    return sent


@pytest.fixture(autouse=True)
def _no_email_redirect(monkeypatch):
    from src.core.config import get_settings as _real

    real = _real()

    class _NoRedirect:
        EMAIL_TEST_MODE = False
        EMAIL_TEST_RECIPIENTS = ""
        EMAIL_TEST_REDIRECT_TO = ""

        @property
        def email_test_recipients_list(self):
            return []

        def __getattr__(self, name):
            return getattr(real, name)

    cfg = _NoRedirect()
    monkeypatch.setattr("src.services.email_service.get_settings", lambda: cfg)

@pytest.fixture(autouse=True)
def _no_live_model_calls(monkeypatch):
    from src.core.config import get_settings

    monkeypatch.setattr(get_settings(), "LLM_PROVIDER", "mock", raising=False)
    try:
        from src.integrations.llm.factory import get_llm_client
        get_llm_client.cache_clear()
    except AttributeError:
        pass
    yield
    try:
        from src.integrations.llm.factory import get_llm_client
        get_llm_client.cache_clear()
    except AttributeError:
        pass
