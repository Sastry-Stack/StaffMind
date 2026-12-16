"""AgentSettings — per-org enablement + threshold tuning + gate state.

Spec: §06.18 AgentBuilder UI, §06.20 acceptance gates, IR-5 HITL,
      IR-9 no premature completion (auto-demote watchdog).

Reads the registry default and overlays the per-org overrides. Used by:
  * AgentBase.run    — pre-flight enablement check
  * AgentBase.run    — HITL gate decision (confidence vs effective threshold)
  * AgentBuilder UI  — settings tab + telemetry threshold display
  * AgentTelemetryService — auto-demote logic

The service is fully tenancy-scoped (IR-4). Setting changes are
audit-logged. State changes that toggle BETA ↔ GA require
sales_manager / exec / admin role (HITL gate per §06.18).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.agents.registry import REGISTRY, AgentSpec, get
from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.agent_setting import AgentGateState, AgentSetting
from src.services.base import TenantScopedService

_ENABLE_DISABLE_ROLES = frozenset({
    "sales_manager", "exec", "org_admin", "super_admin",
})

# Roles permitted to READ the full agent registry + per-agent settings
# (thresholds, cost ceilings, enabled flag). Sales reps and external partners
# leaked these in the RBAC sweep — this set closes the gap.
_VIEWER_ROLES = frozenset({
    "sales_manager", "sales_ops", "marketing_lead", "exec",
    "org_admin", "super_admin",
})


@dataclass(frozen=True, slots=True)
class EffectiveAgentSettings:
    """Result of merging registry defaults with per-org overrides."""
    agent_id: str
    spec: AgentSpec
    enabled: bool
    gate_state: AgentGateState
    confidence_threshold: float
    acceptance_rate_threshold: float
    override_rate_ceiling: float
    cost_ceiling_per_call_usd: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "name": self.spec.name,
            "phase": self.spec.phase,
            "description": self.spec.description,
            "enabled": self.enabled,
            "gate_state": self.gate_state.value,
            "confidence_threshold": self.confidence_threshold,
            "acceptance_rate_threshold": self.acceptance_rate_threshold,
            "override_rate_ceiling": self.override_rate_ceiling,
            "cost_ceiling_per_call_usd": str(self.cost_ceiling_per_call_usd),
            "requires_hitl_by_default": self.spec.requires_hitl_by_default,
            "spec_doc": self.spec.spec_doc,
            # ADR-009: "operator"/"researcher" = one of the 2 runtime agents;
            # "capability" = a specialized skill/legacy agent (the UI uses this
            # so it never claims all N entries are interactive agents).
            "kind": self.spec.kind,
        }


class AgentSettingsService(TenantScopedService):
    async def _get_row(self, agent_id: str) -> AgentSetting | None:
        stmt = (
            select(AgentSetting)
            .where(AgentSetting.org_id == self.org_id)
            .where(AgentSetting.agent_id == agent_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def effective(self, agent_id: str) -> EffectiveAgentSettings:
        spec = get(agent_id)
        if spec is None:
            raise NotFound(f"Unknown agent_id: {agent_id!r}.")
        row = await self._get_row(agent_id)
        return EffectiveAgentSettings(
            agent_id=agent_id,
            spec=spec,
            enabled=(row.enabled if row else True),
            gate_state=(row.gate_state if row else AgentGateState.BETA),
            confidence_threshold=float(
                row.confidence_threshold_override
                if row and row.confidence_threshold_override is not None
                else spec.default_confidence_threshold
            ),
            acceptance_rate_threshold=float(
                row.acceptance_rate_threshold_override
                if row and row.acceptance_rate_threshold_override is not None
                else spec.default_acceptance_rate_threshold
            ),
            override_rate_ceiling=float(
                row.override_rate_ceiling_override
                if row and row.override_rate_ceiling_override is not None
                else spec.default_override_rate_ceiling
            ),
            cost_ceiling_per_call_usd=(
                row.cost_ceiling_per_call_usd_override
                if row and row.cost_ceiling_per_call_usd_override is not None
                else spec.cost_ceiling_per_call_usd
            ),
        )

    async def list_all(self) -> list[EffectiveAgentSettings]:
        # Role gate — agent thresholds + cost ceilings are sensitive admin
        # config, not safe to expose to sales reps or external partners.
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Reading agent registry settings requires a leadership, ops, or admin role.",
                details={"actor_role": self.actor.role, "required_any_of": sorted(_VIEWER_ROLES)},
            )
        return [await self.effective(a) for a in REGISTRY]

    async def set_enabled(self, agent_id: str, *, enabled: bool) -> EffectiveAgentSettings:
        if self.actor.role not in _ENABLE_DISABLE_ROLES:
            raise PermissionDenied(
                "Enable/disable requires sales_manager or above.",
                details={"actor_role": self.actor.role},
            )
        if get(agent_id) is None:
            raise NotFound(f"Unknown agent_id: {agent_id!r}.")
        await self._upsert(agent_id, enabled=enabled)
        await self.write_audit(
            action="agent.enabled" if enabled else "agent.disabled",
            entity_type="agent_settings",
            entity_id=None,
            context={"agent_id": agent_id, "enabled": enabled},
        )
        return await self.effective(agent_id)

    async def set_thresholds(
        self,
        agent_id: str,
        *,
        confidence_threshold: float | None = None,
        acceptance_rate_threshold: float | None = None,
        override_rate_ceiling: float | None = None,
        cost_ceiling_per_call_usd: Decimal | None = None,
    ) -> EffectiveAgentSettings:
        if self.actor.role not in _ENABLE_DISABLE_ROLES:
            raise PermissionDenied(
                "Threshold tuning requires sales_manager or above.",
            )
        spec = get(agent_id)
        if spec is None:
            raise NotFound(f"Unknown agent_id: {agent_id!r}.")
        # Validate ranges
        for v, name in (
            (confidence_threshold, "confidence_threshold"),
            (acceptance_rate_threshold, "acceptance_rate_threshold"),
            (override_rate_ceiling, "override_rate_ceiling"),
        ):
            if v is not None and not 0.0 <= v <= 1.0:
                raise Validation(f"{name} must be in [0, 1]; got {v}.")
        if cost_ceiling_per_call_usd is not None and cost_ceiling_per_call_usd < 0:
            raise Validation("cost_ceiling_per_call_usd must be >= 0.")
        await self._upsert(
            agent_id,
            confidence_threshold_override=Decimal(str(confidence_threshold)) if confidence_threshold is not None else None,
            acceptance_rate_threshold_override=Decimal(str(acceptance_rate_threshold)) if acceptance_rate_threshold is not None else None,
            override_rate_ceiling_override=Decimal(str(override_rate_ceiling)) if override_rate_ceiling is not None else None,
            cost_ceiling_per_call_usd_override=cost_ceiling_per_call_usd,
        )
        await self.write_audit(
            action="agent.threshold_changed",
            entity_type="agent_settings",
            entity_id=None,
            context={
                "agent_id": agent_id,
                "confidence_threshold": confidence_threshold,
                "acceptance_rate_threshold": acceptance_rate_threshold,
                "override_rate_ceiling": override_rate_ceiling,
                "cost_ceiling_per_call_usd": str(cost_ceiling_per_call_usd) if cost_ceiling_per_call_usd else None,
            },
        )
        return await self.effective(agent_id)

    async def transition_gate(
        self,
        agent_id: str,
        *,
        new_state: AgentGateState,
    ) -> EffectiveAgentSettings:
        """Manual gate transition (beta ↔ ga). Requires sales_manager+."""
        if self.actor.role not in _ENABLE_DISABLE_ROLES:
            raise PermissionDenied("Gate transition requires sales_manager or above.")
        if get(agent_id) is None:
            raise NotFound(f"Unknown agent_id: {agent_id!r}.")
        row = await self._get_row(agent_id)
        prior = row.gate_state if row else AgentGateState.BETA
        if prior == new_state:
            raise Conflict(f"Agent {agent_id} already in state {new_state.value}.")
        await self._upsert(
            agent_id,
            gate_state=new_state,
            gate_state_changed_at=datetime.now(UTC),
            gate_state_changed_by_user_id=self.actor.user_id,
        )
        await self.write_audit(
            action="agent.state_changed",
            entity_type="agent_settings",
            entity_id=None,
            context={
                "agent_id": agent_id,
                "from": prior.value, "to": new_state.value,
            },
        )
        return await self.effective(agent_id)

    async def _upsert(self, agent_id: str, **fields: Any) -> None:
        # Use Postgres ON CONFLICT to upsert (org_id, agent_id) → fields.
        stmt = (
            pg_insert(AgentSetting)
            .values(org_id=self.org_id, agent_id=agent_id, **fields)
            .on_conflict_do_update(
                index_elements=["org_id", "agent_id"],
                set_={k: v for k, v in fields.items()},
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()
