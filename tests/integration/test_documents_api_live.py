"""Document capability — HTTP API CONTRACT tests (real app, real Postgres).

Scope note: the full document LIFECYCLE (initiate→complete→list→download→
rename→archive→restore→delete, idempotency, size-mismatch, cross-org/region,
manager-only delete) is proven against real Postgres in
`test_documents_live.py` at the service layer — the router is a thin 1:1
passthrough over DocumentService. Committed HTTP lifecycle tests are NOT
attempted here because any audited write makes its org permanently
un-teardownable (`audit_logs` is append-only with an ON DELETE RESTRICT FK to
organizations — the same reason the repo's integration tests use
savepoint-rollback at the service layer, never the HTTP layer).

What THIS file verifies over the real ASGI stack (routing + middleware + JWT
auth + pydantic + the exception→status contract), using only no-write requests
so no teardown is required:
  * unauthenticated → 401
  * malformed / unknown entity_type / non-positive size → 422 (pre-DB)
  * a foreign/mismatched parent record → 404 (authorization via scoped .get())
  * no browser-uploadable storage configured → 503 naming the setting, BEFORE
    a pending row exists (so this one also writes nothing)
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import src.routers.documents as documents_router
from src.core.config import get_settings
from src.core.security import encode_access_token
from src.main import create_app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def _loop_local_engine():
    """Bind the app's cached engine to THIS test's event loop with a NullPool
    (asyncpg connections bind to their creating loop; pytest-asyncio gives each
    test its own). Mirrors the NullPool choice in the repo's integration
    conftest."""
    import src.db.session as dbs

    await dbs.close_engine()
    eng = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool,
                              echo=False)
    dbs._engine = eng
    dbs._session_factory = async_sessionmaker(
        bind=eng, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    yield
    await eng.dispose()
    dbs._engine = None
    dbs._session_factory = None


class _Capable:
    """Stand-in for real object storage: a browser can PUT to its grant URL."""
    supports_browser_upload = True


class _NotCapable:
    """Stand-in for the in-memory double, whose grant URL resolves nowhere."""
    supports_browser_upload = False


@pytest.fixture
def storage_configured(monkeypatch):
    """Pin the storage precondition for tests that must REACH the service.

    Without this they read it from ambient env — azurite in the dev container,
    nothing in CI — so the same request returned 404 in one place and 503 in
    the other. A routing/authorization test should not depend on how the
    machine it runs on happens to be configured.
    """
    monkeypatch.setattr(documents_router, "get_storage_provider", lambda: _Capable())


@pytest.fixture
def storage_unconfigured(monkeypatch):
    """The dev/UAT reality: DOCUMENT_STORAGE_PROVIDER left at its `memory`
    default, so nothing exists that a browser can upload to."""
    monkeypatch.setattr(documents_router, "get_storage_provider", lambda: _NotCapable())


@pytest_asyncio.fixture
async def http_raw():
    """The real auth path, unpinned.

    For the two tests that assert an anonymous caller gets 401 — pinning the
    actor would hand them one and they would assert nothing.
    """
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def http():
    app = create_app()
    _pin_actor(app, org_id=_ORG, user_id=_USER, region_id=_REGION)
    async with AsyncClient(transport=ASGITransport(app=app),
                           base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


#: Stable ids for the pinned actor. Fixed rather than per-test so a failure
#: message names the same org every time.
_ORG = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
_USER = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
_REGION = uuid.UUID("00000000-0000-0000-0000-0000000000c1")

def _pin_actor(app, *, org_id, user_id, region_id, role="sales_rep"):
    """Pin the actor so these tests exercise the HANDLER, not authentication.

    They assert validation shapes — 422 before lookup, 404 for a foreign
    parent, the storage refusal — and used a token built from `uuid4()` to get
    past the door. That worked only because `org_denied_reason` read a cache
    MISS as "no denial on file" and let an organization that does not exist
    through.

    Phase 14 closed that (a signed token is not a true one), so the synthetic
    token now correctly 401s and these tests could no longer reach the code
    they are about. Overriding the dependency says what they always meant:
    assume an authenticated caller, then test what the route does. The auth
    path itself is covered in tests/integration/test_isolation_matrix_live.py,
    which is where it belongs.
    """
    from src.core.deps import get_current_actor
    from src.services.base import ActorContext

    actor = ActorContext(
        org_id=org_id, user_id=user_id, role=role,
        region_id=region_id, is_restricted_partner=False,
    )
    app.dependency_overrides[get_current_actor] = lambda: actor
    return actor



def _token() -> dict[str, str]:
    """A well-formed header. The actor is pinned by the fixture, so this only
    has to satisfy the "is there a bearer token" check."""
    tok, _ = encode_access_token(
        user_id=_USER, org_id=_ORG, role="sales_rep",
        region_id=_REGION, is_restricted_partner=False,
    )
    return {"Authorization": f"Bearer {tok}"}


async def test_api_requires_auth(http_raw):
    r = await http_raw.get("/api/v1/documents",
                           params={"entity_type": "account", "entity_id": str(uuid.uuid4())})
    assert r.status_code == 401


async def test_api_unknown_entity_type_422(http):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "widget", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 10,
    })
    assert r.status_code == 422


async def test_api_nonpositive_size_422(http):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 0,
    })
    assert r.status_code == 422


async def test_api_missing_query_params_422(http):
    # list requires entity_type + entity_id query params
    r = await http.get("/api/v1/documents", headers=_token())
    assert r.status_code == 422


async def test_api_initiate_accepts_labels(http, storage_configured):
    """A well-formed initiate with category+tags reaches the service (foreign
    parent → 404 AFTER body validation passes — proves the fields are accepted
    by the contract, no committed rows / teardown)."""
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
        "category": "contract", "tags": ["signed", "final"],
    })
    assert r.status_code == 404  # parent authz, not a 422 → labels accepted


async def test_api_bad_category_type_422(http):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
        "category": 123,  # wrong type
    })
    assert r.status_code == 422


async def test_api_foreign_parent_404(http, storage_configured):
    """A well-formed request against a parent the actor cannot see → the
    scoped .get() returns 404 (never leaks existence). No rows written."""
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 404


async def test_api_list_foreign_parent_404(http):
    r = await http.get("/api/v1/documents", headers=_token(),
                       params={"entity_type": "opportunity",
                               "entity_id": str(uuid.uuid4())})
    assert r.status_code == 404


# ── No storage configured → say so, do not fake a URL ────────────────────────
#
# Uploads are direct-to-blob: the browser PUTs the bytes to the grant URL
# itself. With DOCUMENT_STORAGE_PROVIDER at its `memory` default the API used
# to hand out the in-memory double's placeholder URL, which resolves nowhere —
# so the PUT died at DNS and the user was told "Network error during upload".
# That was the entire document experience of dev/UAT, which ships no
# DOCUMENT_STORAGE_PROVIDER and no AZURE_STORAGE_* at all: every file, every
# record, every user, one sentence blaming the network for a setting.


async def test_no_browser_uploadable_storage_is_refused(http, storage_unconfigured):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    # 503, not 500: nothing is broken. The environment was never pointed at
    # storage, and the fix is configuration rather than a retry.
    assert r.status_code == 503


async def test_the_refusal_names_the_setting_to_change(http, storage_unconfigured):
    """The whole point. "Network error" sent people to look at the network;
    this has to send them to the one place the problem actually is."""
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    # The app wraps errors in {"error": {code, message, details}} — the
    # envelope the frontend's formatApiError reads, so this IS the sentence
    # that reaches the upload row.
    detail = r.json()["error"]["message"]
    assert "DOCUMENT_STORAGE_PROVIDER" in detail
    assert "AZURE_STORAGE_ACCOUNT_URL" in detail
    # Never blames the network — that sentence is what cost the diagnosis.
    assert "network" not in detail.lower()


async def test_retry_is_refused_too(http, storage_unconfigured):
    """Retry re-arms a FAILED upload with a fresh grant. Against storage that
    cannot receive it, that is the same dead end behind a button offering to
    fix it. A 404 here would mean the guard ran too late — after the document
    lookup — so the refusal must beat the missing row."""
    r = await http.post(f"/api/v1/documents/{uuid.uuid4()}/retry", headers=_token())
    assert r.status_code == 503


async def test_body_validation_still_comes_first(http, storage_unconfigured):
    """A malformed request is malformed whatever the storage says. Pydantic
    runs before the handler, so this must stay 422 — otherwise the refusal
    would be masking real input errors from anyone testing this environment."""
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "widget", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 422


async def test_auth_still_comes_first(http_raw, storage_unconfigured):
    """A misconfigured environment must not become an oracle: an anonymous
    caller learns 401, never what this deployment's storage looks like."""
    r = await http_raw.post("/api/v1/documents/initiate", json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 401
