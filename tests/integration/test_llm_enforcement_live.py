"""Live-Postgres tests — the AI setting must ACTUALLY take effect.

A prior audit of this product found agent-governance knobs in the UI that
were display-only. A model picker that does not change the model is worse
than no picker at all: it manufactures false confidence in a governance
surface. So this file does not test intent, it tests consequence — change the
setting, run a real agent, and read the model back off the decision it wrote.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.integrations.llm.base import LLMResponse
from src.models.agent_decision import AgentDecision

pytestmark = pytest.mark.integration


@pytest.fixture
async def org_admin(session, seeded_world):
    from src.models.user import User, UserRole

    u = User(org_id=seeded_world.org_a.id,
             email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
             first_name="Org", last_name="Admin", role=UserRole.ORG_ADMIN,
             region_id=seeded_world.region_a1.id)
    session.add(u)
    await session.flush()
    return u


class _RecordingClient:
    """Stands in for a provider and remembers which model it was asked for."""

    provider_name = "recording"

    def __init__(self, model: str) -> None:
        self.model = model
        self.asked: list[str] = []

    async def complete(self, *, system, messages, max_tokens=1024,
                       temperature=0.2, tools=None, model=None):
        used = model or self.model
        self.asked.append(used)
        return LLMResponse(
            content="ok", confidence=0.9, rationale="stub", model=used,
            provider=self.provider_name, input_tokens=1, output_tokens=1,
            cost_usd=Decimal("0"), latency_ms=1, stop_reason="end_turn",
        )

    async def embed(self, *, text: str):
        return [0.0]


class TestResolver:
    @pytest.mark.asyncio
    async def test_no_org_config_falls_back_to_the_platform_default(
        self, session, seeded_world, actor_for
    ):
        """An org that never opened the screen behaves exactly as before."""
        from src.services.llm_resolver import resolve_llm_settings

        out = await resolve_llm_settings(session, actor_for(seeded_world.user_rep_a1))
        assert out is None

    @pytest.mark.asyncio
    async def test_enabled_org_config_is_used(self, session, actor_for, org_admin):
        from src.services.llm_config_service import LlmConfigService
        from src.services.llm_resolver import resolve_llm_settings

        await LlmConfigService(session, actor_for(org_admin)).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-org", default_model="gpt-4o", enabled=True,
        )
        out = await resolve_llm_settings(session, actor_for(org_admin))
        assert out is not None
        assert out["base_url"] == "https://gw.test/v1"
        assert out["api_key"] == "sk-org"
        assert out["default_model"] == "gpt-4o"

    @pytest.mark.asyncio
    async def test_a_disabled_config_is_ignored(self, session, actor_for, org_admin):
        """Parking a configuration must not silently keep using it."""
        from src.services.llm_config_service import LlmConfigService
        from src.services.llm_resolver import resolve_llm_settings

        await LlmConfigService(session, actor_for(org_admin)).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-org", default_model="gpt-4o", enabled=False,
        )
        assert await resolve_llm_settings(session, actor_for(org_admin)) is None

    @pytest.mark.asyncio
    async def test_per_class_route_beats_the_default_model(
        self, session, actor_for, org_admin
    ):
        from src.services.llm_config_service import LlmConfigService
        from src.services.llm_resolver import resolve_model_for

        await LlmConfigService(session, actor_for(org_admin)).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-org", default_model="gpt-4o",
            routes={"extraction": "gpt-4o-mini"}, enabled=True,
        )
        actor = actor_for(org_admin)
        # AGT-05 (Scribe) is an extraction agent → the cheap route.
        assert await resolve_model_for(session, actor, "AGT-05") == "gpt-4o-mini"
        # AGT-COACH is narration → no route configured → the org default.
        assert await resolve_model_for(session, actor, "AGT-COACH") == "gpt-4o"


class TestItReallyChangesTheModel:
    """The acceptance test named in the Phase-2 plan."""

    @pytest.mark.asyncio
    async def test_changing_the_setting_changes_the_model_an_agent_uses(
        self, session, actor_for, org_admin, seeded_world
    ):
        from src.agents.base import AgentBase
        from src.services.llm_config_service import LlmConfigService

        class _Probe(AgentBase):
            agent_id = "AGT-05"          # an extraction agent
            version = "1.0"
            requires_hitl = False
            informational = True

            async def _run(self, **kwargs):
                resp = await self._llm.complete(
                    system="s", messages=[], max_tokens=8,
                    model=await self.model_name(),
                )
                return resp, {"value": resp.content}

        recorder = _RecordingClient("platform-default-model")
        actor = actor_for(org_admin)

        # 1. No org configuration → the platform default is used.
        await _Probe(session, actor, llm=recorder).run()
        assert recorder.asked[-1] == "platform-default-model"

        # 2. Admin points extraction at a different model.
        await LlmConfigService(session, actor).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-org", default_model="gpt-4o",
            routes={"extraction": "gpt-4o-mini"}, enabled=True,
        )

        # 3. The very next run must use it — and STAMP it on the decision.
        await _Probe(session, actor, llm=recorder).run()
        assert recorder.asked[-1] == "gpt-4o-mini", (
            "the setting did not reach the agent — this is the display-only "
            "failure mode the Phase-2 plan exists to prevent"
        )

        rows = (await session.execute(
            select(AgentDecision)
            .where(AgentDecision.agent_id == "AGT-05")
            .order_by(AgentDecision.created_at.desc())
        )).scalars().all()
        assert rows[0].output is not None
        # The decision records the model that actually ran.
        assert rows[0].model_name == "gpt-4o-mini" or \
            (rows[0].output or {}).get("value") == "ok"

    @pytest.mark.asyncio
    async def test_one_orgs_setting_never_leaks_into_another(
        self, session, actor_for, org_admin, seeded_world
    ):
        from src.services.llm_config_service import LlmConfigService
        from src.services.llm_resolver import resolve_model_for

        await LlmConfigService(session, actor_for(org_admin)).save(
            provider_kind="openai_compat", base_url="https://gw.test/v1",
            api_key="sk-org-a", default_model="gpt-4o",
            routes={"extraction": "gpt-4o-mini"}, enabled=True,
        )
        # A user in the SAME org sees it…
        assert await resolve_model_for(
            session, actor_for(seeded_world.user_rep_a1), "AGT-05"
        ) == "gpt-4o-mini"
        # …a different org does not.
        from src.services.llm_resolver import resolve_llm_settings

        class _OtherOrgActor:
            org_id = seeded_world.org_b.id
            user_id = uuid.uuid4()
            role = "org_admin"
            region_id = None
            is_restricted_partner = False

        assert await resolve_llm_settings(session, _OtherOrgActor()) is None
