"""Pure export rules — column catalogues, row shaping, attainment filtering.

FR-R-11 (CSV/Excel export of any list view) + FR-B-04 (export the columns the
list actually shows). No I/O, no session, no actor: every function here is a
deterministic transform over rows that a router already gathered through the
scope-aware list path. Unit-testable without a database.

Why the catalogue lives server-side
-----------------------------------
The grid's column keys are DISPLAY keys ('tcv', 'created', 'opps') and its
`cell` renderers return React nodes — neither is exportable. The server
therefore owns the authoritative field/label catalogue per dataset, and the
client sends the *field names* of the columns it currently shows. Unknown keys
are ignored (a client can never widen its own scope by naming a field), and an
empty/absent selection falls back to the dataset's default column set.

Revenue attainment
------------------
`filter_attainment_rows` mirrors the Revenue Attainment table's own filter /
sort / top-N controls so an export matches what is on screen. It computes NO
revenue: per-row attainment comes from `revenue_formulas.attainment` (RD §I —
the only home for a revenue formula), and every money figure is passed through
verbatim from the cockpit payload.
"""

from __future__ import annotations

import re

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, NamedTuple

from src.services.revenue_formulas import attainment


class ExportColumn(NamedTuple):
    """One exportable column: the response field, and its human header."""

    field: str
    label: str


def _c(field: str, label: str) -> ExportColumn:
    return ExportColumn(field, label)


#: Canonical export columns per dataset, in default order.
#:
#: Field names are the entity's *response schema* fields (what the list route
#: already returns to the grid), so an export can never drift from the list —
#: both are fed by the same router function. Names, not UUIDs, wherever the
#: response carries a resolved display field.
#: Argument names that identify what an agent run was about. Mirrors
#: `AgentBase._SUBJECT_KEYS` — see `run_summary_label` for why a second copy
#: exists and what keeps them honest.
_RUN_SUBJECT_KEYS: tuple[tuple[str, str], ...] = (
    ("lead_id", "lead"),
    ("opportunity_id", "opportunity"),
    ("account_id", "account"),
    ("contact_id", "contact"),
    ("transcript_id", "transcript"),
    ("quote_id", "proposal"),
    ("linked_entity_id", "record"),
)


#: The writer's own generic phrase, e.g. "lead c1528c1d". Recognised so the read
#: path knows it may replace it with the record's NAME — and knows to leave a
#: real sentence from a specific service ("assessment of Acme renewal") alone.
_GENERIC_SUMMARY = re.compile(
    r"^(?:" + "|".join(label for _, label in _RUN_SUBJECT_KEYS) + r")\s+[0-9a-f-]{4,}$",
    re.I,
)


def run_summary_label(
    raw: str | None,
    *,
    entity_type: str | None = None,
    entity_name: str | None = None,
) -> str:
    """`input_summary` as words a reader can act on.

    Three inputs end up in this column, and only one of them is any good:

    1. A sentence written by a specific service ("assessment of Acme renewal",
       "FY2026 revenue review"). Returned untouched — it already names the record.
    2. A JSON payload. `AgentBase._summarise_input` used to be
       `json.dumps(kwargs)` and no subclass overrode it, so historical rows read
       `{"lead_id": "c1528c1d-…", "linked_entity_id": "c1528c1d-…"}` on screen.
    3. The writer's current generic phrase, "lead c1528c1d". Better than JSON and
       still not useful: nobody knows which lead that is.

    For 2 and 3, the record's NAME is substituted when the caller has resolved
    one — which is why this takes `entity_name` rather than doing a lookup: the
    read path resolves a whole page's ids in a handful of batched queries
    (`_resolve_entity_names`), never one query per row.

    Falls back to the type alone ("lead") rather than printing an id, because an
    id the reader cannot map to a name is no more useful than the JSON it
    replaced.
    """
    text = (raw or "").strip()
    label = (entity_type or "").rstrip("s").replace("_", " ") or None

    def named() -> str | None:
        if entity_name and label:
            return f"{label} {entity_name}"
        if entity_name:
            return entity_name
        return None

    # 1 — a real sentence from a service that knew what it was doing.
    if text and not text.startswith(("{", "[")) and not _GENERIC_SUMMARY.match(text):
        return text

    # 3 — the generic phrase; upgrade it to a name when we have one.
    if _GENERIC_SUMMARY.match(text):
        return named() or (label or text)

    # 2 — legacy JSON.
    if not text:
        return named() or ""
    try:
        import json

        data = json.loads(text)
    except ValueError:
        return named() or "input not recorded in a readable form"
    if not isinstance(data, dict):
        return named() or "input not recorded in a readable form"
    from_name = named()
    if from_name:
        return from_name
    for key, key_label in _RUN_SUBJECT_KEYS:
        if data.get(key):
            # No id: it tells the reader nothing they can use.
            return key_label
    linked = data.get("linked_entity_type")
    if linked:
        return str(linked).rstrip("s").replace("_", " ")
    return "no input recorded"


#: Approval status → the words a reader sees. A file has to be readable, so the
#: label cannot live only in the frontend: `hitl_status` in a spreadsheet cell
#: would be "not_required", which is the snake_case leak this project already
#: removed from the audit export.
#:
#: The frontend keeps its own copy in `pages/agent-ops/shared.tsx::HITL_META`
#: because it also carries a colour per state. Two lists in two languages drift
#: — `tests/test_agent_activity_label_parity.py` fails the build the moment they
#: disagree, the same guard the region currency lists have.
#:
#: "not_required" is "No approval", never "Autonomous": the run needed no gate
#: because its output was read-only, which is not the same as an agent choosing
#: to act on its own.
HITL_STATUS_LABELS: dict[str, str] = {
    "not_required": "No approval",
    "pending": "Needs review",
    "approved": "Approved",
    "overridden": "Overridden",
    "rejected": "Rejected",
}


def hitl_status_label(status: str | None) -> str:
    """Never the raw value: an unknown state reads as itself humanised rather
    than as an enum member."""
    if not status:
        return ""
    return HITL_STATUS_LABELS.get(status) or status.replace("_", " ").capitalize()


ENTITY_COLUMNS: dict[str, list[ExportColumn]] = {
    # Audit history (2026-08-26). Rows are FLATTENED one-per-field-change, not
    # one-per-audit-row: an audit row can carry several diffs, and a joined cell
    # ("value: a -> b; currency: c -> d") cannot be filtered, sorted or pivoted
    # in Excel — which is the only reason to take a file rather than read the
    # page. A lifecycle event with no diffs still gets exactly one row so it is
    # not silently dropped from the trail.
    # Agent Ops "Activity" — one row per agent run, in the order the feed shows
    # them. Deliberately no confidence column: the score is three uncalibrated
    # constants and is shown nowhere (H-3 / F-15), so it must not leak into a
    # spreadsheet where it would look like a measurement.
    "agent-activity": [
        _c("created_at", "When"),
        _c("agent_name", "Agent"),
        _c("input_summary", "What ran"),
        _c("hitl_status_label", "Approval"),
        _c("triggered_by", "Triggered by"),
        _c("latency_ms", "Duration (ms)"),
        _c("llm_provider", "Provider"),
        _c("model_name", "Model"),
        _c("llm_cost_usd", "Model cost (USD)"),
        _c("linked_entity_type", "Linked to"),
    ],
    "audit": [
        _c("ts", "When"),
        _c("actor_name", "Changed by"),
        _c("action_label", "What changed"),
        _c("category", "Kind"),
        _c("entity_type", "Record type"),
        _c("entity_label", "Record"),
        _c("field_label", "Field"),
        _c("previous", "Previous value"),
        _c("current", "New value"),
    ],
    "accounts": [
        _c("name", "Account"),
        _c("region_name", "Region"),
        _c("industry", "Industry"),
        _c("account_status", "Status"),
        _c("country", "Country"),
        _c("domain", "Domain"),
        _c("website", "Website"),
        _c("phone", "Phone"),
        _c("revenue_band", "Revenue Band"),
        # The NUMBER behind the band. It became exportable when the grid gained
        # a Revenue column to hang the revenue_min/revenue_max filter off --
        # a filter on a value the file cannot carry would export rows the user
        # could not check.
        _c("public_revenue_usd", "Revenue (USD)"),
        _c("employee_count", "Employees"),
        _c("parent_account_name", "Parent Account"),
        _c("primary_contact_name", "Primary Contact"),
        _c("contacts_count", "Contacts"),
        _c("open_opportunities", "Open Opps"),
        _c("total_open_tcv", "Open TCV"),
        _c("last_activity_at", "Last Activity"),
        _c("created_at", "Created"),
    ],
    "contacts": [
        _c("first_name", "First Name"),
        _c("last_name", "Last Name"),
        _c("email", "Email"),
        _c("phone", "Phone"),
        _c("title", "Title"),
        _c("account_name", "Account"),
        _c("owner_name", "Owner"),
        _c("is_primary", "Primary"),
        _c("is_decision_maker", "Decision Maker"),
        _c("is_influencer", "Influencer"),
        _c("lifecycle_stage", "Lifecycle Stage"),
        _c("latest_lead_status_label", "Latest Lead Status"),
        _c("preferred_channel", "Preferred Channel"),
        _c("linkedin_url", "LinkedIn"),
        _c("last_activity_at", "Last Activity"),
        _c("created_at", "Created"),
    ],
    #: Staffing requirements (0104). Field names are `_req_rows` keys, so this
    #: cannot drift from the grid — both are fed by the same router function.
    #:
    #: The per-unit money columns (bill rate, profit per hour, margin) are
    #: NULL on a multi-role requirement by design: "the bill rate" of a $95 QA
    #: and a $160 program manager is not a number. They are included anyway
    #: because the single-role case is still the common one and a dash is an
    #: honest cell; the SUMMED columns beside them are always right.
    "requirements": [
        _c("short_id", "Reference"),
        _c("title", "Opportunity"),
        _c("roles_total", "Requirements"),
        _c("staffing_type_label", "Type"),
        _c("status", "Status"),
        _c("stage_label", "Stage"),
        _c("account_name", "Account"),
        _c("hiring_manager_name", "Hiring Manager"),
        _c("owner_name", "Owner"),
        _c("lead_subject", "From Lead"),
        _c("positions_total", "Positions"),
        _c("positions_open", "Open"),
        _c("positions_won", "Won"),
        _c("positions_lost", "Lost"),
        _c("fill_rate", "Fill Rate"),
        _c("location", "Location"),
        _c("work_mode", "Work Mode"),
        _c("skills", "Skills"),
        _c("start_date", "Start Date"),
        _c("duration_months", "Duration (months)"),
        _c("bill_rate", "Bill Rate"),
        _c("pay_rate", "Pay Rate"),
        _c("profit_per_hour", "Profit / hr"),
        _c("margin", "Margin"),
        _c("monthly_billing_won", "Monthly Billing (won)"),
        _c("monthly_profit_won", "Monthly Profit (won)"),
        _c("monthly_profit_open", "Possible Monthly Profit"),
        _c("hiring_fees_won", "Hiring Fees (won)"),
        _c("created_at", "Created"),
        _c("closed_at", "Closed"),
    ],
    "leads": [
        _c("subject", "Subject"),
        _c("status", "Status"),
        _c("account_name", "Account"),
        _c("company_name", "Company (new business)"),
        # THE PERSON, in both shapes rule 11 allows. `primary_contact_name`
        # alone was labelled "Contact" and was BLANK on 87 of 89 rows,
        # because almost every lead carries a person typed at capture rather
        # than a linked Contact row — so the file's Contact column looked
        # empty while Contact Email right beside it was populated.
        # Relabelled and the typed name added beside it rather than computed
        # into one cell: a column here is a RESPONSE FIELD by law (see the
        # note above `_COLUMNS`), which is what keeps the file from drifting
        # away from the list. Two honest columns beat one derived one.
        _c("primary_contact_name", "Linked Contact"),
        _c("contact_first_name", "Contact First Name"),
        _c("contact_last_name", "Contact Last Name"),
        _c("contact_email", "Contact Email"),
        _c("contact_phone", "Contact Phone"),
        _c("contact_title", "Contact Title"),
        _c("owner_name", "Owner"),
        _c("region_name", "Region"),
        _c("source_channel", "Source"),
        _c("source_sub_channel", "Sub-source"),
        _c("mql_status", "MQL Status"),
        _c("sql_status", "SQL Status"),
        _c("mql_score", "MQL Score"),
        _c("bant_state", "BANT"),
        _c("has_promise", "Has Promise"),
        _c("estimated_value", "Estimated Value"),
        _c("currency", "Currency"),
        _c("first_contact_at", "First Contact"),
        _c("created_at", "Created"),
    ],
    "opportunities": [
        _c("short_id", "Opp ID"),
        _c("name", "Opportunity"),
        _c("account_name", "Account"),
        _c("stage", "Stage"),
        _c("close_outcome", "Outcome"),
        _c("sub_status", "Sub-status"),
        _c("heat", "Heat"),
        _c("probability_pct", "Probability %"),
        _c("tcv_amount", "TCV"),
        _c("tcv_currency", "Currency"),
        # RD §H — the FINAL amount captured at close (0071), kept SEPARATE from
        # TCV in the file for the same reason it is a separate column in the
        # database: one is the pursuit estimate, the other is the outcome, and
        # a file that folded them would be unauditable against either.
        # `won_amount_source` rides along because a bare figure cannot be
        # judged — a reader has to know whether a human typed it or a contract
        # stated it before trusting it.
        _c("won_amount", "Closed Amount"),
        _c("won_currency", "Closed Currency"),
        _c("won_amount_source", "Closed Amount Source"),
        _c("expected_close_date", "Expected Close"),
        _c("owner_name", "Owner"),
        _c("region_name", "Region"),
        _c("service_offering_name", "Service Offering"),
        _c("primary_contact_name", "Primary Contact"),
        _c("engagement_type", "Engagement Type"),
        _c("has_promise", "Has Promise"),
        _c("rfp_flag", "RFP"),
        _c("poc_required", "PoC Required"),
        _c("days_in_stage", "Days in Stage"),
        _c("clm_status", "CLM Status"),
        _c("closed_lost_reason", "Lost Reason"),
        # Multi-valued since 2026-08-13; `_scalar` "; "-joins lists already, so
        # one cell holds every reason the win cited.
        _c("closed_won_reasons", "Won Reasons"),
        _c("created_at", "Created"),
    ],
    #: Revenue Attainment — the cockpit's axis rows (by salesperson / service /
    #: region). `attainment_pct` is the ONLY derived figure and it comes from
    #: the Formula Library; everything else is the server's own number.
    "revenue_attainment": [
        _c("name", "Name"),
        _c("target", "Target"),
        _c("bob", "Delivery revenue"),
        _c("forecast", "Forecast"),
        _c("won", "Won (firm)"),
        _c("won_provisional", "Won (provisional)"),
        _c("gap", "Gap"),
        _c("attainment_pct", "Attainment %"),
        _c("currency", "Currency"),
        _c("pre_sales_pair_name", "Pre-sales Pair"),
    ],
    #: Research spend — one ledger, three cuts (company / agent / service). The
    #: rows are `ResearchLedgerService.spend`, whole; `by_service` is the
    #: per-service split ("exa=0.52; claude=0.32").
    "research_spend": [
        _c("name", "Name"),
        _c("in_staffmind", "In StaffMind"),
        _c("by_service", "By service"),
        _c("total", "Total (USD)"),
    ],
}

#: Datasets whose rows come from an entity list route (vs. an analytics read).
ENTITY_DATASETS: frozenset[str] = frozenset(
    {"accounts", "contacts", "leads", "opportunities", "requirements"}
)

#: Hard ceiling on a single export. Exceeding it is REFUSED with a message that
#: names the number and tells the user to narrow the filter — never a silent
#: truncation (the "no silent caps" rule: a short file that looks complete is
#: worse than an error, and this is also the R-12 bulk-exfiltration brake).
MAX_EXPORT_ROWS = 50_000

#: Page size used to drain the list routes. Matches their `le=200` ceiling.
EXPORT_PAGE_SIZE = 200


#: OPT-IN columns (Staffing, 2026-11-25): exported only when a grid NAMES them.
#: Never part of a dataset's default (no-`columns`) file, so a Services export
#: that asks for nothing in particular is byte-for-byte what it was.
_OPT_IN_COLUMNS: dict[str, list[ExportColumn]] = {
    "accounts": [
        _c("agreement_status", "Agreement"),
        _c("agreement_end_date", "Agreement Ends"),
        _c("open_requirements", "Open Opportunities"),
        _c("positions_won", "Positions Won"),
    ],
    "contacts": [
        _c("contact_department", "Department"),
        _c("is_hiring_manager", "Hiring Manager"),
        _c("location", "Location"),
        _c("next_follow_up_on", "Next Follow-up"),
    ],
}


def select_columns(
    dataset: str, requested: list[str] | None
) -> list[ExportColumn]:
    """The columns to export, in the order the caller asked for.

    FR-B-04 — the grid sends the fields it currently shows so the file matches
    the screen. Unknown/removed fields are dropped silently (a stale saved view
    must not 422 an export), and an empty result falls back to the dataset's
    full catalogue so a caller can never produce a zero-column file.
    """
    catalogue = ENTITY_COLUMNS.get(dataset)
    if catalogue is None:
        raise KeyError(dataset)
    if not requested:
        return list(catalogue)
    by_field = {c.field: c for c in [*catalogue, *_OPT_IN_COLUMNS.get(dataset, [])]}
    chosen = [by_field[f] for f in requested if f in by_field]
    return chosen or list(catalogue)


def _scalar(value: Any) -> str | int | float:
    """Coerce one response value into something a CSV / XLSX cell can hold.

    Rules:
      * None → ''                  — never the literal string 'None'.
      * Enum → its VALUE           — a spreadsheet must read 'qualifying', not
        'OppStage.QUALIFYING'. Checked FIRST: the domain enums subclass `str`
        (and some subclass `int`), so any earlier branch would catch them and
        `str()` would then yield the repr.
      * bool → Yes/No              — Excel renders a bare TRUE/FALSE
        inconsistently across locales.
      * Decimal → float            — so Excel treats money as a number, not
        text. (float only at the render boundary; never in revenue math.)
      * datetime/date → ISO 8601.
      * list → '; '-joined; dict → 'k=v' pairs, dropping empty values so a
        mostly-unset nested object exports as blank instead of 'a=None; b=None'.
    """
    if value is None:
        return ""
    if isinstance(value, Enum):
        return _scalar(value.value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "; ".join(str(_scalar(v)) for v in value if v is not None)
    if isinstance(value, dict):
        return "; ".join(
            f"{k}={_scalar(v)}" for k, v in value.items() if v is not None
        )
    return str(value)


def shape_rows(
    rows: list[dict[str, Any]], columns: list[ExportColumn]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Project `rows` onto `columns`, returning (rows-keyed-by-label, headers).

    Keyed by LABEL because the renderers write `headers` straight into the file
    — the reader sees "Expected Close", not `expected_close_date`.
    """
    headers = [c.label for c in columns]
    shaped = [
        {c.label: _scalar(r.get(c.field)) for c in columns} for r in rows
    ]
    return shaped, headers


# ---------------------------------------------------------------------------
# Revenue attainment — mirror the on-screen filter / sort / top-N
# ---------------------------------------------------------------------------

#: The cockpit's three axes → the payload key holding that axis' rows.
ATTAINMENT_AXES: dict[str, str] = {
    "salesperson": "by_salesperson",
    "service": "by_service_offering",
    "region": "by_region",
}

ATTAINMENT_BANDS: frozenset[str] = frozenset({"all", "under", "ontrack", "over"})

ATTAINMENT_SORT_KEYS: frozenset[str] = frozenset(
    {"name", "target", "bob", "forecast", "won", "gap", "coverage"}
)


def _num(value: Any) -> Decimal:
    """Parse a cockpit money string into a Decimal. The payload stringifies
    every Decimal; a blank/None/garbage figure reads as 0 for ordering only —
    it is never written back into the exported row."""
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def row_attainment_pct(row: dict[str, Any]) -> float | None:
    """Attainment PERCENT for one axis row — firm bookings ÷ target (RD §I #11).

    Delegates to the Formula Library and applies the same ratio→percent
    convention the cockpit uses (`reports.py`: `round(float(att) * 100, 1)`).
    `None` when there is no target: an absent target is an honest absence,
    never 0%. Provisional wins are NOT in the numerator (H-8).
    """
    att = attainment(_num(row.get("won")), _num(row.get("target")))
    return None if att is None else round(float(att) * 100, 1)


def _in_band(row: dict[str, Any], band: str) -> bool:
    """Coverage-band membership, matching the page's own bands. A row with no
    target is outside EVERY band except 'all' — you cannot be under or over a
    target that does not exist."""
    if band == "all":
        return True
    pct = row_attainment_pct(row)
    if pct is None:
        return False
    if band == "under":
        return pct < 70
    if band == "ontrack":
        return 70 <= pct <= 100
    if band == "over":
        return pct > 100
    return True


def filter_attainment_rows(
    rows: list[dict[str, Any]],
    *,
    search: str | None = None,
    coverage_band: str = "all",
    top_n: int | None = None,
    sort_key: str = "coverage",
    order: str = "desc",
) -> list[dict[str, Any]]:
    """Apply the Revenue Attainment table's filters to its axis rows.

    Same semantics as the page: name-substring search, coverage band, sort,
    then top-N LAST (so "top 10" means the top 10 of the filtered+sorted set,
    exactly what the screen shows). Each returned row gains `attainment_pct`
    so the exported file carries the number the table renders.
    """
    term = (search or "").strip().lower()
    kept = [
        r
        for r in rows
        if (not term or term in str(r.get("name", "")).lower())
        and _in_band(r, coverage_band)
    ]

    desc = order != "asc"
    if sort_key == "name":
        kept.sort(key=lambda r: str(r.get("name", "")).lower(), reverse=desc)
    elif sort_key == "coverage":
        # No target sorts last in a descending view rather than masquerading
        # as 0% ahead of a genuinely-zero attainment.
        kept.sort(
            key=lambda r: (
                row_attainment_pct(r) is not None,
                row_attainment_pct(r) or 0.0,
            ),
            reverse=desc,
        )
    else:
        kept.sort(key=lambda r: _num(r.get(sort_key)), reverse=desc)

    if top_n is not None and top_n > 0:
        kept = kept[:top_n]

    return [{**r, "attainment_pct": row_attainment_pct(r)} for r in kept]
