"""Agent layer — Phase 2a.

Spec: §06 intelligence, FR-AGT-01..16, Iron Rule 5 (HITL).

Every agent:
  1. Inherits AgentBase (carries ActorContext + LLM client + audit hook).
  2. Returns an `AgentDecision` row written to `agent_decisions` table.
  3. Sets `hitl_status=PENDING` whenever the output is customer-visible
     or financially-material.
  4. Raises DegradedMode (Iron Rule 8) on any LLM failure.

Numbering note: not every AGT-NN has an `agt_NN.py` file here. AGT-05/06/16
are EMBEDDED in services (see `registry.py` `embedded_in_service=` — e.g.
transcript summarisation / tag approval), AGT-10 (pipeline Q&A) consolidated
into Ask StaffMind (ADR-009) — its query brain is the shared
`services/pipeline_query.py` capability, no standalone agent — and the Deal
Coach / Revenue Controller run as full services (AGT-COACH / AGT-RC).
`registry.py` is the source of truth for which surface each agent resolves to.
"""

from src.agents.base import AgentBase, AgentResult

__all__ = ["AgentBase", "AgentResult"]
