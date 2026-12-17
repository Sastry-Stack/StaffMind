
from __future__ import annotations

import re

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, NamedTuple

from src.services.revenue_formulas import attainment


class ExportColumn(NamedTuple):

    field: str
    label: str


def _c(field: str, label: str) -> ExportColumn:
    return ExportColumn(field, label)


_RUN_SUBJECT_KEYS: tuple[tuple[str, str], ...] = (
    ("lead_id", "lead"),
    ("opportunity_id", "opportunity"),
    ("account_id", "account"),
    ("contact_id", "contact"),
    ("transcript_id", "transcript"),
    ("quote_id", "proposal"),
    ("linked_entity_id", "record"),
)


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
    text = (raw or "").strip()
    label = (entity_type or "").rstrip("s").replace("_", " ") or None

    def named() -> str | None:
        if entity_name and label:
            return f"{label} {entity_name}"
        if entity_name:
            return entity_name
        return None

    if text and not text.startswith(("{", "[")) and not _GENERIC_SUMMARY.match(text):
        return text

    if _GENERIC_SUMMARY.match(text):
        return named() or (label or text)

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
            return key_label
    linked = data.get("linked_entity_type")
    if linked:
        return str(linked).rstrip("s").replace("_", " ")
    return "no input recorded"


HITL_STATUS_LABELS: dict[str, str] = {
    "not_required": "No approval",
    "pending": "Needs review",
    "approved": "Approved",
    "overridden": "Overridden",
    "rejected": "Rejected",
}


def hitl_status_label(status: str | None) -> str:
    if not status:
        return ""
    return HITL_STATUS_LABELS.get(status) or status.replace("_", " ").capitalize()


ENTITY_COLUMNS: dict[str, list[ExportColumn]] = {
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
        _c("closed_won_reasons", "Won Reasons"),
        _c("created_at", "Created"),
    ],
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
    "research_spend": [
        _c("name", "Name"),
        _c("in_staffmind", "In StaffMind"),
        _c("by_service", "By service"),
        _c("total", "Total (USD)"),
    ],
}

ENTITY_DATASETS: frozenset[str] = frozenset(
    {"accounts", "contacts", "leads", "opportunities", "requirements"}
)

MAX_EXPORT_ROWS = 50_000

EXPORT_PAGE_SIZE = 200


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
    catalogue = ENTITY_COLUMNS.get(dataset)
    if catalogue is None:
        raise KeyError(dataset)
    if not requested:
        return list(catalogue)
    by_field = {c.field: c for c in [*catalogue, *_OPT_IN_COLUMNS.get(dataset, [])]}
    chosen = [by_field[f] for f in requested if f in by_field]
    return chosen or list(catalogue)


def _scalar(value: Any) -> str | int | float:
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
    headers = [c.label for c in columns]
    shaped = [
        {c.label: _scalar(r.get(c.field)) for c in columns} for r in rows
    ]
    return shaped, headers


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
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def row_attainment_pct(row: dict[str, Any]) -> float | None:
    att = attainment(_num(row.get("won")), _num(row.get("target")))
    return None if att is None else round(float(att) * 100, 1)


def _in_band(row: dict[str, Any], band: str) -> bool:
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
