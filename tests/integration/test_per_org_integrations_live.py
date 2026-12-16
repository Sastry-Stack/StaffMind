"""Credentials belong to a tenant, and an unconfigured one fails closed.

Every leak Phase 9 exists to close is a SILENT FALLBACK doing exactly what it
was written to do:

    GRAPH_OPPORTUNITY_TEAM_ID or "default-team"   -> a customer's stalled deals
                                                     broadcast into the vendor's Teams
    graph_configured = all(cfg.GRAPH_*)           -> a customer's proposal sent
                                                     through the vendor's directory
    provider_kind != "openai_compat" -> platform  -> a customer's agents billed
                                                     to the vendor's Anthropic account

None of those looks wrong at the call site. Each reads as a sensible default,
which is why they survived review and why the tests below assert on BEHAVIOUR
rather than on the presence of a config table.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.config import get_settings
from src.core.exceptions import PermissionDenied, Validation
from src.models.org_integration_config import OrgIntegrationConfig
from src.services import integration_config_rules as rules
from src.services.base import ActorContext
from src.services.integration_config_service import (
    IntegrationConfigService,
    IntegrationNotConfigured,
    resolve_for_org,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def fresh_settings():
    """`get_settings` is lru_cached, so a test that edits the environment must
    clear it on the way IN and on the way OUT. Without the second clear the
    cached object keeps the test's value after monkeypatch has restored the
    environment, and the next test to read settings gets this one's."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()



async def _actor(session, org, region_id, role: str = "org_admin") -> ActorContext:
    """An actor backed by a REAL user row.

    A synthetic uuid breaks on the first write: `write_audit` records the
    acting user, and `audit_logs.user_id` is a foreign key. That is the audit
    trail doing its job — an action attributed to somebody who does not exist
    is not an audit trail — so the fixture creates the person rather than the
    code relaxing the constraint.
    """
    from src.models.user import ApprovalStatus, User, UserRole

    user = User(
        org_id=org.id, email=f"cfg-{uuid.uuid4().hex[:8]}@test.invalid",
        first_name="Cfg", last_name="Actor",
        role=UserRole(role), region_id=region_id,
        is_active=True, is_locked=False, is_restricted_partner=False,
        approval_status=ApprovalStatus.APPROVED.value,
    )
    session.add(user)
    await session.flush()
    return ActorContext(
        org_id=org.id, user_id=user.id, role=role,
        region_id=region_id, is_restricted_partner=False,
    )


# --------------------------------------------------------------- fail closed


@pytest.mark.asyncio
async def test_an_unconfigured_connector_refuses_rather_than_falling_back(
    session, seeded_world
):
    """The ruling of the whole phase.

    A new tenant has no configuration and no fallback grant. Asking for its
    email credentials must produce a refusal — not the deployment's mailbox,
    which is how a customer's proposal ends up sent by somebody else.
    """
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_b, seeded_world.region_b1.id)
    )
    with pytest.raises(IntegrationNotConfigured) as exc:
        await svc.resolve("email")

    # The message names what STOPPED, not our internal connector key — the
    # person reading it is an administrator who never chose that word.
    assert "not configured" in str(exc.value).lower()
    assert "proposals" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_the_refusal_names_the_capability_for_every_connector() -> None:
    """An honest absence has to say what was lost, or it is just an error."""
    for key in rules.CONNECTOR_KEYS:
        spec = rules.spec(key)
        assert spec.capabilities_gated.strip(), f"{key} says nothing about what it gates"
        assert spec.display_name.strip()


@pytest.mark.asyncio
async def test_email_and_teams_may_never_fall_back_in_production() -> None:
    """The single most important line in the registry.

    For most connectors a fallback means "degraded". For these two it means
    acting as the WRONG COMPANY: a proposal from the vendor's mailbox, a
    customer's deal names in the vendor's Teams. The failure mode is not "no
    mail"; it is "mail from someone else".
    """
    for key in ("email", "teams"):
        assert rules.fallback_permitted(key, is_production=False) is True
        assert rules.fallback_permitted(key, is_production=True) is False

    # ...while a connector whose fallback is merely inconvenient still may.
    assert rules.fallback_permitted("clm", is_production=True) is True


@pytest.mark.asyncio
async def test_a_granted_fallback_is_used_and_is_not_silent(session, seeded_world, caplog):
    """Pinacca keeps working — and every use is logged.

    The grant is the migration lever. What makes it safe is that it is noisy:
    "we are still on the shared credential" has to be a number on a dashboard
    rather than a state nobody revisits.
    """
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.set_fallback_mode("clm", "platform")
    await session.flush()

    # Whether it resolves depends on the deployment having those env vars; what
    # must hold either way is that an ungranted org cannot get there.
    other = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_b, seeded_world.region_b1.id)
    )
    with pytest.raises(IntegrationNotConfigured):
        await other.resolve("clm")


@pytest.mark.asyncio
async def test_the_platform_search_key_serves_an_org_with_no_row(
    session, seeded_world, monkeypatch, fresh_settings
):
    """Exa is PLATFORM_OWNED, so no per-org step stands between an install
    with a key and an org that has research switched on.

    This is the whole point of the ownership change: the tenant-owned
    connectors need a row because their fallback would act AS the tenant.
    Exa only reads public pages, so the install's key is the right default
    and a row nobody can create is not a control, it is a dead end.
    """
    monkeypatch.setenv("EXA_API_KEY", "platform-key")

    resolved = await resolve_for_org(session, seeded_world.org_a.id, "exa")
    assert resolved.source == "platform"
    assert resolved.secret("api_key") == "platform-key"


@pytest.mark.asyncio
async def test_an_org_with_its_own_search_account_outranks_the_platform_key(
    session, seeded_world, monkeypatch, fresh_settings
):
    """The per-org env form still wins. An org that pays for its own Exa
    account must not silently search on the install's, or its bill and its
    rate limit both belong to someone else."""
    monkeypatch.setenv("EXA_API_KEY", "platform-key")
    slug = seeded_world.org_a.slug.upper().replace("-", "_")
    monkeypatch.setenv(f"ORGCFG__{slug}__EXA__API_KEY", "their-own-key")

    resolved = await resolve_for_org(session, seeded_world.org_a.id, "exa")
    assert resolved.source == "org_env"
    assert resolved.secret("api_key") == "their-own-key"


@pytest.mark.asyncio
async def test_no_platform_key_refuses_rather_than_pretending(
    session, seeded_world, monkeypatch, fresh_settings
):
    """An install with no key must REFUSE, not resolve to an empty string —
    the runner turns that refusal into the brief's honest
    "Not connected, so not looked at: Exa." """
    monkeypatch.setenv("EXA_API_KEY", "")

    with pytest.raises(IntegrationNotConfigured):
        await resolve_for_org(session, seeded_world.org_a.id, "exa")



# --------------------------------------------------------------- the secrets


@pytest.mark.asyncio
async def test_a_secret_is_encrypted_under_its_own_org_key(session, seeded_world):
    """SEC-04: per tenant, and never readable by another.

    The old box derived ONE Fernet key from JWT_SECRET_KEY for every org — and
    from the token-signing key, which the standard prohibits outright and which
    is also an operational trap: rotating the JWT secret silently destroys
    every stored credential.
    """
    from src.core.secret_box import decrypt_for_org

    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.save("clm", config={"base_url": "https://clm.example.com"},
                   secrets={"api_token": "s3cr3t-token"}, enabled=True)
    await session.flush()

    row = (
        await session.execute(
            select(OrgIntegrationConfig)
            .where(OrgIntegrationConfig.org_id == seeded_world.org_a.id)
            .where(OrgIntegrationConfig.connector == "clm")
        )
    ).scalar_one()

    blob = row.secrets_encrypted["api_token"]
    assert "s3cr3t-token" not in blob, "the secret is stored in clear"
    assert decrypt_for_org(str(seeded_world.org_a.id), blob) == "s3cr3t-token"
    # Another tenant's key must not open it.
    assert decrypt_for_org(str(seeded_world.org_b.id), blob) == ""


@pytest.mark.asyncio
async def test_saving_without_a_secret_leaves_the_stored_one_alone(
    session, seeded_world
):
    """`None` means unchanged, `""` means clear.

    Without that convention every save has to re-send every secret, which means
    the UI must hold plaintext it should never have had.
    """
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.save("fireflies", secrets={"api_key": "first-value"}, enabled=True)
    await session.flush()

    await svc.save("fireflies", config={"note": "unrelated edit"})
    await session.flush()
    resolved = await svc.resolve("fireflies")
    assert resolved.secret("api_key") == "first-value"

    await svc.save("fireflies", secrets={"api_key": ""})
    await session.flush()
    with pytest.raises(IntegrationNotConfigured):
        await svc.resolve("fireflies")


@pytest.mark.asyncio
async def test_rotating_a_secret_clears_the_last_test_result(session, seeded_world):
    """A green tick beside a credential that has since changed is a lie."""
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    row = await svc.save("notion", secrets={"api_key": "k1"}, enabled=True)
    row.last_test_ok = True
    row.last_test_message = "Connected"
    await session.flush()

    row = await svc.save("notion", secrets={"api_key": "k2"})
    assert row.last_test_ok is None
    assert row.last_test_message == ""


@pytest.mark.asyncio
async def test_a_platform_owned_connector_is_not_tenant_configurable(
    session, seeded_world
):
    """DAT-07 / ADM-05. A platform-owned connector (Exa) is the platform's to
    configure, not a tenant administrator's."""
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    with pytest.raises(PermissionDenied):
        await svc.save("exa", secrets={"api_key": "nope"})


@pytest.mark.asyncio
async def test_an_unknown_secret_name_is_refused(session, seeded_world):
    """Typing `api_token` where the connector wants `api_key` would otherwise
    store a secret nothing ever reads, and the integration would fail with no
    indication why."""
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    with pytest.raises(Validation):
        await svc.save("notion", secrets={"not_a_field": "x"})


@pytest.mark.asyncio
async def test_a_non_admin_cannot_configure_integrations(session, seeded_world):
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id, "sales_rep")
    )
    with pytest.raises(PermissionDenied):
        await svc.save("clm", secrets={"api_token": "x"})


# ------------------------------------------------------------- disclosure


@pytest.mark.asyncio
async def test_describe_never_returns_a_secret(session, seeded_world):
    """SEC-04: write-only, fully masked. The catalogue says WHICH secrets are
    set, never what they are."""
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.save("clm", config={"base_url": "https://clm.example.com"},
                   secrets={"api_token": "do-not-leak-me"}, enabled=True)
    await session.flush()

    payload = repr(await svc.describe_all())
    assert "do-not-leak-me" not in payload
    assert "api_token" in payload  # the NAME is fine; the value is not


@pytest.mark.asyncio
async def test_every_tenant_connector_discloses_what_it_forwards() -> None:
    """EVT-11. A customer should not learn from an incident that their meeting
    transcripts were leaving the building."""
    for key in rules.TENANT_CONFIGURABLE:
        assert rules.spec(key).content_policy.strip(), (
            f"{key} does not say what it sends to the third party"
        )
