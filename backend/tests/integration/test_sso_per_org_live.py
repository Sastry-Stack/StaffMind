
from __future__ import annotations

import urllib.parse as urlparse
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.integration


PLATFORM_TENANT = "11111111-1111-4111-8111-111111111111"
PLATFORM_CLIENT = "22222222-2222-4222-8222-222222222222"
ORG_B_TENANT = "33333333-3333-4333-8333-333333333333"
ORG_B_CLIENT = "44444444-4444-4444-8444-444444444444"


@pytest_asyncio.fixture
async def sso(session, seeded_world, monkeypatch):
    from src.core import config as core_config
    from src.db.session import get_db_session
    from src.main import create_app
    from src.models.org_email_domain import OrgEmailDomain

    w = seeded_world

    monkeypatch.setenv("ENTRA_DEV_MOCK", "false")
    monkeypatch.setenv("ENTRA_TENANT_ID", PLATFORM_TENANT)
    monkeypatch.setenv("ENTRA_CLIENT_ID", PLATFORM_CLIENT)
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", "platform-secret")
    monkeypatch.setenv(
        "ENTRA_REDIRECT_URI", "http://test/api/v1/auth/sso/callback"
    )
    core_config.get_settings.cache_clear()

    domain_a = f"org-a-{uuid.uuid4().hex[:8]}.com"
    domain_b = f"org-b-{uuid.uuid4().hex[:8]}.com"
    session.add_all([
        OrgEmailDomain(org_id=w.org_a.id, domain=domain_a),
        OrgEmailDomain(org_id=w.org_b.id, domain=domain_b),
    ])
    await session.flush()

    app = create_app()

    async def _session_override():
        yield session

    app.dependency_overrides[get_db_session] = _session_override

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield type("Sso", (), {
            "client": client, "world": w,
            "domain_a": domain_a, "domain_b": domain_b,
            "email_a": f"someone@{domain_a}",
            "email_b": f"someone@{domain_b}",
        })()

    app.dependency_overrides.clear()
    core_config.get_settings.cache_clear()


async def _start(sso, email: str):
    return await sso.client.post("/api/v1/auth/sso/start", json={"email": email})


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in urlparse.parse_qs(urlparse.urlparse(url).query).items()}


async def _grant_platform_fallback(session, org_id) -> None:
    from src.models.org_integration_config import OrgIntegrationConfig

    session.add(OrgIntegrationConfig(
        org_id=org_id, connector="entra_sso", enabled=False,
        fallback_mode="platform",
    ))
    await session.flush()


@pytest.mark.asyncio
async def test_an_org_with_no_entra_config_is_refused(sso):
    r = await _start(sso, sso.email_b)
    assert r.status_code == 401, (
        f"an unconfigured org was served {r.status_code} — check the body does "
        f"not contain an authorize_url: {r.text[:200]}"
    )
    assert "login.microsoftonline.com" not in r.text
    assert PLATFORM_TENANT not in r.text, (
        "the refusal leaked the platform directory id"
    )


@pytest.mark.asyncio
async def test_an_unknown_domain_and_an_unconfigured_org_are_indistinguishable(sso):
    unknown = await _start(sso, f"nobody@{uuid.uuid4().hex[:10]}.com")
    unconfigured = await _start(sso, sso.email_b)

    assert unknown.status_code == unconfigured.status_code == 401
    assert unknown.json() == unconfigured.json(), (
        "an unknown domain and an unconfigured organization answer "
        f"differently: {unknown.text[:160]} vs {unconfigured.text[:160]}"
    )


@pytest.mark.asyncio
async def test_the_incumbent_keeps_using_the_deployment_credentials(sso, session):
    await _grant_platform_fallback(session, sso.world.org_a.id)

    r = await _start(sso, sso.email_a)
    assert r.status_code == 200, r.text[:300]

    url = r.json()["authorize_url"]
    assert f"login.microsoftonline.com/{PLATFORM_TENANT}/" in url, (
        f"the incumbent was not sent to the deployment's directory: {url[:140]}"
    )
    assert _query(url)["client_id"] == PLATFORM_CLIENT


@pytest.mark.asyncio
async def test_the_fallback_is_granted_per_org_and_not_inherited(sso, session):
    await _grant_platform_fallback(session, sso.world.org_a.id)

    assert (await _start(sso, sso.email_a)).status_code == 200
    assert (await _start(sso, sso.email_b)).status_code == 401


@pytest.mark.asyncio
async def test_an_org_configured_by_environment_uses_its_own_directory(
    sso, session, monkeypatch
):
    slug = sso.world.org_b.slug.upper().replace("-", "_")
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__TENANT_ID", ORG_B_TENANT)
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__CLIENT_ID", ORG_B_CLIENT)
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__CLIENT_SECRET", "org-b-secret")

    r = await _start(sso, sso.email_b)
    assert r.status_code == 200, r.text[:300]

    url = r.json()["authorize_url"]
    q = _query(url)
    assert f"login.microsoftonline.com/{ORG_B_TENANT}/" in url, (
        f"org B was not sent to its own directory: {url[:140]}"
    )
    assert q["client_id"] == ORG_B_CLIENT
    assert PLATFORM_TENANT not in url and PLATFORM_CLIENT not in url, (
        "org B's redirect carries the deployment's credentials"
    )


@pytest.mark.asyncio
async def test_a_half_configured_org_is_refused_rather_than_falling_back(
    sso, session, monkeypatch
):
    slug = sso.world.org_b.slug.upper().replace("-", "_")
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__TENANT_ID", ORG_B_TENANT)
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__CLIENT_ID", ORG_B_CLIENT)
    await _grant_platform_fallback(session, sso.world.org_b.id)

    r = await _start(sso, sso.email_b)
    assert r.status_code == 401, (
        "a half-configured org fell through to the deployment's credentials: "
        f"{r.text[:200]}"
    )


@pytest.mark.asyncio
async def test_the_state_carries_the_org_and_a_nonce(sso, session):
    from src.services.auth_service import consume_sso_state

    await _grant_platform_fallback(session, sso.world.org_a.id)
    r = await _start(sso, sso.email_a)
    assert r.status_code == 200

    state = r.json()["state"]
    bound = await consume_sso_state(state)
    assert bound is not None, "the state was never bound"
    assert bound["org_id"] == str(sso.world.org_a.id), (
        "the state names the wrong organization"
    )
    assert bound["nonce"], "no nonce was bound"
    assert _query(r.json()["authorize_url"])["nonce"] == bound["nonce"], (
        "the nonce in the redirect does not match the one we stored, so the "
        "callback's replay check can never pass"
    )


@pytest.mark.asyncio
async def test_a_state_is_single_use(sso, session):
    from src.services.auth_service import consume_sso_state

    await _grant_platform_fallback(session, sso.world.org_a.id)
    state = (await _start(sso, sso.email_a)).json()["state"]

    assert await consume_sso_state(state) is not None
    assert await consume_sso_state(state) is None, "the state was reusable"


@pytest.mark.asyncio
async def test_the_login_hint_is_the_address_the_caller_typed(sso, session):
    await _grant_platform_fallback(session, sso.world.org_a.id)
    r = await _start(sso, sso.email_a)
    assert _query(r.json()["authorize_url"])["login_hint"] == sso.email_a


class _BrokenRedis:

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def pipeline(self, *a, **kw):
        raise self._exc

    async def setex(self, *a, **kw):
        raise self._exc

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_a_redis_fault_is_not_reported_as_an_expired_session(monkeypatch):
    from redis.exceptions import ResponseError

    from src.core.exceptions import DegradedMode
    from src.services import auth_service

    broken = _BrokenRedis(ResponseError("unknown command 'GETDEL'"))

    async def _fake_redis():
        return broken

    monkeypatch.setattr(auth_service, "_redis", _fake_redis)

    with pytest.raises(DegradedMode):
        await auth_service.consume_sso_state("any-state")

    with pytest.raises(DegradedMode):
        await auth_service.bind_sso_state(
            "any-state", org_id=uuid.uuid4(), nonce="n"
        )


@pytest.mark.asyncio
async def test_consuming_a_state_does_not_need_getdel(sso, session):
    from src.services.auth_service import bind_sso_state, consume_sso_state

    state = f"probe-{uuid.uuid4().hex}"
    org_id = sso.world.org_a.id

    await bind_sso_state(state, org_id=org_id, nonce="probe-nonce")

    first = await consume_sso_state(state)
    assert first is not None, "the state did not round-trip"
    assert first["org_id"] == str(org_id)
    assert first["nonce"] == "probe-nonce"

    assert await consume_sso_state(state) is None
