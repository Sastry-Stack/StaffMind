"""Ask StaffMind — pure conversation rules (MISSION-003).

No DB, no LLM, no service imports. The conversation service applies these
every turn; nothing else may re-implement them.

Laws (004 §10):
  * A claim may cite only evidence the tools actually returned.
  * Evidence-came-back-empty forces the honest-empty answer.
  * Turn context is deterministic: anchors always present, whole messages
    only, newest first within a character budget.
  * Only registered tools resolve; only registered actions map to engine
    intents. Everything else fails closed.
"""

from __future__ import annotations

import re as _re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from datetime import datetime

from src.core.exceptions import Validation

# The composable tools' schemas are GENERATED from this table rather than
# hand-written here — the one change that makes "the prompt may not advertise a
# capability the executor lacks" structural instead of policed.
from src.services import agent_query_rules as _q

# The bucket ceiling the model is offered is the one the aggregator enforces.
from src.services.aggregation import DEFAULT_MAX_BUCKETS as _MAX_BUCKETS

# ── Citations ──────────────────────────────────────────────────────────────


def validate_citations(
    claimed: list[str], allowed: set[str]
) -> tuple[list[str], list[str]]:
    """Keep claimed citations that exist in the retrieved-evidence set
    (deduped, original order); return (kept, stripped). Stripped citations
    are surfaced in the tool trace — never silently hidden."""
    kept: list[str] = []
    stripped: list[str] = []
    seen: set[str] = set()
    for c in claimed:
        if c in seen:
            continue
        seen.add(c)
        (kept if c in allowed else stripped).append(c)
    return kept, stripped


#: Reply to a bare greeting. Short and inviting — the scope paragraph is a
#: REFUSAL, and answering "hello" with a refusal is the fastest way to teach
#: someone the assistant is useless (found in the 2026-07-27 live ladder).
GREETING_REPLY = (
    "Hello. I can see your pipeline, meetings and commitments — ask me "
    "something like *what should I focus on today?*, *which deals are at "
    "risk?*, or *draft a follow-up for TechCorp*. What do you need?"
)

_OPENERS = frozenset(
    {
        "hi", "hey", "hello", "yo", "hiya", "howdy", "greetings",
        "thanks", "thank you", "ta", "cheers", "ok", "okay", "cool",
        "good morning", "good afternoon", "good evening", "morning",
    }
)


def is_conversational_opener(text: str | None) -> bool:
    """True for a bare greeting or thanks — NOT for a greeting that carries a
    real question ("hi — which deals are at risk?"), which must be answered
    normally.
    """
    cleaned = (text or "").strip().lower()
    if not cleaned:
        return False
    # Strip trailing punctuation/decoration so "hello?" and "hi!!" still match.
    cleaned = cleaned.strip(" .!?,;:-" + "\u2014\u2013\u2019" + "'\"")
    if not cleaned:
        return False
    if cleaned in _OPENERS:
        return True
    # "hi staffmind", "hello there" — an opener plus a term of address only.
    parts = cleaned.split()
    if len(parts) <= 3 and parts[0] in _OPENERS:
        filler = {"there", "staffmind", "team", "again", "you", "so", "much"}
        if all(p in _OPENERS or p in filler for p in parts[1:]):
            return True
    return False


#: Text a model driver emits when it stops on its own ceiling rather than on
#: an answer. These are FRAMEWORK strings — showing one to a user is a leak,
#: not a reply (observed live: "Function invocation limit reached before a
#: final answer could be produced.").
_CEILING_MARKERS = (
    "function invocation limit reached",
    "maximum iterations reached",
    "max iterations reached",
    "tool call limit reached",
)


def is_runtime_ceiling_text(text: str | None) -> bool:
    """True when the 'answer' is really the runtime reporting a ceiling."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _CEILING_MARKERS)


def honest_empty_required(tool_results: dict[str, list[Any]]) -> bool:
    """True when tools ran and ALL came back empty — the answer must then be
    the honest 'no data' response, never a generated guess. A turn that ran
    no tools is conversational, not empty-evidence."""
    if not tool_results:
        return False
    return all(len(rows) == 0 for rows in tool_results.values())


# ── Composed-answer parsing ─────────────────────────────────────────────────

_CITES_RE = _re.compile(r"<<<\s*CITES:\s*(.*?)>>>", _re.DOTALL | _re.IGNORECASE)
_NEXT_RE = _re.compile(r"<<<\s*NEXT:\s*(.*?)>>>", _re.DOTALL | _re.IGNORECASE)
_STRIP_RE = _re.compile(r"<<<\s*(?:CITES|NEXT):.*?>>>", _re.DOTALL | _re.IGNORECASE)
# A trailing sentinel the model opened but never closed (``>>>`` missing).
_STRIP_UNCLOSED_RE = _re.compile(r"<<<\s*(?:CITES|NEXT):[\s\S]*$", _re.IGNORECASE)


def parse_composed_answer(raw: str) -> tuple[str, list[str], str | None]:
    """Pull the CITES/NEXT sentinels out of a composed answer and return
    ``(answer_markdown, claimed_cite_ids, suggested_next)``.

    Markdown-first (never JSON-wrapped) so multi-line tables can't corrupt
    the payload. This is the ONE parser both execution paths use — the
    pipeline compose step and the agent-runtime turn. Raises ValueError on
    an empty answer (callers fall back to the deterministic evidence render).
    """
    raw = raw or ""
    cites_m = _CITES_RE.search(raw)
    next_m = _NEXT_RE.search(raw)
    claimed = (
        [c.strip() for c in cites_m.group(1).replace("\n", " ").split(",") if c.strip()]
        if cites_m
        else []
    )
    suggested = (next_m.group(1).strip() if next_m else "") or None
    answer = _STRIP_RE.sub("", raw).strip()
    # Tolerate a trailing sentinel the model opened but never closed (a turn
    # truncated mid-marker) — never leak the raw ``<<<CITES:`` / ``<<<NEXT:``
    # control token into the visible answer.
    answer = _STRIP_UNCLOSED_RE.sub("", answer).strip()
    if not answer:
        raise ValueError("empty composition")
    return answer, claimed, suggested


def render_evidence_fallback(
    tool_results: dict[str, list[dict[str, Any]]],
    *,
    lead: str = (
        "I couldn't compose a narrative answer right now, so here is exactly "
        "what I found:"
    ),
    max_rows: int = 10,
) -> str:
    """Deterministic, citation-safe rendering when composition fails: show the
    evidence the tools actually returned, grouped by tool — never a fabrication.

    The ONE fallback both agents share (rule 12); the opening ``lead`` line is
    the only tone knob (Ask StaffMind vs the Analyst's ``## Findings``). Refusal /
    honest-absence rows carry no real data, so they render but add nothing
    misleading."""
    lines = [lead]
    for tool, rows in tool_results.items():
        if not rows:
            continue
        lines.append(f"\n**{tool.replace('_', ' ')}** ({len(rows)} item(s)):")
        for r in rows[:max_rows]:
            label = r.get("label") or r.get("title") or r.get("cite", "item")
            detail = r.get("detail") or ""
            lines.append(f"- {label}{': ' + str(detail)[:160] if detail else ''}")
    return "\n".join(lines)


# ── Turn context ───────────────────────────────────────────────────────────


def situation_line(
    *,
    local_now: datetime,
    tz_name: str,
    fiscal_year: int,
    quarter: int,
    fiscal_start_month: int,
    region: str | None = None,
) -> str:
    """Where and when the person asking is. Pure: the caller resolves it.

    Asked "what did we win this quarter?", StaffMind answered about Q2 2025 -- in
    September 2026. Nothing was broken: the model had never been told the date,
    so it picked one, and a plausible wrong date produces a plausible wrong
    answer with real citations attached.

    Three things ride in this line, and each is load-bearing:

    * The LOCAL date and time, not UTC. "Today" and "overdue" turn on the
      user's calendar day; at 9pm in Chennai the UTC day is still yesterday.
    * The FISCAL position, because the business quarter is not the calendar
      one (rule 5). An org whose year starts in April is in Q2 during
      September, and a model left to infer that is wrong three months in four.
    * The REGION, because "our pipeline" reads differently to someone who
      works one territory than to someone who sees them all.
    """
    where = f" Region: {region}." if region else ""
    return (
        f"NOW: {local_now:%Y-%m-%d %H:%M} ({local_now:%A}) in {tz_name}. "
        f"Fiscal year {fiscal_year}, currently Q{quarter} "
        f"(this org's fiscal year starts in month {fiscal_start_month})."
        f"{where} "
        "Resolve every relative period -- this quarter, last month, recently, "
        "year to date, overdue -- against THIS date and THIS fiscal calendar. "
        "Never guess a year."
    )


def assemble_turn_context(
    messages: list[dict[str, str]],
    *,
    anchors: dict[str, str],
    max_chars: int,
    situation: str | None = None,
) -> str:
    """Deterministic context assembly: the situation and anchors headers are
    always included; then whole messages newest-first until the budget is
    spent, rendered oldest-first for natural reading."""
    header = "ANCHORS: " + (
        ", ".join(f"{k}={v}" for k, v in sorted(anchors.items())) if anchors else "none"
    )
    # The situation leads and is NEVER trimmed: it is among the cheapest lines
    # in the context and the only one whose absence silently changes an answer
    # without making it look wrong.
    if situation:
        header = f"{situation}\n{header}"
    budget = max_chars - len(header)
    picked: list[str] = []
    for m in reversed(messages):
        line = f"{m['role']}: {m['content']}"
        if len(line) > budget:
            break
        picked.append(line)
        budget -= len(line)
    return "\n".join([header, *reversed(picked)])


# ── Tool registry ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolSpec:
    """A tool as the model is told about it.

    `args` is the flat, all-optional vocabulary the first fourteen tools were
    written against, and it stays exactly as it was. `arg_schema` and `required`
    are the escape hatch for tools whose arguments are not bare scalars.

    Why they were needed: the generated JSON schema could only ever emit
    `{"type": "<scalar>"}` per argument, from a table keyed by the ARGUMENT NAME
    across every tool. A structured argument — filters, a list of stages, a
    grouping — had no way to be described, and worse, a dict handed to an
    argument the table believed was an int was silently DROPPED before the tool
    ever saw it. Anything that cannot be said in the schema ends up said in
    English in `description`, where nothing validates it and the model is left
    to guess (`revenue_review` already smuggles `movement='true'` that way).
    """

    name: str
    description: str
    args: tuple[str, ...]  # accepted arg names (all optional unless noted)
    #: Per-argument JSON Schema fragments, emitted verbatim. Overrides the
    #: name-keyed scalar default for that argument only.
    arg_schema: dict[str, dict] = field(default_factory=dict)
    #: Arguments the model MUST supply. The runtime validates these before the
    #: handler runs; previously every argument was optional to the validator
    #: even when the description said "(required)".
    required: tuple[str, ...] = ()


_TOOLS: dict[str, ToolSpec] = {
    # ── The composable pair ────────────────────────────────────────────────
    #
    # These two answer the questions that have no canned shape. Their schemas
    # are GENERATED from `agent_query_rules`, the same table the executor
    # coerces arguments with — so what the model is told it may ask for and
    # what the service will actually accept are one definition, not two that a
    # test has to keep in step. They are deliberately listed FIRST: a model
    # reading this catalogue top-down should meet the general instrument before
    # the ten special-purpose ones.
    "find_records": ToolSpec(
        "find_records",
        "List the DEALS or LEADS matching a described query — any combination "
        "of filters, sorted, one citable row per record. Use this whenever the "
        "question is about a SET rather than one record: 'open deals over "
        "$250k closing this quarter', 'leads from the webinar channel that are "
        "still new'. The true matching total is reported alongside the page, so "
        "a page is never mistaken for the whole. An empty result is an empty "
        "result — say so; it never means the question was out of scope.",
        ("entity", "filters", "sort", "order", "limit"),
        arg_schema={
            "entity": _q.entity_property(),
            "filters": _q.composable_filters_schema(),
            "sort": _q.sort_property(),
            "order": {
                "type": "string",
                "enum": ["asc", "desc"],
                "description": "Sort direction. Defaults to desc.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": _q.MAX_RECORDS,
                "description": (
                    f"How many records to return, at most {_q.MAX_RECORDS}. "
                    "Defaults to 20. To describe a large set, summarize it "
                    "rather than raising this."
                ),
            },
        },
        required=("entity",),
    ),
    "summarize_records": ToolSpec(
        "summarize_records",
        "Break DEALS or LEADS down by any dimension — count and value per "
        "group, computed IN THE DATABASE over every matching row, never over a "
        "sample. Use this for 'how much', 'how many', and every 'by account / "
        "by stage / by owner / by month' question, including breakdowns by "
        "ACCOUNT and REGION. Money is reported per currency and never added "
        "across currencies. The grand total always covers every group, even "
        "when the rows are capped.",
        ("entity", "group_by", "filters", "max_buckets"),
        arg_schema={
            "entity": _q.entity_property(),
            "group_by": _q.group_by_property(),
            "filters": _q.composable_filters_schema(),
            "max_buckets": {
                "type": "integer",
                "minimum": 1,
                "maximum": _MAX_BUCKETS,
                "description": (
                    "How many groups to print, largest first. The totals cover "
                    "every group regardless."
                ),
            },
        },
        required=("entity",),
    ),
    "leads_query": ToolSpec(
        "leads_query",
        "Answer LEAD (top-of-funnel) questions: how many leads, open vs "
        "converted, by lifecycle status (new/engaged/qualified/converted/"
        "disqualified), by MQL/SQL qualification, conversion count, recency "
        "(created today / last 7 / 30 / 90 days), and by source. Reps get "
        "their OWN leads; leadership gets the team's. Args: question.",
        ("question",),
    ),
    "meeting_recap": ToolSpec(
        "meeting_recap",
        "Meeting memory: persisted summaries + extracted commitments for an "
        "opportunity (or the user's recent meetings). Args: opportunity_id.",
        ("opportunity_id",),
    ),
    "what_changed": ToolSpec(
        "what_changed",
        "Since-you-left digest: notifications, executed AI work, recent stage "
        "moves — scoped to the asking user. Args: hours.",
        ("hours",),
    ),
    "my_focus": ToolSpec(
        "my_focus",
        "What deserves attention / what to follow up on now: pending approvals "
        "(incl. follow-up emails awaiting your sign-off), due/overdue tasks, "
        "stale open deals. Use for 'what should I focus on / follow up on'. "
        "No args.",
        (),
    ),
    "opportunity_lookup": ToolSpec(
        "opportunity_lookup",
        "Find an opportunity by name fragment (scoped); sets the conversation "
        "anchor. Args: name (required).",
        ("name",),
    ),
    "opportunity_memory": ToolSpec(
        "opportunity_memory",
        "Everything the Opportunity has learned: meeting summaries, knowledge "
        "tags (decisions/lessons), deal notes, competitor intel, and the Deal "
        "Coach's read — the deal's permanent memory. Args: opportunity_id "
        "(defaults to the anchor).",
        ("opportunity_id",),
    ),
    "deal_assessment": ToolSpec(
        "deal_assessment",
        "The Deal Coach's judgment: evidence-cited risks, coaching, and the "
        "director's read for ONE named deal (args: opportunity_id), or the "
        "worry ranking across ALL the user's open deals when no id is "
        "given. Omitting the id always means the whole book, never the "
        "deal last discussed.",
        ("opportunity_id",),
    ),
    "revenue_briefing": ToolSpec(
        "revenue_briefing",
        "The CRO's morning briefing (leadership): executive summary, revenue "
        "health, top risks/opportunities, forecast intelligence, and ranked "
        "executive recommendations — evidence-backed. Args: fiscal_year.",
        ("fiscal_year",),
    ),
    "revenue_memory": ToolSpec(
        "revenue_memory",
        "Revenue memory (leadership): the history of executive revenue reviews "
        "— past narratives, insight trends, and how the picture has changed. "
        "Args: fiscal_year, limit.",
        ("fiscal_year", "limit"),
    ),
    "operations_review": ToolSpec(
        "operations_review",
        "The autonomous operations memory (leadership): what the AI "
        "organization found and escalated in its latest overnight cycle, and "
        "how the business has changed across recent cycles — answers 'what "
        "changed this week?', 'why is revenue improving?', 'which risks are "
        "becoming trends?'. Args: limit.",
        ("limit",),
    ),
    "customer_workspace": ToolSpec(
        "customer_workspace",
        "Everything about one active customer: contract status, onboarding, "
        "the explained health score, renewal readiness (never a probability), "
        "expansion signals, open commitments, risks, memory, and the next best "
        "action — the customer's operating system. Args: account_id (or name to "
        "look one up).",
        ("account_id", "name"),
    ),
    "customer_briefing": ToolSpec(
        "customer_briefing",
        "The executive customer briefing (leadership): customers needing "
        "attention, renewals in-window/at-risk, and open expansion across the "
        "book — evidence-backed. No args.",
        (),
    ),
    "revenue_review": ToolSpec(
        "revenue_review",
        "The Revenue Controller's judgment on the whole book: pace vs plan, "
        "coverage, concentration, commit health — the CRO's read with "
        "evidence (args: none), or movement='true' for what changed between "
        "the last two snapshots (won delta, entered/left/resized pipeline).",
        ("movement", "fiscal_year"),
    ),
}


def resolve_tool(name: str) -> ToolSpec:
    spec = _TOOLS.get(name)
    if spec is None:
        raise Validation(f"Unknown tool: {name!r}.")
    return spec


def tool_catalog_for_prompt() -> str:
    return "\n".join(f"- {t.name}: {t.description}" for t in _TOOLS.values())


# ── Action → engine intent mapping ─────────────────────────────────────────


def build_intent_submission(
    action: str, args: dict[str, Any], *, on_behalf_of: str
) -> dict[str, Any]:
    """Map a conversational action to an Action Execution Engine submission.
    Fail closed on unknown actions or missing/blank required args. The engine
    re-validates everything (defense in depth); this mapping only shapes."""
    if action == "create_task":
        title = str(args.get("title", "")).strip()
        opp = args.get("opportunity_id")
        if not title or not opp:
            raise Validation("create_task requires a non-blank title and opportunity_id.")
        return {
            "intent_type": "create_task",
            "subject_type": "opportunities",
            "subject_id": str(opp),
            "payload": {
                "entity_type": "opportunities",
                "entity_id": str(opp),
                "title": title,
                "owner_user_id": args.get("owner_user_id") or on_behalf_of,
                "due_date": args.get("due_date"),
            },
        }
    if action == "send_follow_up":
        required = ("opportunity_id", "to_contact_id", "subject", "body_markdown")
        missing = [k for k in required if not str(args.get(k, "")).strip()]
        if missing:
            raise Validation(f"send_follow_up missing required args: {missing}.")
        return {
            "intent_type": "send_follow_up_email",
            "subject_type": "opportunities",
            "subject_id": str(args["opportunity_id"]),
            "payload": {
                "opportunity_id": str(args["opportunity_id"]),
                "to_contact_id": str(args["to_contact_id"]),
                "subject": str(args["subject"]),
                "body_markdown": str(args["body_markdown"]),
                "citations": list(args.get("citations") or []),
            },
        }
    raise Validation(f"Unknown action: {action!r}.")
