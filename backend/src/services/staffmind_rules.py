
from __future__ import annotations

import re as _re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from datetime import datetime

from src.core.exceptions import Validation

from src.services import agent_query_rules as _q

from src.services.aggregation import DEFAULT_MAX_BUCKETS as _MAX_BUCKETS


def validate_citations(
    claimed: list[str], allowed: set[str]
) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    stripped: list[str] = []
    seen: set[str] = set()
    for c in claimed:
        if c in seen:
            continue
        seen.add(c)
        (kept if c in allowed else stripped).append(c)
    return kept, stripped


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
    cleaned = (text or "").strip().lower()
    if not cleaned:
        return False
    cleaned = cleaned.strip(" .!?,;:-" + "\u2014\u2013\u2019" + "'\"")
    if not cleaned:
        return False
    if cleaned in _OPENERS:
        return True
    parts = cleaned.split()
    if len(parts) <= 3 and parts[0] in _OPENERS:
        filler = {"there", "staffmind", "team", "again", "you", "so", "much"}
        if all(p in _OPENERS or p in filler for p in parts[1:]):
            return True
    return False


_CEILING_MARKERS = (
    "function invocation limit reached",
    "maximum iterations reached",
    "max iterations reached",
    "tool call limit reached",
)


def is_runtime_ceiling_text(text: str | None) -> bool:
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _CEILING_MARKERS)


def honest_empty_required(tool_results: dict[str, list[Any]]) -> bool:
    if not tool_results:
        return False
    return all(len(rows) == 0 for rows in tool_results.values())


_CITES_RE = _re.compile(r"<<<\s*CITES:\s*(.*?)>>>", _re.DOTALL | _re.IGNORECASE)
_NEXT_RE = _re.compile(r"<<<\s*NEXT:\s*(.*?)>>>", _re.DOTALL | _re.IGNORECASE)
_STRIP_RE = _re.compile(r"<<<\s*(?:CITES|NEXT):.*?>>>", _re.DOTALL | _re.IGNORECASE)
_STRIP_UNCLOSED_RE = _re.compile(r"<<<\s*(?:CITES|NEXT):[\s\S]*$", _re.IGNORECASE)


def parse_composed_answer(raw: str) -> tuple[str, list[str], str | None]:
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


def situation_line(
    *,
    local_now: datetime,
    tz_name: str,
    fiscal_year: int,
    quarter: int,
    fiscal_start_month: int,
    region: str | None = None,
) -> str:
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
    header = "ANCHORS: " + (
        ", ".join(f"{k}={v}" for k, v in sorted(anchors.items())) if anchors else "none"
    )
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


@dataclass(frozen=True)
class ToolSpec:

    name: str
    description: str
    args: tuple[str, ...]
    arg_schema: dict[str, dict] = field(default_factory=dict)
    required: tuple[str, ...] = ()


_TOOLS: dict[str, ToolSpec] = {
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


def build_intent_submission(
    action: str, args: dict[str, Any], *, on_behalf_of: str
) -> dict[str, Any]:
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
