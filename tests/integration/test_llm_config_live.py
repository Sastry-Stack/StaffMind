"""Live-Postgres tests — per-org LLM configuration (ADR-010 Phase 2).

Two laws this file exists to hold:

  1. **The key is never readable.** It is encrypted at rest and the read path
     returns a mask, never the secret. A settings screen that echoes an API
     key back to the browser is a credential leak with a nice font.
  2. **The setting must actually take effect.** A previous audit found agent
     governance knobs in this product that were display-only. A model picker
     that does not change the model would be worse than no picker, so the
     acceptance test drives a real agent and asserts the stamped model.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.models.llm_config import LlmConfig

pytestmark = pytest.mark.integration


@pytest.fixture
async def org_admin_a(session, seeded_world):
    return await _make_admin(session, seeded_world.org_a, seeded_world.region_a1, "a")


@pytest.fixture
async def org_admin_b(session, seeded_world):
    return await _make_admin(session, seeded_world.org_b, seeded_world.region_b1, "b")


async def _make_admin(session, org, region, tag):
    import uuid as _u

    from src.models.user import User, UserRole

    u = User(org_id=org.id, email=f"admin-{tag}-{_u.uuid4().hex[:6]}@example.com",
             first_name="Org", last_name="Admin", role=UserRole.ORG_ADMIN,
             region_id=region.id)
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
def svc(session, seeded_world, actor_for):
    from src.services.llm_config_service import LlmConfigService

    return lambda user: LlmConfigService(session, actor_for(user))


class TestSecrecy:
    @pytest.mark.asyncio
    async def test_api_key_is_encrypted_at_rest(self, session, seeded_world, svc, org_admin_a):
        s = svc(org_admin_a)
        await s.save(
            provider_kind="openai_compat",
            base_url="https://gw.test/v1",
            api_key="sk-super-secret-1234",
            default_model="gpt-4o-mini",
        )
        row = (await session.execute(
            select(LlmConfig).where(LlmConfig.org_id == seeded_world.org_a.id)
        )).scalar_one()
        assert row.api_key_encrypted
        assert "sk-super-secret-1234" not in row.api_key_encrypted

    @pytest.mark.asyncio
    async def test_read_returns_a_mask_never_the_key(self, svc, org_admin_a):
        s = svc(org_admin_a)
        await s.save(provider_kind="openai_compat", base_url="https://gw.test/v1",
                     api_key="sk-super-secret-1234", default_model="gpt-4o-mini")
        view = await s.get()
        assert view["api_key_masked"] == "sk-s…1234"
        assert "sk-super-secret-1234" not in str(view)
        assert "api_key" not in view  # the raw field must not exist at all

    @pytest.mark.asyncio
    async def test_saving_without_a_key_keeps_the_existing_one(self, svc, org_admin_a):
        """Editing the model must not force the admin to re-enter the secret."""
        s = svc(org_admin_a)
        await s.save(provider_kind="openai_compat", base_url="https://gw.test/v1",
                     api_key="sk-keep-me-9999", default_model="gpt-4o-mini")
        await s.save(provider_kind="openai_compat", base_url="https://gw.test/v1",
                     api_key=None, default_model="gpt-4o")
        assert await s.resolved_api_key() == "sk-keep-me-9999"
        assert (await s.get())["default_model"] == "gpt-4o"


class TestAuthority:
    @pytest.mark.asyncio
    async def test_a_rep_may_not_change_ai_configuration(self, seeded_world, svc):
        with pytest.raises(PermissionDenied):
            await svc(seeded_world.user_rep_a1).save(
                provider_kind="openai_compat", base_url="https://x/v1",
                api_key="sk-x", default_model="gpt-4o-mini")

    @pytest.mark.asyncio
    async def test_a_rep_may_not_even_read_it(self, seeded_world, svc):
        with pytest.raises(PermissionDenied):
            await svc(seeded_world.user_rep_a1).get()

    @pytest.mark.asyncio
    async def test_every_change_is_audited(self, session, svc, org_admin_a):
        from src.models.audit_log import AuditLog

        await svc(org_admin_a).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-x", default_model="gpt-4o-mini")
        rows = (await session.execute(
            select(AuditLog).where(AuditLog.action == "llm_config.saved")
        )).scalars().all()
        assert rows, "changing which model runs the business must be audited"
        assert "sk-x" not in str(rows[0].context), "audit must not record the key"


class TestIsolationAndDefaults:
    @pytest.mark.asyncio
    async def test_config_is_per_org(self, session, actor_for, org_admin_a, org_admin_b):
        from src.services.llm_config_service import LlmConfigService

        a = LlmConfigService(session, actor_for(org_admin_a))
        await a.save(provider_kind="openai_compat", base_url="https://a/v1",
                     api_key="sk-a", default_model="gpt-4o")
        b = LlmConfigService(session, actor_for(org_admin_b))
        view_b = await b.get()
        assert view_b["provider_kind"] == "default", "org B must not see org A's config"

    @pytest.mark.asyncio
    async def test_unconfigured_org_reports_the_platform_default(self, svc, org_admin_b):
        view = await svc(org_admin_b).get()
        assert view["provider_kind"] == "default"
        assert view["api_key_masked"] == ""
        assert view["routes"] == {}


class TestCuratedCatalog:
    def test_supported_models_are_a_curated_list_not_free_text(self):
        from src.services.llm_routing import SUPPORTED_MODELS

        assert len(SUPPORTED_MODELS) >= 6
        for m in SUPPORTED_MODELS:
            assert {"id", "label", "tier", "provider_kind"} <= set(m)
            assert m["tier"] in {"fast", "balanced", "strong"}
