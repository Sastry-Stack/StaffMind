"""Per-organization Entra SSO: the right directory, or none at all.

WHAT PHASE 8 CHANGED
--------------------
Entra app registrations are per organization now. The authority and client id
differ per tenant, so `/auth/sso/start` resolves the organization from the
email DOMAIN before it can build a redirect at all.

That makes the start endpoint the new trust boundary, and these tests drive it
over real HTTP. They need no Microsoft: building an authorize URL is pure
string work, and the interesting failures all happen before any network call.

THE THREE PROPERTIES WORTH THE FILE
-----------------------------------
1. **An unconfigured organization is refused, never served someone else's
   credentials.** This is the one failure that would be unrecoverable — a
   tenant's staff authenticating against another tenant's directory — and it
   is the reason `fallback_mode` defaults to `fail_closed`.
2. **Every refusal before authentication reads identically** (IAM-14).
   Otherwise this endpoint answers "is company X a customer of yours, and are
   they set up yet?" for anyone who cares to ask.
3. **The organization reaches the callback through the OIDC state**, which is
   the only channel between the two halves that a caller cannot write to.
"""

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
    """Two orgs with registered email domains, and REAL Entra mode.

    `ENTRA_DEV_MOCK` is forced off: with it on, `/sso/start` short-circuits to
    a synthetic callback URL and never touches the per-org resolution these
    tests exist to check — the tests would pass against a build where all of
    Phase 8 had been deleted.
    """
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
    """What migration 0092 does for the SSO incumbent."""
    from src.models.org_integration_config import OrgIntegrationConfig

    session.add(OrgIntegrationConfig(
        org_id=org_id, connector="entra_sso", enabled=False,
        fallback_mode="platform",
    ))
    await session.flush()


# ------------------------------------------------------- the fail-closed tier


@pytest.mark.asyncio
async def test_an_org_with_no_entra_config_is_refused(sso):
    """THE test of this file.

    Org B has no `entra_sso` row and no per-org environment variables. The
    deployment DOES have `ENTRA_*` set — the incumbent's credentials, sitting
    right there in settings. A tenant with nothing configured must not reach
    them, because that would send its staff to another company's directory to
    authenticate.
    """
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
    """IAM-14. Two different internal states, one sentence.

    If these differed, the sign-in page would answer "is this company a
    customer of yours?" to anyone who typed a domain — and then "are they
    live yet?" as a bonus. Neither question has an authenticated asker.
    """
    unknown = await _start(sso, f"nobody@{uuid.uuid4().hex[:10]}.com")
    unconfigured = await _start(sso, sso.email_b)

    assert unknown.status_code == unconfigured.status_code == 401
    assert unknown.json() == unconfigured.json(), (
        "an unknown domain and an unconfigured organization answer "
        f"differently: {unknown.text[:160]} vs {unconfigured.text[:160]}"
    )


# ------------------------------------------------ the platform-fallback tier


@pytest.mark.asyncio
async def test_the_incumbent_keeps_using_the_deployment_credentials(sso, session):
    """Migration 0092's whole purpose, asserted.

    The organization that has been signing in through the shared app
    registration must notice nothing. Its row says `fallback_mode=platform`,
    and the authorize URL that comes back is built from the same `ENTRA_*`
    env vars it has always used.
    """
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
    """Org A's grant must do nothing for org B.

    `fallback_mode` lives on a row keyed by organization, so this should be
    true by construction — which is exactly the kind of claim that is worth
    one test, because the day it stops being true nothing else would notice.
    """
    await _grant_platform_fallback(session, sso.world.org_a.id)

    assert (await _start(sso, sso.email_a)).status_code == 200
    assert (await _start(sso, sso.email_b)).status_code == 401


# ------------------------------------------------------ the per-org env tier


@pytest.mark.asyncio
async def test_an_org_configured_by_environment_uses_its_own_directory(
    sso, session, monkeypatch
):
    """The onboarding path: `ORGCFG__<SLUG>__ENTRA_SSO__*`.

    This is the assertion that matters for a second tenant — not merely that
    org B can sign in, but that it is sent to ITS directory and not the
    deployment's. The platform credentials are set throughout this file, so a
    regression that fell back would still return 200 and still look fine.
    """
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
    """The dangerous middle state.

    Someone sets two of the three variables and stops. It LOOKS configured to
    whoever set it. If that fell through to the platform credentials, the
    tenant would silently authenticate against the wrong directory — and the
    person who half-configured it would have no reason to look again.
    """
    slug = sso.world.org_b.slug.upper().replace("-", "_")
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__TENANT_ID", ORG_B_TENANT)
    monkeypatch.setenv(f"ORGCFG__{slug}__ENTRA_SSO__CLIENT_ID", ORG_B_CLIENT)
    # client_secret deliberately absent.
    await _grant_platform_fallback(session, sso.world.org_b.id)

    r = await _start(sso, sso.email_b)
    assert r.status_code == 401, (
        "a half-configured org fell through to the deployment's credentials: "
        f"{r.text[:200]}"
    )


# ----------------------------------------------------------- the binding tier


@pytest.mark.asyncio
async def test_the_state_carries_the_org_and_a_nonce(sso, session):
    """The callback receives only `code` and `state` from Microsoft.

    So the organization has to travel in the state, and the nonce with it.
    Without the org the callback cannot know which client secret to exchange
    against; without the nonce a token minted for another sign-in attempt
    could be replayed into this one.
    """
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
    """Consuming it twice must not succeed twice — otherwise a captured
    callback URL can be replayed."""
    from src.services.auth_service import consume_sso_state

    await _grant_platform_fallback(session, sso.world.org_a.id)
    state = (await _start(sso, sso.email_a)).json()["state"]

    assert await consume_sso_state(state) is not None
    assert await consume_sso_state(state) is None, "the state was reusable"


@pytest.mark.asyncio
async def test_the_login_hint_is_the_address_the_caller_typed(sso, session):
    """A convenience, asserted so it cannot drift into something else.

    It pre-fills Microsoft's account picker. It is NOT a tenancy control —
    the authority is already pinned to the org's directory — and nothing
    downstream may start trusting it.
    """
    await _grant_platform_fallback(session, sso.world.org_a.id)
    r = await _start(sso, sso.email_a)
    assert _query(r.json()["authorize_url"])["login_hint"] == sso.email_a


# ------------------------------------------- the Redis-fault tier (the scar)


class _BrokenRedis:
    """A Redis that accepts connections and rejects the command.

    Exactly what the deployed 6.0.14 cache did to `GETDEL`: the connection is
    fine, `PING` works, health is green, and the one command we needed comes
    back `unknown command`.

    NOTE, added 2026-12-09: this fake RAISES, instantly — and that is why the
    suite below did not catch the outage of 2026-12-08, which was a HANG. An
    error returns; a hang occupies, and occupies a database connection with it.
    The two are different failure modes and a fake that raises cannot stand in
    for one that blocks. Both now live in
    `tests/integration/test_tenant_state_faults_live.py`; keep them distinct.
    """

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
    """THE REGRESSION TEST FOR THE OUTAGE OF 2026-10-05.

    `consume_sso_state` used `GETDEL`, which needs Redis 6.2. The deployed
    cache was 6.0.14, so every call returned `unknown command 'GETDEL'` — and
    the old code caught that and returned `None`, which the callback reads as
    "no such state". Every sign-in failed telling the user their session had
    expired, while the state sat in Redis with five minutes left on it.

    The lie cost hours: the message sent us through scaling, probes, memory,
    ingress and the application's own code, because the one thing it ruled
    out was the one thing that was wrong.

    So the assertion is not "it handles the error" — it is that a broken
    dependency NEVER AGAIN presents as a user mistake.
    """
    from redis.exceptions import ResponseError

    from src.core.exceptions import DegradedMode
    from src.services import auth_service

    broken = _BrokenRedis(ResponseError("unknown command 'GETDEL'"))

    async def _fake_redis():
        return broken

    monkeypatch.setattr(auth_service, "_redis", _fake_redis)

    with pytest.raises(DegradedMode):
        await auth_service.consume_sso_state("any-state")

    # ...and the write half too: a state that cannot be stored must not yield
    # an authorize URL that cannot possibly complete.
    with pytest.raises(DegradedMode):
        await auth_service.bind_sso_state(
            "any-state", org_id=uuid.uuid4(), nonce="n"
        )


@pytest.mark.asyncio
async def test_consuming_a_state_does_not_need_getdel(sso, session):
    """The fix, asserted behaviourally rather than by grepping the source.

    `MULTI`/`EXEC` has existed since Redis 2.0, so the round trip below works
    on the 6.0 cache this application actually connects to. A future change
    back to a 6.2-only command fails here rather than in production.

    MINIMUM SUPPORTED REDIS IS 6.0 — and note it is NOT the version in
    `docker/redis/Dockerfile`. The application does not necessarily connect to
    the Redis this repository ships, which is precisely how the original
    defect stayed invisible.
    """
    from src.services.auth_service import bind_sso_state, consume_sso_state

    state = f"probe-{uuid.uuid4().hex}"
    org_id = sso.world.org_a.id

    await bind_sso_state(state, org_id=org_id, nonce="probe-nonce")

    first = await consume_sso_state(state)
    assert first is not None, "the state did not round-trip"
    assert first["org_id"] == str(org_id)
    assert first["nonce"] == "probe-nonce"

    # Single-use is preserved: the pipeline deletes in the same transaction.
    assert await consume_sso_state(state) is None
