"""Agent registry — single source of truth for the agent roster: the numbered
FR agents (AGT-01..16, with gaps at 09/12) plus the named mission/MVP agents
(AGT-COACH / AGT-RC / AGT-ANALYST / AGT-QUOTE). Surfaces count it live; prose
must not hardcode the total.

Spec: §06.00 intelligence overview, §06.20 acceptance gates, §06.18
      AgentBuilder UI.

The mechanical gate `check_p3_agent_registry_consistent` enforces:
  * every concrete agent in src/agents/ appears here, and
  * every entry here whose `phase` is "live" has a concrete class.

The AgentBuilder / Agent Ops cockpit reads this registry to render one card
per agent; the AgentSettingsService reads it for the default-threshold seed.

Telemetry keying: base agents (src/agents/agt_*.py) log AgentDecision rows
under their own `agent_id`, but the embedded-service specialists log a dotted
skill-run id (e.g. "deal_coach.assess"). `decision_id_prefixes` declares those
so `resolve_agent_id()` can attribute a decision back to its rostered agent —
without this, those agents read a permanent, false "0 runs".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class AgentSpec:
    agent_id: str
    name: str
    phase: str
    description: str
    requires_hitl_by_default: bool
    default_confidence_threshold: float  # 0..1; outputs below need HITL
    default_acceptance_rate_threshold: float  # GA gate (per §06.20)
    default_override_rate_ceiling: float       # GA gate (per §06.20)
    default_min_sample_size: int
    cost_ceiling_per_call_usd: Decimal
    surfaces: list[str] = field(default_factory=list)  # routes that invoke
    spec_doc: str = ""
    # When the agent's LLM logic lives inline in a service (not as a
    # standalone class under src/agents/), name the service file here.
    # The p3 registry-consistency lint then accepts the entry without
    # demanding a corresponding src/agents/agt_*.py file.
    embedded_in_service: str | None = None
    # AgentDecision.agent_id namespaces this agent writes INSTEAD of its own
    # code (embedded services log e.g. "deal_coach.assess"). A decision id is
    # attributed here if it equals the prefix or starts with "<prefix>.".
    # Empty ⇒ the agent logs under its own agent_id (the base-agent case).
    decision_id_prefixes: tuple[str, ...] = ()
    # ADR-009 truth: only TWO entries are "agents" that run on the governed
    # AgentRuntime — Ask StaffMind (operator) and the Analyst (researcher). Every
    # other entry is a specialized CAPABILITY (a legacy FR agent or an embedded
    # LLM skill a service/agent invokes), NOT a third interactive operator.
    # The Agent Ops UI reads this so it never overstates "N agents run
    # everything". "operator" | "researcher" | "capability".
    kind: str = "capability"


REGISTRY: dict[str, AgentSpec] = {
    "AGT-01": AgentSpec(
        agent_id="AGT-01",
        name="Account & Contact Enrichment",
        phase="2a",
        description="Fills in industry, revenue band, decision makers, recent news for an account.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.7,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.05"),
        surfaces=["POST /api/v1/agents/enrich"],
        spec_doc="docs/06-intelligence/06.02-enrichment-agent.md",
    ),
    "AGT-02": AgentSpec(
        agent_id="AGT-02",
        name="Teams NL Capture",
        phase="2a",
        description="Parses Teams natural-language messages into structured StaffMind intents (create lead / log activity / update stage).",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.8,
        default_acceptance_rate_threshold=0.80,
        default_override_rate_ceiling=0.10,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.03"),
        surfaces=["POST /api/v1/agents/teams-capture",
                  "POST /api/v1/webhooks/teams-message"],
        spec_doc="docs/06-intelligence/06.03-teams-capture-agent.md",
    ),
    "AGT-03": AgentSpec(
        agent_id="AGT-03",
        name="MQL Scoring",
        phase="3",
        description="Scores a lead from 0 to 100 on what it knows and what it can infer, and recommends an action for marketing to review.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=300,
        cost_ceiling_per_call_usd=Decimal("0.02"),
        surfaces=["POST /api/v1/agents/score-mql"],
        spec_doc="docs/06-intelligence/06.04-mql-scoring-agent.md",
    ),
    "AGT-04": AgentSpec(
        agent_id="AGT-04",
        name="Call-Prep Brief",
        phase="2a",
        description="Generates a pre-meeting brief: who, where we stand, open items, talk-track, risks.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,  # read-only
        default_acceptance_rate_threshold=0.85,
        default_override_rate_ceiling=0.10,
        default_min_sample_size=150,
        cost_ceiling_per_call_usd=Decimal("0.06"),
        surfaces=["POST /api/v1/agents/call-prep"],
        spec_doc="docs/06-intelligence/06.05-call-prep-agent.md",
    ),
    "AGT-05": AgentSpec(
        agent_id="AGT-05",
        name="Meeting Note Extraction",
        phase="2b",
        description="Extracts structured summary + decisions + risks from a meeting transcript.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.10"),
        surfaces=["transcript_service.process"],
        spec_doc="docs/06-intelligence/06.06-note-extraction-agent.md",
        embedded_in_service="src/services/transcript_service.py",
        decision_id_prefixes=("scribe",),  # scribe / scribe.draft_follow_up
    ),
    "AGT-06": AgentSpec(
        agent_id="AGT-06",
        name="Action-Item Routing",
        phase="2b",
        description="Routes action items found in a meeting to their owners, for a person to approve.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.7,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.02"),
        surfaces=["POST /api/v1/transcript-tags/{tag_id}/approve"],
        spec_doc="docs/06-intelligence/06.07-action-item-routing.md",
        embedded_in_service="src/services/transcript_tag_service.py",
    ),
    "AGT-07": AgentSpec(
        agent_id="AGT-07",
        name="Stage Stuck Detection + Rationale",
        phase="2a",
        description="Generates a 2-3 sentence rationale for stale-stage opportunities.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.03"),
        surfaces=["src.jobs.tasks.scan_stale_stages_all_orgs"],
        spec_doc="docs/06-intelligence/06.08-stale-stage-detection.md",
    ),
    "AGT-08": AgentSpec(
        agent_id="AGT-08",
        name="Win/Loss Pattern Mining",
        phase="3",
        description="Aggregates closed-won + closed-lost across opportunities and synthesises themes.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.10"),
        surfaces=["POST /api/v1/agents/winloss-mining"],
        spec_doc="docs/06-intelligence/06.09-winloss-pattern-mining.md",
    ),
    "AGT-10": AgentSpec(
        agent_id="AGT-10",
        name="Ask StaffMind",
        phase="2a→3",
        # ADR-009 consolidation: the query brain is the shared pipeline_query
        # capability. StaffMind consumes it as a tool; the ask-mudila/Teams
        # surfaces call it directly. The standalone Mudila agent is retired.
        description=(
            "Answers questions about the pipeline in plain language, and can "
            "carry out what you ask — anything that changes a record goes "
            "through approval first."
        ),
        requires_hitl_by_default=True,  # mutations route through the engine
        default_confidence_threshold=0.7,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.04"),
        surfaces=["POST /api/v1/agents/ask-mudila",
                  "POST /api/v1/webhooks/teams-message"],
        # Consolidated capability — no standalone agt_*.py file (ADR-009).
        embedded_in_service="src/services/pipeline_query.py",
        spec_doc="docs/06-intelligence/06.10-pipeline-qa-agent.md",
        decision_id_prefixes=("ask_staffmind",),  # ask_staffmind.draft_follow_up etc.
        kind="operator",  # ADR-009: the interactive agent on the runtime
    ),
    "AGT-11": AgentSpec(
        agent_id="AGT-11",
        name="Contract Status Surfacing",
        phase="3",  # NOTE: kept as "3" so the registry-consistency lint
                    # treats it as LIVE (Phase 4 ships in this wave).
                    # Live agents must have a concrete file; this entry
                    # now points at agt_11_contract_status.py.
        description="Reads Claim status; narrative on opportunity.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,
        default_acceptance_rate_threshold=0.80,
        default_override_rate_ceiling=0.10,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.03"),
        surfaces=["POST /api/v1/agents/contract-status"],
        spec_doc="docs/06-intelligence/06.11-claim-status-surfacing.md",
    ),
    "AGT-13": AgentSpec(
        agent_id="AGT-13",
        name="Sentiment Analysis",
        phase="3",
        description="Scores customer sentiment from transcripts + activities; trend per opportunity.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.02"),
        surfaces=["POST /api/v1/agents/sentiment"],
        spec_doc="docs/06-intelligence/06.13-sentiment-agent.md",
    ),
    "AGT-14": AgentSpec(
        agent_id="AGT-14",
        name="Shortfall-Against-Target Narrative",
        phase="3",
        description="Morning brief: where the target is at risk + recommended actions.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,
        default_acceptance_rate_threshold=0.80,
        default_override_rate_ceiling=0.10,
        default_min_sample_size=50,
        cost_ceiling_per_call_usd=Decimal("0.08"),
        surfaces=["POST /api/v1/agents/shortfall-brief"],
        spec_doc="docs/06-intelligence/06.14-shortfall-narrative.md",
    ),
    "AGT-15": AgentSpec(
        agent_id="AGT-15",
        name="Closed-Lost Pattern Brief (QBR)",
        phase="3",
        description="Pre-QBR brief grouping closed-lost themes by reason + competitor.",
        requires_hitl_by_default=False,
        default_confidence_threshold=0.0,
        default_acceptance_rate_threshold=0.80,
        default_override_rate_ceiling=0.10,
        default_min_sample_size=50,
        cost_ceiling_per_call_usd=Decimal("0.10"),
        surfaces=["POST /api/v1/agents/closed-lost-brief"],
        spec_doc="docs/06-intelligence/06.15-closed-lost-pattern-brief.md",
    ),
    "AGT-16": AgentSpec(
        agent_id="AGT-16",
        name="Transcript-to-Knowledge Capture",
        phase="2b",
        description="Tags the accounts, opportunities and decisions mentioned in a transcript, for a person to approve.",
        requires_hitl_by_default=True,
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.75,
        default_override_rate_ceiling=0.15,
        default_min_sample_size=200,
        cost_ceiling_per_call_usd=Decimal("0.08"),
        surfaces=["transcript_service.process",
                  "POST /api/v1/transcript-tags/{tag_id}/approve"],
        spec_doc="docs/06-intelligence/06.16-transcript-knowledge-agent.md",
        embedded_in_service="src/services/transcript_service.py",
    ),
    # ------------------------------------------------------------------
    # MISSION-004 — the Deal Coach (embedded service; live surfaces).
    # ------------------------------------------------------------------
    "AGT-COACH": AgentSpec(
        agent_id="AGT-COACH",
        name="Deal Coach",
        phase="5",
        # MISSION-004. Signals and risks are deterministic functions over
        # evidence rows (coach_rules); the LLM only narrates. L0 — insights
        # never mutate; resulting work flows through the Action Execution
        # Engine.
        description=(
            "Reviews each open deal for risk and suggests a next action, "
            "citing the evidence for both. Suggestions only — it never "
            "changes the deal."
        ),
        requires_hitl_by_default=False,  # insights never mutate
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.10"),
        surfaces=[
            "GET /api/v1/coach/opportunities/{opportunity_id}",
            "POST /api/v1/coach/opportunities/{opportunity_id}/assess",
            "GET /api/v1/coach/worries",
        ],
        spec_doc="docs/transformation/missions/MISSION-004.md",
        embedded_in_service="src/services/deal_coach_service.py",
        decision_id_prefixes=("deal_coach",),  # deal_coach.assess
    ),
    # ------------------------------------------------------------------
    # MISSION-006 — the Revenue Controller (embedded service; live surfaces).
    # ------------------------------------------------------------------
    "AGT-RC": AgentSpec(
        agent_id="AGT-RC",
        name="Revenue Controller",
        phase="5",
        # MISSION-006. Consumes the Revenue Domain's formulas and never
        # re-derives one; movement is explained from the RD §G.3 snapshot
        # cadence. L0 insights only.
        description=(
            "Reviews the whole book — pace against target, pipeline coverage, "
            "concentration — and explains what moved the number, with the "
            "evidence for each point. It never changes revenue, forecasts, "
            "targets or actuals."
        ),
        requires_hitl_by_default=False,  # reasoning never mutates
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.10"),
        surfaces=[
            "GET /api/v1/revenue-controller/review",
            "POST /api/v1/revenue-controller/review",
            "GET /api/v1/revenue-controller/movement",
        ],
        spec_doc="docs/transformation/missions/MISSION-006.md",
        embedded_in_service="src/services/revenue_controller_service.py",
        decision_id_prefixes=("revenue_controller",),  # revenue_controller.review
    ),
    # ------------------------------------------------------------------
    # ADR-009 — the Analyst: the researcher of the 2-agent model. Runs on
    # the governed AgentRuntime + the shared read-tool surface; read-only.
    # ------------------------------------------------------------------
    "AGT-RESEARCHER": AgentSpec(
        agent_id="AGT-RESEARCHER",
        name="Researcher",
        phase="5",
        description=(
            "Researches a company from public sources and files what it found "
            "with the source and the date beside every fact. It never writes to "
            "a record: using a finding is your decision."
        ),
        requires_hitl_by_default=False,  # research never mutates a record
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.50"),
        surfaces=[
            "POST /api/v1/research/brief/{kind}/{record_id}/check",
            "src.jobs.tasks.research_run",
            "src.jobs.tasks.research_watch_all_orgs",
        ],
        spec_doc="docs/superpowers/specs/2026-11-03-company-research-design.md",
        embedded_in_service="src/services/research_runner.py",
        decision_id_prefixes=("researcher",),
    ),
    "AGT-ANALYST": AgentSpec(
        agent_id="AGT-ANALYST",
        name="Analyst",
        phase="5",
        # ADR-009 — multi-step research on the AgentRuntime tool-use loop.
        # Composes the existing analysis services through the shared READ-ONLY
        # tool surface and never re-derives. L0: takes no actions.
        description=(
            "Researches a revenue question across the StaffMind over several steps "
            "and writes a report: a summary, what it found, and ranked "
            "recommendations, each citing its evidence. Read-only — it takes "
            "no action, and any recommendation is yours to decide on."
        ),
        requires_hitl_by_default=False,  # read-only research never mutates
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.20"),  # multi-step, wider budget
        surfaces=["POST /api/v1/analyst/analyze"],
        spec_doc="docs/transformation/adrs/ADR-009-agent-runtime-and-two-agent-model.md",
        embedded_in_service="src/services/analyst_service.py",
        kind="researcher",  # ADR-009: the read-only research agent on the runtime
    ),
    # ------------------------------------------------------------------
    # MVP-1 — proposal drafting. A real LLM action behind the Quote draft
    # flow (quote_service._generate, prompts in src/agents/skill_proposal.py)
    # that writes an AgentDecision per artefact — the document and the covering
    # email are drafted separately as of 2026-08-30, so there are two prompt
    # versions and two decision rows per draft.
    # The DRAFT needs no approval — the SEND (send_proposal)
    # is the governed, L1-forever act — so the decision is NOT_REQUIRED / L0.
    # Rostered so its runs/cost are attributed rather than orphaned.
    # ------------------------------------------------------------------
    "AGT-QUOTE": AgentSpec(
        agent_id="AGT-QUOTE",
        name="Proposal Narrative Drafting",
        phase="4",
        # MVP-1. Deterministic fallback if the LLM fails. L0 for the draft;
        # the send (send_proposal) is the governed, L1-forever act.
        description=(
            "Drafts the customer-facing wording for a proposal from the deal, "
            "its amount and its currency. The draft is saved to the proposal "
            "for you to edit; sending it to the customer always needs approval."
        ),
        requires_hitl_by_default=False,  # the draft is not the customer-visible act
        default_confidence_threshold=0.6,
        default_acceptance_rate_threshold=0.70,
        default_override_rate_ceiling=0.20,
        default_min_sample_size=100,
        cost_ceiling_per_call_usd=Decimal("0.05"),
        surfaces=["POST /api/v1/quotes"],
        spec_doc="docs/transformation/journeys/MVP-1.md",
        embedded_in_service="src/services/quote_service.py",
        decision_id_prefixes=("quote",),  # quote.draft_narrative
    ),
}


def get(agent_id: str) -> AgentSpec | None:
    return REGISTRY.get(agent_id)


def all_agent_ids() -> list[str]:
    return sorted(REGISTRY.keys())


def resolve_agent_id(decision_agent_id: str) -> str | None:
    """Map an AgentDecision.agent_id back to its rostered agent id.

    Base agents log under their own code (exact match). Embedded-service
    specialists log a dotted skill-run id ("deal_coach.assess") declared via
    `decision_id_prefixes` — attributed when the id equals the prefix or starts
    with "<prefix>.". Returns None for ids no agent claims (e.g. "platform",
    or an as-yet-unrostered skill) so callers can render them honestly rather
    than mis-attribute them.
    """
    if decision_agent_id in REGISTRY:
        return decision_agent_id
    for aid, spec in REGISTRY.items():
        for prefix in spec.decision_id_prefixes:
            if decision_agent_id == prefix or decision_agent_id.startswith(prefix + "."):
                return aid
    return None


def decision_id_match_set(agent_id: str) -> tuple[list[str], list[str]]:
    """For a rostered `agent_id`, return (exact_ids, like_prefixes) to match its
    AgentDecision rows: exact_ids compared with ==, like_prefixes with LIKE
    "<p>.%". Used by telemetry so an agent's dotted skill-runs are counted."""
    spec = REGISTRY.get(agent_id)
    exact = [agent_id]
    like: list[str] = []
    if spec:
        for p in spec.decision_id_prefixes:
            exact.append(p)          # a bare "scribe" / "ask_staffmind" row
            like.append(p)           # plus "scribe.<skill>"
    return exact, like
