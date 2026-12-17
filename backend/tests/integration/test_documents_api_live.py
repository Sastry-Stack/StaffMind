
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
    supports_browser_upload = True


class _NotCapable:
    supports_browser_upload = False


@pytest.fixture
def storage_configured(monkeypatch):
    monkeypatch.setattr(documents_router, "get_storage_provider", lambda: _Capable())


@pytest.fixture
def storage_unconfigured(monkeypatch):
    monkeypatch.setattr(documents_router, "get_storage_provider", lambda: _NotCapable())


@pytest_asyncio.fixture
async def http_raw():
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


_ORG = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
_USER = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
_REGION = uuid.UUID("00000000-0000-0000-0000-0000000000c1")

def _pin_actor(app, *, org_id, user_id, region_id, role="sales_rep"):
    from src.core.deps import get_current_actor
    from src.services.base import ActorContext

    actor = ActorContext(
        org_id=org_id, user_id=user_id, role=role,
        region_id=region_id, is_restricted_partner=False,
    )
    app.dependency_overrides[get_current_actor] = lambda: actor
    return actor


def _token() -> dict[str, str]:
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
    r = await http.get("/api/v1/documents", headers=_token())
    assert r.status_code == 422


async def test_api_initiate_accepts_labels(http, storage_configured):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
        "category": "contract", "tags": ["signed", "final"],
    })
    assert r.status_code == 404


async def test_api_bad_category_type_422(http):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
        "category": 123,
    })
    assert r.status_code == 422


async def test_api_foreign_parent_404(http, storage_configured):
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


async def test_no_browser_uploadable_storage_is_refused(http, storage_unconfigured):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 503


async def test_the_refusal_names_the_setting_to_change(http, storage_unconfigured):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    detail = r.json()["error"]["message"]
    assert "DOCUMENT_STORAGE_PROVIDER" in detail
    assert "AZURE_STORAGE_ACCOUNT_URL" in detail
    assert "network" not in detail.lower()


async def test_retry_is_refused_too(http, storage_unconfigured):
    r = await http.post(f"/api/v1/documents/{uuid.uuid4()}/retry", headers=_token())
    assert r.status_code == 503


async def test_body_validation_still_comes_first(http, storage_unconfigured):
    r = await http.post("/api/v1/documents/initiate", headers=_token(), json={
        "entity_type": "widget", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 422


async def test_auth_still_comes_first(http_raw, storage_unconfigured):
    r = await http_raw.post("/api/v1/documents/initiate", json={
        "entity_type": "account", "entity_id": str(uuid.uuid4()),
        "filename": "x.pdf", "content_type": "application/pdf", "size_bytes": 5,
    })
    assert r.status_code == 401
