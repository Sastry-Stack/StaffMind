"""Audit history — pure normalization and labelling rules.

No DB, no LLM, no service imports. Everything here is a plain function over
dicts that were already read elsewhere (same law as `coach_rules`,
`today_rules`, `contact_relationship_rules`).

WHY THIS MODULE EXISTS. `audit_logs` has been written to from ~215 call sites
over the life of the product, and `context` grew FIVE incompatible shapes:

  1. {"changes": {field: {"prior": x, "new": y}}}   account.updated,
                                                    opportunity.details_updated
  2. {"changed": {f: v}, "prior": {f: v}}           lead.updated (parallel dicts)
  3. {"prior": x, "new": y}                         *.owner_changed,
                                                    probability/heat/promise
     ...where x and y are sometimes DICTS, not scalars — lead.bant_updated
     stores {"prior": {"budget": null}, "new": {"budget": true}}.
  4. {"from": x, "to": y, "reason": r}              *.stage_changed,
                                                    lead.status_changed, reopened
  5. anything at all                                claim.status_refreshed,
                                                    created/deleted/approved, ...

A reader that handled only one shape would silently show nothing for the other
four. This is the ONE place they collapse into a single diff contract, so the
API, the record panel and the global log cannot disagree about what a change is.

WHAT IT DELIBERATELY DOES NOT DO. It never resolves a foreign key to a name —
FK values are stored as bare UUIDs and resolving them needs the database, so
that is the service's job (`audit_read_service._resolve_names`). This module
only DECLARES which fields are foreign keys, via `FK_FIELDS`.

THE HONESTY RULE. Only ~14 of those ~215 write sites record a before-value at
all; the rest record *what happened* rather than a field diff. So a diff carries
`previous_missing` and the UI must say "not recorded" rather than render a blank
that reads as "it used to be empty". Those are different facts and the
distinction is the whole point of `FieldDiff`.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

# ── Categories ──────────────────────────────────────────────────────────────
# A record's history is dominated by machine traffic unless it is classified:
# `claim.status_refreshed` alone is 119 of 176 opportunity rows (68%) in dev —
# CLM sync polling. It carries a real user_id, so it CANNOT be filtered by
# "actor is null"; the classification has to be explicit and by action.
CATEGORY_FIELD_CHANGE = "field_change"
CATEGORY_LIFECYCLE = "lifecycle"
CATEGORY_SYSTEM = "system"

#: Action prefixes whose events are machine bookkeeping, not a person changing
#: the record. Hidden from a record's history unless explicitly requested.
_SYSTEM_PREFIXES: tuple[str, ...] = (
    "claim.",            # CLM status polling
    "agent.",            # agent runs + budget charges
    "notification.",     # digest / bell enqueues
    "bob.",              # Book-of-Business pushes
    "autonomous_ops.",   # the nightly cycle
    "deal_coach.",       # assessments
    "analyst.",
    "revenue_controller.",
    "snapshot.",
    "telemetry.",
)

#: Exact actions that are system traffic despite not matching a prefix.
_SYSTEM_ACTIONS: frozenset[str] = frozenset({
    "opportunity.teams_channel_created",
    "opportunity.teams_channel_deferred",
    "opportunity.closed_won_push_deferred",
    "opportunity.down_size_push_deferred",
    "opportunity.cs_handoff_deferred",
    "email.captured_locally",
})

#: Actions that ARE a field diff (shapes 1-4). Everything else is lifecycle:
#: "created", "deleted", "approved" — real events, but not before/after edits.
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

# ── Scope ───────────────────────────────────────────────────────────────────
#: The entity types the StaffMind audit surfaces cover. `auth.*` / `users` /
#: `organizations` rows are a SECURITY log — different audience, and their
#: context carries email addresses and identity provider ids — so they are not
#: mixed into a StaffMind audit view. Excluded by entity_type AND by action prefix,
#: because an auth row is filed under `users`.
STAFFMIND_ENTITY_TYPES: tuple[str, ...] = (
    "accounts", "leads", "opportunities", "contacts",
    "quotes", "approval_requests", "activities", "action_items", "documents",
)

#: Record types a user can open, and therefore ask for a history of.
AUDITABLE_RECORD_TYPES: tuple[str, ...] = (
    "accounts", "leads", "opportunities", "contacts",
)

_EXCLUDED_ACTION_PREFIXES: tuple[str, ...] = ("auth.", "email.")

#: Never rendered, whatever shape it arrives in. An audit view must not become
#: the place identity secrets are casually browsable.
DENIED_CONTEXT_KEYS: frozenset[str] = frozenset({
    "entra_object_id", "password_hash", "token", "access_token",
    "refresh_token", "shared_secret", "api_key", "client_secret",
})

# ── Labels ──────────────────────────────────────────────────────────────────
#: Map first, humanize as fallback — the shape `Approvals.tsx` already uses for
#: intent types. Audit codes are DOTTED snake ("auth.login.fail"), which the
#: single-token humanizers elsewhere in the app do not handle.
ACTION_LABELS: dict[str, str] = {
    # accounts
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
    # contacts
    "contact.created": "Contact created",
    "contact.created_via_odata_migration": "Contact imported from Dynamics",
    "contact.updated": "Contact updated",
    "contact.owner_assigned": "Owner changed",
    "contact.deleted": "Contact deleted",
    "contact.restored": "Contact restored",
    "contact.purged": "Contact permanently removed",
    # leads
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
    # opportunities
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
    # `recycle_bin_service` builds this as f"{entity[:-1]}.purged", and
    # "opportunities"[:-1] is "opportunitie". Mapped explicitly so the log does
    # not read "Opportunitie permanently removed".
    "opportunitie.purged": "Opportunity permanently removed",
    # child records that roll up onto a parent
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
    # CLM sync. Named explicitly because the fallback humanizer strips the
    # entity prefix and would render the commonest row in the whole table as
    # the bare "Status refreshed" — true but meaningless without "contract".
    "claim.status_refreshed": "Contract status refreshed",
    "clm.executed_unmatched": "Executed contract could not be matched",
}

#: Field labels. `industry_type_id` -> "Industry", not "Industry Type Id".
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
    # BANT items (nested inside lead.bant_updated)
    "budget": "Budget confirmed",
    "authority": "Authority confirmed",
    "need": "Need confirmed",
    "timeline": "Timeline confirmed",
}

#: Fields whose stored value is a bare UUID. The SERVICE resolves these to
#: names; this module only declares which they are and what they point at.
FK_FIELDS: dict[str, str] = {
    "owner_user_id": "user",
    "account_id": "account",
    "parent_account_id": "account",
    "primary_contact_id": "contact",
    "region_id": "region",
    "service_offering_id": "service_offering",
    "industry_type_id": "industry_type",
}

#: `{prior, new}` actions whose single value is THIS field. Without this the
#: diff would have no field name to show ("changed from A to B" — of what?).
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

#: `{from, to}` actions and the field they move.
_TRANSITION_FIELD_BY_ACTION: dict[str, str] = {
    "opportunity.stage_changed": "stage",
    "lead.status_changed": "status",
    "lead.status_auto_advanced": "status",
    "lead.reopened": "status",
}

_TRUE_WORDS = {"budget", "authority", "need", "timeline"}


@dataclass(frozen=True, slots=True)
class FieldDiff:
    """One field's before/after.

    `previous_missing` is NOT the same as `previous is None`. None means the
    field was recorded as empty; missing means nobody recorded a before-value at
    all — which is true for most of the ~215 write sites. Collapsing the two
    would show "was: (empty)" for a change whose prior value is simply unknown.
    """

    field: str
    label: str
    previous: Any = None
    current: Any = None
    previous_missing: bool = False
    #: When set, `previous`/`current` are UUIDs the service should resolve.
    fk_kind: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedEntry:
    action: str
    action_label: str
    category: str
    changes: list[FieldDiff] = dc_field(default_factory=list)
    #: Free-form leftovers worth showing (a reason, a rationale) after the
    #: denylist and the keys already consumed as diffs are removed.
    detail: dict[str, Any] = dc_field(default_factory=dict)


def humanize_action(action: str) -> str:
    """Fallback for an action with no mapped label.

    Drops the entity prefix and title-cases the rest: `lead.some_new_thing` ->
    "Some new thing". Never returns raw snake_case, because an unmapped action
    is a certainty over time and it must still read as English.
    """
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


#: Human labels for the three categories. Lives here beside CATEGORY_* so a
#: reader (screen or export) can never invent its own wording — and so a raw
#: "field_change" cannot reach a spreadsheet cell.
CATEGORY_LABELS: dict[str, str] = {
    CATEGORY_FIELD_CHANGE: "Field change",
    CATEGORY_LIFECYCLE: "Lifecycle",
    CATEGORY_SYSTEM: "System",
}


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category) or humanize_action(category)


#: Human names for the audit `entity_type`, which stores TABLE names. A reader
#: must never be shown "approval_requests" — on screen or in a spreadsheet.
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
    """Singular, human. Falls back to de-pluralising + humanizing so a new
    table added later still reads as English rather than as its own name."""
    if entity_type in ENTITY_TYPE_LABELS:
        return ENTITY_TYPE_LABELS[entity_type]
    base = entity_type[:-1] if entity_type.endswith("s") else entity_type
    words = base.replace("_", " ").strip()
    return (words[:1].upper() + words[1:]) if words else entity_type


# ── Engine intents ──────────────────────────────────────────────────────────
# An intent_type is a WIRING identifier — the key the engine dispatches on. It
# was reaching users verbatim in five places, most visibly the deal History
# card, which read `send_proposal (executed)` (found 2026-08-30).
#
# The cause was not a missing label, it was a PARTIAL map: `action_engine` held
# three entries and fell through to `f"{intent.intent_type} executed"`, so every
# intent nobody remembered to add leaked. Same failure mode as the AgentOps
# wording finding, so the same remedy — ONE map here (rule 12; this module
# already owns machine-string → reader-facing text), plus a test derived from
# the engine's own registry so a new intent fails until it is labelled.
#
# Written from the RECIPIENT's point of view — what happened to the record, not
# what the engine did to a row.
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

#: `IntentStatus` values. "Done" rather than "Executed": the reader is being
#: told the state of their work, not the engine's lifecycle vocabulary.
INTENT_STATUS_LABELS: dict[str, str] = {
    "pending_approval": "Awaiting approval",
    "approved": "Approved",
    "executed": "Done",
    "rejected": "Rejected",
    "failed": "Failed",
}


def intent_label(intent_type: str) -> str:
    """Reader-facing name for an engine intent. Never returns snake_case."""
    return INTENT_LABELS.get(intent_type) or humanize_action(intent_type)


def intent_status_label(status: str) -> str:
    """Reader-facing name for an intent's status. Never returns snake_case."""
    return INTENT_STATUS_LABELS.get(status) or humanize_action(status)


def categorize(action: str) -> str:
    if action in _SYSTEM_ACTIONS or action.startswith(_SYSTEM_PREFIXES):
        return CATEGORY_SYSTEM
    if action in _FIELD_CHANGE_ACTIONS:
        return CATEGORY_FIELD_CHANGE
    return CATEGORY_LIFECYCLE


def is_excluded_from_staffmind_log(action: str, entity_type: str) -> bool:
    """Auth/identity and outbound-mail rows are a security log, not StaffMind history.

    Checked on BOTH axes: an auth row is filed under entity_type "users", and a
    mail row under "organizations", so neither would be caught by the entity
    allowlist alone if the action prefix were ignored.
    """
    if action.startswith(_EXCLUDED_ACTION_PREFIXES):
        return True
    return entity_type not in STAFFMIND_ENTITY_TYPES


def _clean(value: Any) -> Any:
    """JSON-safe scalar, with the denylist applied to nested dicts."""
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
    """Collapse any of the five context shapes into one entry.

    Order matters: shape 1 is checked before shape 2 because `lead.updated`
    carries BOTH "changed" and "prior", while `account.updated` carries
    "changes" — testing for the wrong key first would mis-read one of them.
    """
    ctx: dict[str, Any] = dict(context or {})
    for denied in DENIED_CONTEXT_KEYS:
        ctx.pop(denied, None)

    label = action_label(action)
    category = categorize(action)
    changes: list[FieldDiff] = []
    consumed: set[str] = set()

    # ── Shape 1: {"changes": {field: {"prior", "new"}}} ──────────────────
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
                # A bare value under "changes" — the new value, prior unknown.
                changes.append(_diff(name, None, pair, previous_missing=True))

    # ── Shape 2: {"changed": {...}, "prior": {...}} — parallel dicts ─────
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

    # ── Shape 3: flat {"prior", "new"} — scalars OR dicts ────────────────
    if not changes and ("prior" in ctx or "new" in ctx):
        prior_v, new_v = ctx.get("prior"), ctx.get("new")
        if isinstance(prior_v, dict) or isinstance(new_v, dict):
            # lead.bant_updated: {"prior": {"budget": null}, "new": {"budget": true}}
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

    # ── Shape 4: {"from", "to", "reason"} — a transition ─────────────────
    if not changes and ("from" in ctx or "to" in ctx):
        name = _TRANSITION_FIELD_BY_ACTION.get(action, "status")
        consumed.update({"from", "to"})
        changes.append(_diff(
            name, ctx.get("from"), ctx.get("to"), previous_missing="from" not in ctx,
        ))

    # ── Shape 5: everything else stays as detail ────────────────────────
    detail = {k: _clean(v) for k, v in ctx.items() if k not in consumed and v is not None}

    return NormalizedEntry(
        action=action,
        action_label=label,
        category=category,
        changes=changes,
        detail=detail,
    )


def display_value(value: Any) -> str | None:
    """Render a diff value for a human. None stays None so the UI can choose
    between "(empty)" and "not recorded" — this function must never decide that,
    because the two mean different things and only the caller knows which."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        # Enum-ish stored values must not reach a user as raw tokens. Note this
        # is NOT just about underscores: `stage` stores single words
        # ("developing", "qualifying") and `heat` stores "cold"/"warm", all of
        # which would otherwise render lowercase mid-sentence.
        #
        # Anything that looks like an address, domain, URL or path is left
        # exactly as typed — title-casing "a@b.com" or "acme.com/x" would be
        # corrupting real data, not tidying a code.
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
