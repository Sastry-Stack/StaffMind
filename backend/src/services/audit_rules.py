
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

CATEGORY_FIELD_CHANGE = "field_change"
CATEGORY_LIFECYCLE = "lifecycle"
CATEGORY_SYSTEM = "system"

_SYSTEM_PREFIXES: tuple[str, ...] = (
    "claim.",
    "agent.",
    "notification.",
    "bob.",
    "autonomous_ops.",
    "deal_coach.",
    "analyst.",
    "revenue_controller.",
    "snapshot.",
    "telemetry.",
)

_SYSTEM_ACTIONS: frozenset[str] = frozenset({
    "opportunity.teams_channel_created",
    "opportunity.teams_channel_deferred",
    "opportunity.closed_won_push_deferred",
    "opportunity.down_size_push_deferred",
    "opportunity.cs_handoff_deferred",
    "email.captured_locally",
})

_FIELD_CHANGE_ACTIONS: frozenset[str] = frozenset({
    "account.updated", "account.owner_changed",
    "contact.updated", "contact.owner_assigned",
    "lead.updated", "lead.owner_changed", "lead.status_changed",
    "lead.status_auto_advanced", "lead.bant_updated", "lead.mql_scored",
    "lead.promise_set", "lead.reopened",
    "opportunity.details_updated", "opportunity.owner_changed",
    "opportunity.stage_changed", "opportunity.probability_changed",
    "opportunity.heat_changed", "opportunity.promise_set",
    "opportunity.sub_status_changed", "opportunity.down_sized",
})

STAFFMIND_ENTITY_TYPES: tuple[str, ...] = (
    "accounts", "leads", "opportunities", "contacts",
    "quotes", "approval_requests", "activities", "action_items", "documents",
)

AUDITABLE_RECORD_TYPES: tuple[str, ...] = (
    "accounts", "leads", "opportunities", "contacts",
)

_EXCLUDED_ACTION_PREFIXES: tuple[str, ...] = ("auth.", "email.")

DENIED_CONTEXT_KEYS: frozenset[str] = frozenset({
    "entra_object_id", "password_hash", "token", "access_token",
    "refresh_token", "shared_secret", "api_key", "client_secret",
})

ACTION_LABELS: dict[str, str] = {
    "account.created": "Account created",
    "account.created_via_migration": "Account imported",
    "account.created_via_odata_migration": "Account imported from Dynamics",
    "account.updated": "Account updated",
    "account.owner_changed": "Owner changed",
    "account.deactivated": "Account deactivated",
    "account.reactivated": "Account reactivated",
    "account.activated_on_won": "Account activated — deal won",
    "account.deactivated_on_won_revert": "Account deactivated — win reverted",
    "account.deleted": "Account deleted",
    "account.restored": "Account restored",
    "account.purged": "Account permanently removed",
    "contact.created": "Contact created",
    "contact.created_via_odata_migration": "Contact imported from Dynamics",
    "contact.updated": "Contact updated",
    "contact.owner_assigned": "Owner changed",
    "contact.deleted": "Contact deleted",
    "contact.restored": "Contact restored",
    "contact.purged": "Contact permanently removed",
    "lead.created": "Lead created",
    "lead.created_from_email": "Lead captured from email",
    "lead.created_from_teams": "Lead captured from Teams",
    "lead.created_via_migration": "Lead imported",
    "lead.created_via_odata_migration": "Lead imported from Dynamics",
    "lead.updated": "Lead updated",
    "lead.owner_changed": "Owner changed",
    "lead.status_changed": "Status changed",
    "lead.status_auto_advanced": "Status advanced automatically",
    "lead.mql_scored": "MQL score set",
    "lead.mql_approved": "MQL approved",
    "lead.mql_rejected": "MQL rejected",
    "lead.mql_not_applicable": "MQL marked not applicable",
    "lead.sql_approved": "SQL approved",
    "lead.sql_rejected": "SQL rejected",
    "lead.bant_updated": "Qualification checklist updated",
    "lead.converted": "Lead converted",
    "lead.closed_without_conversion": "Lead disqualified",
    "lead.reopened": "Lead re-opened",
    "lead.promise_set": "Forecast commitment changed",
    "lead.first_contact_recorded": "First contact recorded",
    "lead.qualification_imported": "Qualification imported",
    "lead.deleted": "Lead deleted",
    "lead.restored": "Lead restored",
    "lead.admin_removed": "Lead removed by admin",
    "lead.purged": "Lead permanently removed",
    "lead.captured_contact_saved": "Captured contact saved",
    "lead.contact_seeded_on_convert": "Contact created on conversion",
    "lead.account_auto_created_on_convert": "Account created on conversion",
    "lead.account_attached_via_dedup_on_convert": "Matched to existing account",
    "lead.notes_added_on_convert": "Notes carried over on conversion",
    "opportunity.created": "Opportunity created",
    "opportunity.created_via_import": "Opportunity imported",
    "opportunity.created_via_migration": "Opportunity imported",
    "opportunity.created_via_odata_migration": "Opportunity imported from Dynamics",
    "opportunity.details_updated": "Details updated",
    "opportunity.owner_changed": "Owner changed",
    "opportunity.stage_changed": "Stage changed",
    "opportunity.probability_changed": "Probability changed",
    "opportunity.heat_changed": "Deal heat changed",
    "opportunity.promise_set": "Forecast commitment changed",
    "opportunity.sub_status_changed": "Sub-status changed",
    "opportunity.closed_won_hard": "Opportunity won",
    "opportunity.closed_won_provisional": "Opportunity won (provisional)",
    "opportunity.closed_lost": "Opportunity lost",
    "opportunity.won_reverted": "Win reverted",
    "opportunity.reopened": "Opportunity re-opened",
    "opportunity.down_sized": "Deal value reduced",
    "opportunity.partner_added": "Partner added",
    "opportunity.partner_removed": "Partner removed",
    "opportunity.goal_tagged": "Goal attached",
    "opportunity.goal_untagged": "Goal removed",
    "opportunity.sow_attached": "SOW attached",
    "opportunity.proposal_url_set": "Proposal link set",
    "opportunity.deleted": "Opportunity deleted",
    "opportunity.restored": "Opportunity restored",
    "opportunitie.purged": "Opportunity permanently removed",
    "quote.drafted": "Proposal drafted",
    "quote.discarded": "Proposal discarded",
    "quote.voided": "Proposal voided",
    "quote.accepted": "Proposal accepted",
    "quote.declined": "Proposal declined",
    "quote.customer_reply": "Customer replied to proposal",
    "approval.submitted": "Approval requested",
    "approval.approved": "Approval granted",
    "approval.rejected": "Approval rejected",
    "approval.cancelled": "Approval cancelled",
    "approval.executed": "Approved action executed",
    "approval.superseded": "Approval superseded",
    "activity.created": "Activity logged",
    "action_item.created": "Task created",
    "action_item.completed": "Task completed",
    "action_item.reopened": "Task re-opened",
    "action_item.rescheduled": "Task rescheduled",
    "document.uploaded": "Document uploaded",
    "document.deleted": "Document deleted",
    "claim.status_refreshed": "Contract status refreshed",
    "clm.executed_unmatched": "Executed contract could not be matched",
}

FIELD_LABELS: dict[str, str] = {
    "name": "Name",
    "subject": "Subject",
    "domain": "Domain",
    "website": "Website",
    "phone": "Phone",
    "country": "Country",
    "ownership": "Ownership",
    "description": "Description",
    "notes": "Notes",
    "employee_count": "Employees",
    "revenue_band": "Revenue band",
    "public_revenue_usd": "Annual revenue",
    "industry_type_id": "Industry",
    "region_id": "Region",
    "parent_account_id": "Parent account",
    "primary_contact_id": "Primary contact",
    "account_id": "Account",
    "owner_user_id": "Owner",
    "service_offering_id": "Service offering",
    "engagement_type": "Engagement type",
    "tcv_amount": "Deal value",
    "tcv_currency": "Currency",
    "expected_close_date": "Expected close",
    "competitor_intel": "Competitor intel",
    "probability_pct": "Probability",
    "has_promise": "Forecast commitment",
    "estimated_value": "Estimated value",
    "currency": "Currency",
    "source_channel": "Source",
    "source_sub_channel": "Sub-source",
    "status": "Status",
    "stage": "Stage",
    "heat": "Deal heat",
    "sub_status": "Sub-status",
    "score": "MQL score",
    "first_name": "First name",
    "last_name": "Last name",
    "email": "Email",
    "title": "Job title",
    "lifecycle_stage": "Lifecycle stage",
    "lead_status": "Lead status",
    "preferred_channel": "Preferred channel",
    "linkedin_url": "LinkedIn",
    "last_interaction_at": "Last interaction",
    "is_primary": "Primary contact",
    "is_decision_maker": "Decision maker",
    "is_influencer": "Influencer",
    "address_street1": "Address line 1",
    "address_street2": "Address line 2",
    "address_city": "City",
    "address_state": "State",
    "address_postal_code": "Postal code",
    "budget": "Budget confirmed",
    "authority": "Authority confirmed",
    "need": "Need confirmed",
    "timeline": "Timeline confirmed",
}

FK_FIELDS: dict[str, str] = {
    "owner_user_id": "user",
    "account_id": "account",
    "parent_account_id": "account",
    "primary_contact_id": "contact",
    "region_id": "region",
    "service_offering_id": "service_offering",
    "industry_type_id": "industry_type",
}

_FLAT_FIELD_BY_ACTION: dict[str, str] = {
    "account.owner_changed": "owner_user_id",
    "contact.owner_assigned": "owner_user_id",
    "lead.owner_changed": "owner_user_id",
    "opportunity.owner_changed": "owner_user_id",
    "opportunity.probability_changed": "probability_pct",
    "opportunity.heat_changed": "heat",
    "opportunity.promise_set": "has_promise",
    "lead.promise_set": "has_promise",
    "lead.mql_scored": "score",
    "opportunity.sub_status_changed": "sub_status",
}

_TRANSITION_FIELD_BY_ACTION: dict[str, str] = {
    "opportunity.stage_changed": "stage",
    "lead.status_changed": "status",
    "lead.status_auto_advanced": "status",
    "lead.reopened": "status",
}

_TRUE_WORDS = {"budget", "authority", "need", "timeline"}


@dataclass(frozen=True, slots=True)
class FieldDiff:

    field: str
    label: str
    previous: Any = None
    current: Any = None
    previous_missing: bool = False
    fk_kind: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedEntry:
    action: str
    action_label: str
    category: str
    changes: list[FieldDiff] = dc_field(default_factory=list)
    detail: dict[str, Any] = dc_field(default_factory=dict)


def humanize_action(action: str) -> str:
    tail = action.split(".", 1)[-1] if "." in action else action
    words = tail.replace("_", " ").strip()
    return (words[:1].upper() + words[1:]) if words else action


def action_label(action: str) -> str:
    return ACTION_LABELS.get(action) or humanize_action(action)


def field_label(name: str) -> str:
    if name in FIELD_LABELS:
        return FIELD_LABELS[name]
    trimmed = name[:-3] if name.endswith("_id") else name
    words = trimmed.replace("_", " ").strip()
    return (words[:1].upper() + words[1:]) if words else name


CATEGORY_LABELS: dict[str, str] = {
    CATEGORY_FIELD_CHANGE: "Field change",
    CATEGORY_LIFECYCLE: "Lifecycle",
    CATEGORY_SYSTEM: "System",
}


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category) or humanize_action(category)


ENTITY_TYPE_LABELS: dict[str, str] = {
    "accounts": "Account",
    "contacts": "Contact",
    "leads": "Lead",
    "opportunities": "Opportunity",
    "quotes": "Proposal",
    "approval_requests": "Approval",
    "activities": "Activity",
    "action_items": "Task",
    "documents": "Document",
}


def entity_type_label(entity_type: str) -> str:
    if entity_type in ENTITY_TYPE_LABELS:
        return ENTITY_TYPE_LABELS[entity_type]
    base = entity_type[:-1] if entity_type.endswith("s") else entity_type
    words = base.replace("_", " ").strip()
    return (words[:1].upper() + words[1:]) if words else entity_type


INTENT_LABELS: dict[str, str] = {
    "send_proposal": "Proposal sent",
    "send_follow_up_email": "Follow-up email sent",
    "record_meeting_summary": "Meeting summary saved",
    "create_task": "Task created",
    "link_meeting_to_deal": "Meeting linked to deal",
    "apply_enrichment": "Account details applied",
    "request_contract": "Contract requested",
    "apply_contract_executed": "Contract executed",
    "create_cs_handoff": "Customer success handoff created",
}

INTENT_STATUS_LABELS: dict[str, str] = {
    "pending_approval": "Awaiting approval",
    "approved": "Approved",
    "executed": "Done",
    "rejected": "Rejected",
    "failed": "Failed",
}


def intent_label(intent_type: str) -> str:
    return INTENT_LABELS.get(intent_type) or humanize_action(intent_type)


def intent_status_label(status: str) -> str:
    return INTENT_STATUS_LABELS.get(status) or humanize_action(status)


def categorize(action: str) -> str:
    if action in _SYSTEM_ACTIONS or action.startswith(_SYSTEM_PREFIXES):
        return CATEGORY_SYSTEM
    if action in _FIELD_CHANGE_ACTIONS:
        return CATEGORY_FIELD_CHANGE
    return CATEGORY_LIFECYCLE


def is_excluded_from_staffmind_log(action: str, entity_type: str) -> bool:
    if action.startswith(_EXCLUDED_ACTION_PREFIXES):
        return True
    return entity_type not in STAFFMIND_ENTITY_TYPES


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k not in DENIED_CONTEXT_KEYS}
    return value


def _diff(name: str, previous: Any, current: Any, *, previous_missing: bool = False) -> FieldDiff:
    return FieldDiff(
        field=name,
        label=field_label(name),
        previous=_clean(previous),
        current=_clean(current),
        previous_missing=previous_missing,
        fk_kind=FK_FIELDS.get(name),
    )


def normalize(action: str, context: dict[str, Any] | None) -> NormalizedEntry:
    ctx: dict[str, Any] = dict(context or {})
    for denied in DENIED_CONTEXT_KEYS:
        ctx.pop(denied, None)

    label = action_label(action)
    category = categorize(action)
    changes: list[FieldDiff] = []
    consumed: set[str] = set()

    raw_changes = ctx.get("changes")
    if isinstance(raw_changes, dict) and raw_changes:
        consumed.add("changes")
        for name, pair in raw_changes.items():
            if isinstance(pair, dict) and ("prior" in pair or "new" in pair):
                changes.append(_diff(
                    name, pair.get("prior"), pair.get("new"),
                    previous_missing="prior" not in pair,
                ))
            else:
                changes.append(_diff(name, None, pair, previous_missing=True))

    raw_changed = ctx.get("changed")
    if isinstance(raw_changed, dict) and raw_changed:
        consumed.update({"changed", "prior"})
        prior_map = ctx.get("prior")
        prior_map = prior_map if isinstance(prior_map, dict) else {}
        for name, new_value in raw_changed.items():
            changes.append(_diff(
                name, prior_map.get(name), new_value,
                previous_missing=name not in prior_map,
            ))

    if not changes and ("prior" in ctx or "new" in ctx):
        prior_v, new_v = ctx.get("prior"), ctx.get("new")
        if isinstance(prior_v, dict) or isinstance(new_v, dict):
            pd = prior_v if isinstance(prior_v, dict) else {}
            nd = new_v if isinstance(new_v, dict) else {}
            consumed.update({"prior", "new"})
            for name in {**pd, **nd}:
                changes.append(_diff(
                    name, pd.get(name), nd.get(name),
                    previous_missing=name not in pd,
                ))
        else:
            name = _FLAT_FIELD_BY_ACTION.get(action)
            if name:
                consumed.update({"prior", "new"})
                changes.append(_diff(
                    name, prior_v, new_v, previous_missing="prior" not in ctx,
                ))

    if not changes and ("from" in ctx or "to" in ctx):
        name = _TRANSITION_FIELD_BY_ACTION.get(action, "status")
        consumed.update({"from", "to"})
        changes.append(_diff(
            name, ctx.get("from"), ctx.get("to"), previous_missing="from" not in ctx,
        ))

    detail = {k: _clean(v) for k, v in ctx.items() if k not in consumed and v is not None}

    return NormalizedEntry(
        action=action,
        action_label=label,
        category=category,
        changes=changes,
        detail=detail,
    )


def display_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        looks_like_data = any(ch in stripped for ch in "@:/\\") or "." in stripped
        is_token = (
            stripped.lower() == stripped
            and " " not in stripped
            and not looks_like_data
            and not stripped.replace("-", "").replace("_", "").isdigit()
        )
        if is_token:
            words = stripped.replace("_", " ")
            return words[:1].upper() + words[1:]
        return stripped
    return str(value)
