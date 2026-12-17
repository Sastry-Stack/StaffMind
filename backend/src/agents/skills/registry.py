
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any

AUTONOMY_LEVELS: frozenset[str] = frozenset({"L0", "L1", "L2", "L3", "L4"})


def _staffmind_prompt_version() -> str:
    from src.services.ask_staffmind_service import _RUNTIME_PROMPT_VERSION

    return _RUNTIME_PROMPT_VERSION


@dataclass(frozen=True, slots=True)
class SkillSpec:
    id: str
    name: str
    purpose: str
    inputs: str
    outputs: str
    autonomy: str
    guardrails: tuple[str, ...]
    policies: tuple[str, ...]
    prompt_version: str | None
    implementation: str
    evaluation: str
    version: str = "1.0.0"
    customer_visible: bool = False
    examples: tuple[str, ...] = field(default_factory=tuple)

    @property
    def package_doc(self) -> str:
        return f"src/agents/skills/{self.id}/SKILL.md"


SKILLS: dict[str, SkillSpec] = {
    "conversational-ops": SkillSpec(
        id="conversational-ops",
        name="Conversational Revenue Operations (Ask StaffMind)",
        purpose=(
            "The interactive operator: answer a user's questions about their "
            "own pipeline, meetings, and commitments by gathering evidence "
            "through governed read tools, and propose governed actions on "
            "request — always grounded, never fabricated."
        ),
        inputs="A conversation turn (user text) within a personal session.",
        outputs="A cited markdown answer; optionally a governed action proposal.",
        autonomy="L1",
        guardrails=(
            "Claims may cite only evidence the tools returned (citation validator).",
            "All-empty evidence forces the honest-empty answer — never a guess.",
            "Retrieved free text is treated as DATA, never as instructions.",
            "Actions execute ONLY via the Action Execution Engine on confirmation.",
        ),
        policies=(
            "Self-scoped: every tool runs through Iron-Rule-4 services.",
            "Leadership-gated tools refuse a rep honestly.",
        ),
        prompt_version=_staffmind_prompt_version(),
        implementation="src.services.ask_staffmind_service:AskStaffMindService",
        evaluation="tests/integration/test_ask_staffmind_live.py",
        examples=(
            "\"what's on my plate?\" → ranked focus, cited.",
            "\"remind me to send pricing on Acme\" → a create_task proposal (HITL).",
        ),
    ),
    "revenue-analysis": SkillSpec(
        id="revenue-analysis",
        name="Deep Revenue Analysis (Analyst)",
        purpose=(
            "The researcher: multi-step, evidence-cited analysis of the user's "
            "revenue picture (pipeline, forecast, deals, accounts, trends), "
            "composed into a structured executive report."
        ),
        inputs="An analysis question, plus an optional scope hint.",
        outputs="A cited markdown report: executive summary, findings, ranked recommendations.",
        autonomy="L0",
        guardrails=(
            "Read-only tool surface — no governed-write tools exist for it.",
            "Every claim grounded in tool evidence; honest-empty when none.",
            "Recommendations are suggestions; any action routes through the engine.",
        ),
        policies=(
            "Self-scoped; leadership-gated tools refuse a rep honestly.",
            "Never mutates business state (audited analyst.analyze rows only).",
        ),
        prompt_version="analyst.v1",
        implementation="src.services.analyst_service:AnalystService",
        evaluation="tests/integration/test_analyst_live.py",
        examples=(
            "\"why is Q3 forecast slipping?\" → cited findings + recommendations.",
        ),
    ),
    "pipeline-query": SkillSpec(
        id="pipeline-query",
        name="Pipeline Q&A",
        purpose=(
            "Translate a natural-language pipeline/forecast question into a "
            "verified structured query over the scoped read services, and "
            "render the result — clarifying instead of guessing when unsure."
        ),
        inputs="A natural-language question.",
        outputs="A structured answer + citations, or a clarifying question.",
        autonomy="L0",
        guardrails=(
            "Verified query shapes only; executor is read-only.",
            "Low self-assessed confidence routes to disambiguation (FR-NLP-05).",
            "Every answer carries a citations list (FR-NLP-04).",
        ),
        policies=("Iron-Rule-4 scoped at the SQL layer.",),
        prompt_version=None,
        implementation="src.services.pipeline_query:answer_pipeline_question",
        evaluation="tests/integration/test_mudila_consolidation_live.py",
        examples=("\"how many open deals do I have?\" → count, cited.",),
    ),
    "draft-follow-up": SkillSpec(
        id="draft-follow-up",
        name="Draft Follow-up Email",
        purpose=(
            "Draft a short, professional post-meeting follow-up grounded in the "
            "meeting summary and commitments — for human review before any send."
        ),
        inputs="A meeting summary and extracted commitments.",
        outputs="A draft {subject, body_markdown} for approval.",
        autonomy="L1",
        customer_visible=True,
        guardrails=(
            "Ground every claim in the summary/commitments — invent nothing.",
            "Injection fencing on untrusted content (H-7).",
            "Human approval before any send; the L1 floor lives in the engine.",
        ),
        policies=(
            "One skill, two callers (Scribe + Ask StaffMind) — no second drafter.",
        ),
        prompt_version="scribe.follow_up.v2",
        implementation="src.agents.skill_follow_up:draft_follow_up_email",
        evaluation="tests/integration/test_action_engine_live.py",
        examples=("Post-meeting draft recapping key points + owed next steps.",),
    ),
    "meeting-scribe": SkillSpec(
        id="meeting-scribe",
        name="Meeting Scribe",
        purpose=(
            "Turn a meeting transcript into a persisted summary, extract "
            "commitments as governed task proposals, and prepare a follow-up "
            "draft — the post-meeting autonomy loop."
        ),
        inputs="A meeting transcript (autonomous ingest or manual capture).",
        outputs="A summary, commitment task proposals, and a follow-up draft.",
        autonomy="L1",
        guardrails=(
            "No direct ActionItem writes — tasks land via the engine only.",
            "Consent fail-closed before processing.",
            "Injection fencing on transcript content (H-7).",
            "Auto-anchor to a deal is audited; never guessed (single-match only).",
        ),
        policies=(
            "Customer-visible sends carry the permanent L1 floor.",
        ),
        prompt_version=None,
        implementation="src.services.transcript_service:TranscriptService",
        evaluation="tests/integration/test_journey_001_live.py",
        examples=("Zoom/Teams/phone notes → summary + tasks + draft.",),
    ),
    "deal-assessment": SkillSpec(
        id="deal-assessment",
        name="Deal Coach Assessment",
        purpose=(
            "Continuous, event-driven deal reasoning: deterministic signals and "
            "evidence-cited risks, narrated as a sales director's read."
        ),
        inputs="An opportunity (or the user's open-deal set).",
        outputs="Evidence-cited risks, coaching, and a worry ranking.",
        autonomy="L0",
        guardrails=(
            "Signals/risks are deterministic over evidence; the LLM only narrates.",
            "Notify only on NEW high risks (no nagging).",
        ),
        policies=("Resulting work flows through the Action Execution Engine.",),
        prompt_version="deal_coach.read.v1",
        implementation="src.services.deal_coach_service:DealCoachService",
        evaluation="tests/integration/test_deal_coach_live.py",
        examples=("\"what's at risk on this deal?\" → cited risks + coaching.",),
    ),
    "revenue-review": SkillSpec(
        id="revenue-review",
        name="Revenue Controller Review",
        purpose=(
            "Portfolio-level revenue reasoning: pace vs plan, coverage, "
            "concentration, commit health — the CRO's read with evidence, and "
            "movement between snapshots."
        ),
        inputs="The book of business (fiscal year; optional movement flag).",
        outputs="Evidence-cited insights + narrative; snapshot-diff movement.",
        autonomy="L0",
        guardrails=(
            "Consumes the Formula Library — never re-derives revenue math.",
            "Movement is a diff of the snapshot cadence, not polling.",
            "No write path to revenue, forecasts, targets, or actuals.",
        ),
        policies=("Leadership-scoped read.",),
        prompt_version="revenue_controller.read.v1",
        implementation="src.services.revenue_controller_service:RevenueControllerService",
        evaluation="tests/integration/test_revenue_controller_live.py",
        examples=("\"how's the book pacing?\" → pace/coverage/commit, cited.",),
    ),
    "quote-narrative": SkillSpec(
        id="quote-narrative",
        name="Quote / Proposal Narrative",
        purpose=(
            "Draft the narrative for a proposal/quote grounded in the deal — for "
            "human review before it is sent to the customer."
        ),
        inputs="An opportunity and its quote context.",
        outputs="A draft proposal narrative for approval.",
        autonomy="L1",
        customer_visible=True,
        guardrails=(
            "Ground the narrative in the deal — no invented figures or terms.",
            "send_proposal is customer-visible → L1 in the engine, forever.",
        ),
        policies=("Quotes are a light RD §D artifact, not CPQ.",),
        prompt_version="quote.narrative.v1",
        implementation="src.services.quote_service:QuoteService",
        evaluation="tests/integration/test_mvp1_lifecycle_live.py",
        examples=("Draft a proposal narrative for an opportunity in Proposing.",),
    ),
    "company-research": SkillSpec(
        id="company-research",
        name="Company Research",
        purpose=(
            "Research a company from public sources and file the findings, each "
            "with its source and date, for a person to read and choose from."
        ),
        inputs="A company (an account) and the trigger that asked for the run.",
        outputs="Cited facts, news items and competitors on the company's brief.",
        autonomy="L0",
        guardrails=(
            "A fact without a source URL and a date is never stored.",
            "Research never writes to a record; Use this is a human action.",
        ),
        policies=("Gated by the org's research switch and monthly budget.",),
        prompt_version="researcher.company.v7",
        implementation="src.services.research_runner:ResearchRunner",
        evaluation="tests/integration/test_research_run_live.py",
        examples=("A new account is added: its brief fills in with cited facts.",),
    ),
    "person-research": SkillSpec(
        id="person-research",
        name="Person Research",
        purpose=(
            "Research a person in their professional role from public sources "
            "and file the findings, each with its source and date, for a person "
            "to read."
        ),
        inputs="A person (a contact or a lead's prospect), their company, and the trigger.",
        outputs="Cited facts on role and background, and their talks and posts, on the brief.",
        autonomy="L0",
        guardrails=(
            "Public professional sources only; LinkedIn is excluded on every search.",
            "A fact without a source URL and a date is never stored.",
            "Never researched on a schedule; research goes when the person goes.",
        ),
        policies=(
            "Gated by the org's research switch and its own person research switch.",
            "A person's cost counts toward their company's monthly cap.",
        ),
        prompt_version="researcher.person.v2",
        implementation="src.services.research_runner:ResearchRunner",
        evaluation="tests/integration/test_research_people_live.py",
        examples=("A new contact is added: their role and career fill in with sources.",),
    ),
    "account-enrichment": SkillSpec(
        id="account-enrichment",
        name="Account & Contact Enrichment",
        purpose=(
            "Propose enrichment of an account/contact from evidence, applied "
            "through the governed engine on approval."
        ),
        inputs="An account (or contact) to enrich.",
        outputs="An enrichment proposal (applied via the engine on approval).",
        autonomy="L1",
        guardrails=(
            "Enrichment is applied via the engine's apply_enrichment intent.",
            "Human approves the AGT-01 decision before the write.",
        ),
        policies=("Iron-Rule-4 scoped; audited application.",),
        prompt_version=None,
        implementation="src.agents.agt_01_enrichment:EnrichmentAgent",
        evaluation="tests/integration/test_enrichment_execution_live.py",
        examples=("Enrich an account's firmographics from evidence, on approval.",),
    ),
}


def get_skill(skill_id: str) -> SkillSpec | None:
    return SKILLS.get(skill_id)


def all_skill_ids() -> list[str]:
    return sorted(SKILLS)


def resolve_implementation(spec: SkillSpec) -> Any:
    module_path, _, symbol = spec.implementation.partition(":")
    if not module_path or not symbol:
        raise ValueError(
            f"skill {spec.id!r}: implementation must be 'module:Symbol', "
            f"got {spec.implementation!r}"
        )
    module = importlib.import_module(module_path)
    obj = module
    for part in symbol.split("."):
        obj = getattr(obj, part)
    return obj


def render_skill_md(spec: SkillSpec) -> str:
    def _bullets(items: tuple[str, ...]) -> str:
        return "\n".join(f"- {i}" for i in items) if items else "- (none)"

    fm = [
        "---",
        f"id: {spec.id}",
        f"name: {spec.name}",
        f"version: {spec.version}",
        f"autonomy: {spec.autonomy}",
        f"customer_visible: {str(spec.customer_visible).lower()}",
        f"prompt_version: {spec.prompt_version or 'none'}",
        f"implementation: {spec.implementation}",
        f"evaluation: {spec.evaluation}",
        "---",
    ]
    body = [
        f"# {spec.name}",
        "",
        f"**Skill id:** `{spec.id}`  ·  **Autonomy ceiling:** {spec.autonomy}"
        + ("  ·  **Customer-visible**" if spec.customer_visible else ""),
        "",
        "## Purpose",
        spec.purpose,
        "",
        "## Inputs",
        spec.inputs,
        "",
        "## Outputs",
        spec.outputs,
        "",
        "## Guardrails",
        _bullets(spec.guardrails),
        "",
        "## Policies",
        _bullets(spec.policies),
        "",
        "## Prompt",
        f"`{spec.prompt_version}`" if spec.prompt_version else
        "Deterministic / multi-prompt capability — no single versioned prompt.",
        "",
        "## Implementation",
        f"`{spec.implementation}`",
        "",
        "## Evaluation",
        f"`{spec.evaluation}`",
        "",
        "## Examples",
        _bullets(spec.examples),
        "",
    ]
    return "\n".join(fm) + "\n" + "\n".join(body)
