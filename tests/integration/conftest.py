"""Integration-test fixtures — boots a real Postgres engine when
INTEGRATION_DB_URL is set; otherwise marks all tests in this dir SKIP.

The fixture creates an isolated SAVEPOINT per test so the DB stays
clean between cases. Migrations are assumed already applied (CI runs
`alembic upgrade head` before the integration phase; locally use
`make migrate` against the test DB)."""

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
    """Auto-skip every test in tests/integration/ when INTEGRATION_DB_URL is
    unset. Avoids needing the `pytestmark = pytest.mark.skipif(...)`
    pattern in each test file (which collects errors at import time when
    fixtures are missing)."""
    if INTEGRATION_DB_URL:
        return
    skip = pytest.mark.skip(reason="INTEGRATION_DB_URL not set; integration tests skipped.")
    for item in items:
        if "tests/integration/" in str(item.fspath).replace("\\", "/"):
            item.add_marker(skip)


@pytest_asyncio.fixture
async def engine():
    # Function-scoped with NullPool: asyncpg connections bind to the event
    # loop they were created on, and pytest-asyncio gives each test its own
    # loop — a session-scoped pooled engine deadlocks every test after the
    # first ("attached to a different loop").
    from sqlalchemy.pool import NullPool

    eng = create_async_engine(INTEGRATION_DB_URL, poolclass=NullPool, echo=False)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine) -> AsyncIterator[AsyncSession]:
    """Per-test session wrapped in a SAVEPOINT for isolation."""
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
    """Build a tiny two-org, two-region world to exercise scope helpers.

    Returns a namespace with:
      org_a / org_b
      region_a1 / region_a2 / region_b1
      user_rep_a1 (sales_rep in org_a / region_a1)
      user_rep_a2 (sales_rep in org_a / region_a2)
      user_exec_a (exec in org_a — sees all regions)
      user_rp     (restricted_partner with allow_list of [account_in_a1])
      user_pre_sales_a1 / user_pre_sales_a2 (pre_sales in region_a1 / region_a2 —
                  the actors that are STILL region-scoped after the
                  2026-08-12 amendment; pick the one OUTSIDE the region
                  your test is probing)
      account_a1 / account_a2 / account_b1
    """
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

    # Regions are ORG-SCOPED (Phase 11). Until then this fixture built three
    # regions with no org_id at all, and the org<->region association existed
    # only in these variable NAMES — `region_b1` was "org B's" purely by
    # convention. It is now a fact in the row, which is what lets a test prove
    # cross-tenant region isolation rather than assume it.
    #
    # Codes stay suffixed: they are unique per org now, not globally, but these
    # rows share a database with whatever the local dev org already has, and a
    # collision there is a test that fails for an unrelated reason.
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
    # A still-REGION-SCOPED reader, added 2026-08-12. Until then every
    # cross-region isolation test used `user_rep_a1` as the outsider, but the org
    # removed sales_rep + sales_manager from REGION_SCOPED_ROLES, so a rep can no
    # longer demonstrate the region layer at all. `pre_sales` still can, and is a
    # READ-shaped role, which is what those tests actually exercise.
    w.user_pre_sales_a1 = User(
        org_id=w.org_a.id, email=f"pre-a1-{uuid.uuid4().hex[:6]}@example.com",
        first_name="PreSales", last_name="A1", role=UserRole.PRE_SALES,
        region_id=w.region_a1.id,
    )
    # ...and its counterpart in the OTHER region. Both exist because a scope test
    # needs the scoped actor to sit OUTSIDE the region under test, and different
    # tests seed their fixture data in different regions.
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

    # Restricted partner is allowed to see only account_a1.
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
    """Find-or-create ONE org's region by code. Shared by the import suites.

    Three test modules each carried a private `_us_region(session)` that looked
    the region up by code with NO org predicate — the same defect Phase 11a
    removed from production code. It worked only while regions were global; the
    moment a second org owned a "US", `scalar_one_or_none()` raised
    MultipleResultsFound and took 42 tests down with it.

    One copy, org-scoped, so the next org added to the fixture world cannot
    break it again.
    """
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

# Re-export ActorContext factory for tests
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
    """Open company research to BOTH divisions for one test.

    Research is open to Staffing only (`core/division.RESEARCH_DIVISIONS`,
    2026-12-02). The research engine suites came from `Next_Version` and drive
    it with Services actors — they test the ENGINE (runs, facts, merging, the
    ledger, Following), which is the same code Services will use the day it
    joins. Opening both divisions here keeps that coverage honest rather than
    rewriting 13 files' actors; what Staffing-only MEANS is pinned separately
    in `test_research_staffing_only_live.py`, which never uses this fixture.
    """
    from src.core import division

    monkeypatch.setattr(
        division, "RESEARCH_DIVISIONS", frozenset({division.SERVICES, division.STAFFING})
    )


@pytest.fixture
def captured_emails(monkeypatch):
    """Intercept outbound email at the PORT — the one place every message
    passes through on its way to a provider.

    History: this patched `integrations.smtp_email.send_email`, then
    `EmailService._deliver` (the raw socket), and now the port. Each move
    followed the exit itself; the assertions are unchanged because the port
    receives the same facts the socket did — recipients, subject, Reply-To,
    attachments — without being tied to SMTP's MIME shape.
    """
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
            # Kept for assertions written against the MIME era.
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
    """Neutralise EMAIL_TEST_MODE for the suite.

    That flag is a deployment safety net (this dev database holds real migrated
    customer contacts, so every send is delivered only to approved test
    mailboxes). Left active during tests it would rewrite recipients and
    subjects, making assertions depend on whoever's .env is loaded. Tests that
    exercise test mode switch it on explicitly instead.
    """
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
    """Integration tests never call a real model.

    Same class of bug as the Dynamics one: the provider came from ambient
    config, which is `mock` on a clean checkout — so the suite passed quietly.
    The moment a developer put real credentials in `.env` (LLM_PROVIDER=claude),
    the Deal Coach and Ask StaffMind tests started making live API calls and failing
    with TimeoutError after ~40s each. A test result must not depend on someone's
    local file, and CI must not bill an API key.

    A test that genuinely wants a live model overrides this fixture explicitly.
    """
    from src.core.config import get_settings

    monkeypatch.setattr(get_settings(), "LLM_PROVIDER", "mock", raising=False)
    # The factory memoises its client, so a cached live adapter from an earlier
    # import would survive the config change.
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
