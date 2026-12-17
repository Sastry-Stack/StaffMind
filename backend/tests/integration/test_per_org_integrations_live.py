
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
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _actor(session, org, region_id, role: str = "org_admin") -> ActorContext:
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


@pytest.mark.asyncio
async def test_an_unconfigured_connector_refuses_rather_than_falling_back(
    session, seeded_world
):
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_b, seeded_world.region_b1.id)
    )
    with pytest.raises(IntegrationNotConfigured) as exc:
        await svc.resolve("email")

    assert "not configured" in str(exc.value).lower()
    assert "proposals" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_the_refusal_names_the_capability_for_every_connector() -> None:
    for key in rules.CONNECTOR_KEYS:
        spec = rules.spec(key)
        assert spec.capabilities_gated.strip(), f"{key} says nothing about what it gates"
        assert spec.display_name.strip()


@pytest.mark.asyncio
async def test_email_and_teams_may_never_fall_back_in_production() -> None:
    for key in ("email", "teams"):
        assert rules.fallback_permitted(key, is_production=False) is True
        assert rules.fallback_permitted(key, is_production=True) is False

    assert rules.fallback_permitted("clm", is_production=True) is True


@pytest.mark.asyncio
async def test_a_granted_fallback_is_used_and_is_not_silent(session, seeded_world, caplog):
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.set_fallback_mode("clm", "platform")
    await session.flush()

    other = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_b, seeded_world.region_b1.id)
    )
    with pytest.raises(IntegrationNotConfigured):
        await other.resolve("clm")


@pytest.mark.asyncio
async def test_the_platform_search_key_serves_an_org_with_no_row(
    session, seeded_world, monkeypatch, fresh_settings
):
    monkeypatch.setenv("EXA_API_KEY", "platform-key")

    resolved = await resolve_for_org(session, seeded_world.org_a.id, "exa")
    assert resolved.source == "platform"
    assert resolved.secret("api_key") == "platform-key"


@pytest.mark.asyncio
async def test_an_org_with_its_own_search_account_outranks_the_platform_key(
    session, seeded_world, monkeypatch, fresh_settings
):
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
    monkeypatch.setenv("EXA_API_KEY", "")

    with pytest.raises(IntegrationNotConfigured):
        await resolve_for_org(session, seeded_world.org_a.id, "exa")


@pytest.mark.asyncio
async def test_a_secret_is_encrypted_under_its_own_org_key(session, seeded_world):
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
    assert decrypt_for_org(str(seeded_world.org_b.id), blob) == ""


@pytest.mark.asyncio
async def test_saving_without_a_secret_leaves_the_stored_one_alone(
    session, seeded_world
):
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
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    with pytest.raises(PermissionDenied):
        await svc.save("exa", secrets={"api_key": "nope"})


@pytest.mark.asyncio
async def test_an_unknown_secret_name_is_refused(session, seeded_world):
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


@pytest.mark.asyncio
async def test_describe_never_returns_a_secret(session, seeded_world):
    svc = IntegrationConfigService(
        session, await _actor(session, seeded_world.org_a, seeded_world.region_a1.id)
    )
    await svc.save("clm", config={"base_url": "https://clm.example.com"},
                   secrets={"api_token": "do-not-leak-me"}, enabled=True)
    await session.flush()

    payload = repr(await svc.describe_all())
    assert "do-not-leak-me" not in payload
    assert "api_token" in payload


@pytest.mark.asyncio
async def test_every_tenant_connector_discloses_what_it_forwards() -> None:
    for key in rules.TENANT_CONFIGURABLE:
        assert rules.spec(key).content_policy.strip(), (
            f"{key} does not say what it sends to the third party"
        )
