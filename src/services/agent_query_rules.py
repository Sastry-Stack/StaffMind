"""The query vocabulary the composable read tools speak — ONE definition.

This is the whole point of the composable surface. The old pipeline path had a
second LLM planner inside the agent loop choosing between ten hard-coded query
shapes, and a prompt that described capabilities in English while the executor
implemented something else. Keeping the two honest needed a test that scraped
the executor's source for `svc_id ==` branches.

Here the JSON Schema the model is handed and the coercion the executor performs
are generated from the SAME table below. An argument that is not in it cannot be
advertised, and an argument that is advertised is coerced by the same entry that
advertised it. Drift is not policed — it is unavailable.

Pure: no DB, no session, no service imports at module scope, so the schema can
be built anywhere. The two things this table cannot know about itself — whether
every filter it names really exists on the service, and whether every group-by
it offers is really implemented — are pinned by `tests/test_agent_query_rules.py`
against the services' own definitions.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from src.core.exceptions import Validation

# The money ceilings are the ROUTERS' constants, imported rather than copied:
# they encode the NUMERIC(p,2) precision of the columns being compared, and a
# second copy would be a second thing to get wrong. Without a ceiling an
# oversized number reaches asyncpg and Postgres raises "numeric field overflow"
# from inside the query — a server error for what is really bad input.
from src.routers._filters import MONEY_MAX_14_2, MONEY_MAX_18_2


@dataclass(frozen=True)
class FilterSpec:
    """One filter, described once — for the model and for the executor."""

    kind: str  # enum | uuid | str | bool | int | money | date | datetime | text
    describe: str
    #: Enum class name + member values, for `kind="enum"`. Held as values rather
    #: than the class so this module stays import-free; the coercer resolves the
    #: class lazily.
    enum_path: str = ""
    choices: tuple[str, ...] = ()
    #: Whether the filter accepts several values (rendered as an array).
    multi: bool = False
    minimum: int | None = None
    maximum: int | None = None
    money_max: Decimal | None = None


@dataclass(frozen=True)
class EntitySpec:
    """One queryable entity.

    `group_by` and `sort` are READ OFF the service that implements them rather
    than restated here. They carry no description a human has to write, so a
    copy would be a pure restatement — and the kind that goes stale silently,
    advertising a breakdown the service would refuse.
    """

    label: str
    #: The citation kind for ONE record of this entity. The id in the cite is
    #: the record's own id, so the chip opens what it names (the D28 rule).
    cite_kind: str
    filters: dict[str, FilterSpec]
    #: "module:Class" of the scoped service that answers for this entity.
    service_path: str
    default_group_by: str | None
    #: What one row's `detail` line should say, in the reader's terms.
    row_hint: str = ""

    def service_cls(self) -> Any:
        """Resolved lazily: a service import at module scope would make this
        table unusable from anywhere the services are not already loaded."""
        import importlib

        mod_name, cls_name = self.service_path.split(":")
        return getattr(importlib.import_module(mod_name), cls_name)

    @property
    def group_by(self) -> tuple[str, ...]:
        """What this entity can be broken down by — EMPTY when its service has
        no `summarize()`. Accounts and contacts are listable but not yet
        groupable, and an empty tuple is how the executor comes to say that
        rather than pretending otherwise."""
        return tuple(sorted(getattr(self.service_cls(), "_SUMMARIZE_DIMENSIONS", {})))

    @property
    def sort(self) -> tuple[str, ...]:
        cls = self.service_cls()
        keys = set(getattr(cls, "_SORT_COLUMNS", {}))
        keys |= set(getattr(cls, "_SORT_EXPRESSIONS", ()))
        keys |= set(getattr(cls, "_SORT_JOINS", ()))
        return tuple(sorted(keys))


def _enum_values(path: str) -> tuple[str, ...]:
    """Member values of an enum named `module:Class`, read at import."""
    import importlib

    mod_name, cls_name = path.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return tuple(m.value for m in cls)


def _enum(path: str, describe: str) -> FilterSpec:
    return FilterSpec(
        kind="enum",
        describe=describe,
        enum_path=path,
        choices=_enum_values(path),
        multi=True,
    )


_OPP = "src.models.opportunity"
_LEAD = "src.models.lead"

OPPORTUNITY_FILTERS: dict[str, FilterSpec] = {
    "stage": _enum(f"{_OPP}:OppStage", "Pipeline stage. Several may be given."),
    "close_outcome": _enum(
        f"{_OPP}:CloseOutcome",
        "How a deal closed. Present ⇒ the deal is closed; absent ⇒ open deals "
        "are included too unless open_only is set.",
    ),
    "heat": _enum(f"{_OPP}:OppHeat", "Deal temperature."),
    "engagement_type": _enum(f"{_OPP}:EngagementType", "Engagement model."),
    "owner_user_id": FilterSpec(
        "uuid",
        "Deal owner(s), by user id, or the literal \"me\" for the person "
        "asking. USE \"me\" for any first-person question — \"my deals\", "
        "\"deals I own\", \"what am I working on\" — otherwise the answer "
        "covers everyone the asker can see and is not about them at all.",
        multi=True,
    ),
    "account_id": FilterSpec(
        "uuid", "Customer account(s), by id. Look an account up by name first.",
        multi=True,
    ),
    "service_offering_id": FilterSpec("uuid", "Service offering(s).", multi=True),
    "region_id": FilterSpec("uuid", "Region(s).", multi=True),
    "primary_contact_id": FilterSpec(
        "uuid",
        "The deal's PRIMARY contact(s), by id. Not \"any contact involved\" — a "
        "deal with no primary contact matches no value here.",
        multi=True,
    ),
    "has_promise": FilterSpec("bool", "Only deals carrying a promise to the plan."),
    "open_only": FilterSpec(
        "bool",
        "Restrict a stage filter to genuinely OPEN deals. A closed deal keeps "
        "the last open stage it held, so without this a stage filter also "
        "returns deals that have since closed.",
    ),
    "q": FilterSpec("text", "Free text over the deal name, short id and account name."),
    "close_from": FilterSpec(
        "date", "Expected close on/after this date (YYYY-MM-DD)."
    ),
    "close_to": FilterSpec(
        "date", "Expected close BEFORE this date — the upper bound is exclusive, "
        "so a quarter is [start, next start)."
    ),
    "outcome_from": FilterSpec(
        "datetime", "Actually decided on/after this date — the lens for "
        "'what did we win this quarter', which close_from does not answer."
    ),
    "outcome_to": FilterSpec("datetime", "Actually decided BEFORE this date."),
    # WHEN THE DEAL ENTERED THE BOOK — a third date lens, distinct from the two
    # above and easy to confuse with them. `close_*` is when it is expected to
    # land, `outcome_*` is when it was actually decided, and this is when it
    # was created. "Deals we opened in June" is this one.
    "date_from": FilterSpec("date", "CREATED on/after this date (YYYY-MM-DD) — "
                            "when the deal entered the pipeline, not when it "
                            "closes or closed."),
    "date_to": FilterSpec("date", "CREATED on/before this date — INCLUSIVE of "
                          "that whole day, unlike close_to / outcome_to above, "
                          "which are exclusive period boundaries. Same meaning "
                          "as the identical lead filter."),
    # PER-COLUMN text, from the header funnels. Kept distinct from `q` in the
    # model's vocabulary as well as in the service, because the difference is
    # exactly what a natural-language question turns on: "deals at Contoso"
    # wants the ACCOUNT column, and `q` would also return a deal merely NAMED
    # "Contoso migration" that belongs to somebody else.
    "name_contains": FilterSpec(
        "text", "Deal NAME contains this text (case-insensitive). Narrows the "
        "name column only — use q to search name, deal id and account at once."),
    "account_contains": FilterSpec(
        "text", "ACCOUNT name contains this text (case-insensitive). This is "
        "the filter for 'deals at <customer>'."),
    "tcv_min": FilterSpec(
        "money", "Expected value at least this much, INCLUSIVE, compared as "
        "stored with no currency conversion.", money_max=MONEY_MAX_14_2,
    ),
    "tcv_max": FilterSpec(
        "money", "Expected value at most this much, INCLUSIVE.",
        money_max=MONEY_MAX_14_2,
    ),
    "booked_min": FilterSpec(
        "money", "Closed amount at least this much. Implies a WON deal.",
        money_max=MONEY_MAX_14_2,
    ),
    "booked_max": FilterSpec(
        "money", "Closed amount at most this much. Implies a WON deal.",
        money_max=MONEY_MAX_14_2,
    ),
    "prob_min": FilterSpec(
        "int", "Probability at least this, 0-100. Closed deals are pinned to "
        "100 (won) and 0 (lost), so this alone is not a 'live deals' filter — "
        "add open_only.", minimum=0, maximum=100,
    ),
    "prob_max": FilterSpec("int", "Probability at most this, 0-100.", minimum=0, maximum=100),
}

LEAD_FILTERS: dict[str, FilterSpec] = {
    "status": _enum(f"{_LEAD}:LeadStatus", "Lead lifecycle status."),
    "mql_status": _enum(f"{_LEAD}:MqlStatus", "Marketing qualification."),
    "sql_status": _enum(f"{_LEAD}:SqlStatus", "Sales qualification."),
    "owner_user_id": FilterSpec(
        "uuid",
        "Lead owner(s), by user id, or the literal \"me\" for the person "
        "asking. USE \"me\" for \"my leads\" — without it the count is every "
        "lead in scope, which for a rep who owns none is the whole org.",
        multi=True,
    ),
    "source_channel": FilterSpec(
        "str", "Source channel code(s), e.g. webinar, referral.", multi=True
    ),
    "region_id": FilterSpec("uuid", "Region(s), by id or name.", multi=True),
    "primary_contact_id": FilterSpec(
        "uuid",
        "The lead's LINKED contact(s), by id. Only matches existing-account "
        "leads — most leads carry a person typed at capture instead, which "
        "`contact_contains` reaches.",
        multi=True,
    ),
    "contact_contains": FilterSpec(
        "str",
        "The person on the lead by name or email — whether they are a linked "
        "contact or were typed at capture. Prefer this over "
        "primary_contact_id when the user names a person.",
    ),
    "has_promise": FilterSpec("bool", "Only leads carrying a promise."),
    "q": FilterSpec(
        "text", "Free text over the lead subject, source, typed company name "
        "and account name."
    ),
    # PER-COLUMN text, from the header funnels — the narrow counterparts to `q`.
    "subject_contains": FilterSpec(
        "text", "Lead SUBJECT contains this text (case-insensitive). Narrows "
        "the subject column only, unlike q."),
    "account_contains": FilterSpec(
        "text", "Company / account contains this text. Matches BOTH a typed "
        "net-new company and a linked account, because a lead is one or the "
        "other and matching only one would hide half of them."),
    "account_id": FilterSpec(
        "uuid",
        "Specific account(s), by id. Matches ONLY leads against an existing "
        "account - a net-new-company lead carries a typed company name and no "
        "account id, so it cannot be any of them. Use account_contains to "
        "reach those.",
        multi=True,
    ),
    "date_from": FilterSpec("date", "Created on/after this date (YYYY-MM-DD)."),
    "date_to": FilterSpec("date", "Created on/before this date — INCLUSIVE, "
                          "unlike the opportunity close window."),
    "value_min": FilterSpec(
        "money", "Estimated value at least this much, INCLUSIVE.",
        money_max=MONEY_MAX_18_2,
    ),
    "value_max": FilterSpec(
        "money", "Estimated value at most this much, INCLUSIVE.",
        money_max=MONEY_MAX_18_2,
    ),
}

_ACCT = "src.models.account"

ACCOUNT_FILTERS: dict[str, FilterSpec] = {
    "q": FilterSpec("text", "Free text over the account name and its industry."),
    "status": _enum(f"{_ACCT}:AccountStatus", "Where the account stands with us."),
    "owner_user_id": FilterSpec(
        "uuid",
        "Account owner(s), by user id, by NAME, or the literal \"me\" for the "
        "person asking.",
        multi=True,
    ),
    "region_id": FilterSpec("uuid", "Region(s), by id or name.", multi=True),
    "date_from": FilterSpec("date", "Created on/after this date (YYYY-MM-DD)."),
    "date_to": FilterSpec("date", "Created on/before this date - INCLUSIVE."),
    "revenue_min": FilterSpec(
        "money", "Public revenue at least this much, INCLUSIVE.",
        money_max=MONEY_MAX_18_2,
    ),
    "revenue_max": FilterSpec(
        "money", "Public revenue at most this much, INCLUSIVE.",
        money_max=MONEY_MAX_18_2,
    ),
}

CONTACT_FILTERS: dict[str, FilterSpec] = {
    "account_id": FilterSpec(
        "uuid", "The customer they work for, by id or name.", multi=True
    ),
    "owner_user_id": FilterSpec(
        "uuid",
        "Contact owner(s), by user id, by NAME, or the literal \"me\".",
        multi=True,
    ),
    "q": FilterSpec("text", "Free text over the contact name, email and title."),
    "date_from": FilterSpec("date", "Created on/after this date (YYYY-MM-DD)."),
    "date_to": FilterSpec("date", "Created on/before this date - INCLUSIVE."),
}


ENTITIES: dict[str, EntitySpec] = {
    "opportunities": EntitySpec(
        label="deals",
        cite_kind="opportunity",
        filters=OPPORTUNITY_FILTERS,
        service_path="src.services.opportunity_service:OpportunityService",
        default_group_by="stage",
        row_hint="stage, value, expected close date and owner",
    ),
    "leads": EntitySpec(
        label="leads",
        cite_kind="lead",
        filters=LEAD_FILTERS,
        service_path="src.services.lead_service:LeadService",
        default_group_by="status",
        row_hint="status, qualification, estimated value and owner",
    ),
    "accounts": EntitySpec(
        label="accounts",
        cite_kind="account",
        filters=ACCOUNT_FILTERS,
        service_path="src.services.account_service:AccountService",
        default_group_by=None,
        row_hint="status, owner and region",
    ),
    "contacts": EntitySpec(
        label="contacts",
        cite_kind="contact",
        filters=CONTACT_FILTERS,
        service_path="src.services.contact_service:ContactService",
        default_group_by=None,
        row_hint="title, email and the customer they work for",
    ),
}

#: Hard ceiling on rows one `find_records` call may return. Not a silent cap:
#: the tool reports the true matching total alongside, so "20 of 312" is always
#: distinguishable from "20".
MAX_RECORDS = 50



# -- Turning a NAME into the id a filter needs -------------------------------
#
# Three of the uuid filters -- offering, region, owner -- name records the tool
# surface has no lookup for, so the model could not use them at all: it had an
# id-shaped hole and nothing that produced ids. It fell back to answering about
# everything, which reads as an answer to the question that was asked.
#
# Accounts are deliberately NOT matched here. `AccountService.dedup_check` is
# the canonical account matcher (trigram over `normalized_name`, per-org
# threshold, all three Iron-Rule-4 layers) and a second implementation of it
# would be the very defect rule 12 names. These three have no such matcher and
# no normalized column, and their candidate sets are small enough to rank in
# Python.

#: Worth ANSWERING ABOUT: a typo, not a different word. Calibrated against real
#: cases -- "Clud"/"Cloud" scores 0.889, "Integraton"/"Integration" 0.952,
#: "Managed Servcies"/"Managed Services" 0.938, while two unrelated offerings
#: score 0.125.
NAME_SUBSTITUTE_MIN = 0.80
#: Worth MENTIONING but not assuming. Below this a name resembles nothing.
NAME_MENTION_MIN = 0.60
#: How far ahead of the runner-up the winner must be, for the same reason the
#: account matcher has one: two names this close are a question, not a match.
NAME_MARGIN = 0.08


@dataclass(frozen=True)
class NameMatch:
    """What a typed name resolved to."""

    #: The record's id, when one was chosen confidently.
    id: str | None = None
    #: The record's real name, set ONLY when it differs from what was typed --
    #: so the caller can DECLARE the substitution instead of quietly swapping
    #: one record for another.
    substituted: str | None = None
    #: Names close enough to be meant, when no single one was. The caller asks;
    #: it never picks.
    ambiguous: tuple[str, ...] = ()


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def rank_name_matches(typed: str, candidates: Sequence[tuple[Any, str]]) -> NameMatch:
    """Resolve a typed name against (id, name) pairs. Pure: no DB, no session.

    The order is deliberate. An EXACT match wins outright and is never second
    guessed. Then containment, which is how people actually shorten a name
    ("Cloud" for "Cloud Migration") -- but only when exactly one candidate
    contains it, because "Data" containing both "Data Engineering" and
    "Database Services" is a question, not a match. Only then fuzzy matching,
    which exists for typos and nothing else.
    """
    from difflib import SequenceMatcher

    target = _norm(typed)
    if not target or not candidates:
        return NameMatch()

    pairs = [(cid, name, _norm(name)) for cid, name in candidates if name]

    exact = [(cid, name) for cid, name, norm in pairs if norm == target]
    if len(exact) == 1:
        return NameMatch(id=str(exact[0][0]))
    if len(exact) > 1:
        # Two records with the same name is a data problem, not a query one.
        return NameMatch(ambiguous=tuple(name for _, name in exact))

    contains = [(cid, name) for cid, name, norm in pairs if target in norm]
    if len(contains) == 1:
        return NameMatch(id=str(contains[0][0]), substituted=contains[0][1])
    if len(contains) > 1:
        return NameMatch(ambiguous=tuple(name for _, name in contains[:5]))

    scored = sorted(
        (
            (SequenceMatcher(None, target, norm).ratio(), cid, name)
            for cid, name, norm in pairs
        ),
        key=lambda t: -t[0],
    )
    near = [(score, cid, name) for score, cid, name in scored if score >= NAME_MENTION_MIN]
    if not near:
        return NameMatch()
    best_score, best_id, best_name = near[0]
    runner_up = near[1][0] if len(near) > 1 else 0.0
    if best_score >= NAME_SUBSTITUTE_MIN and best_score - runner_up >= NAME_MARGIN:
        return NameMatch(id=str(best_id), substituted=best_name)
    return NameMatch(ambiguous=tuple(name for _, _, name in near[:5]))

# ── Coercion ────────────────────────────────────────────────────────────────


def _as_list(value: Any) -> list[Any]:
    """A filter that accepts several values accepts one, a list, or a comma
    list — the model writes all three, and refusing two of them would cost an
    answer over punctuation."""
    if isinstance(value, list | tuple | set):
        return [v for v in value if v not in (None, "")]
    if isinstance(value, str) and "," in value:
        return [p.strip() for p in value.split(",") if p.strip()]
    return [value]


def _coerce_enum(spec: FilterSpec, name: str, value: Any) -> list[Any]:
    import importlib

    mod_name, cls_name = spec.enum_path.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    out = []
    for raw in _as_list(value):
        try:
            out.append(cls(str(raw).strip().lower()))
        except ValueError:
            raise Validation(
                f"{name}={raw!r} is not a value this field can take. "
                f"Choose from: {', '.join(spec.choices)}."
            ) from None
    return out


#: What the model writes when it means the person asking. Resolved to their
#: real id here, because a first-person question that loses its owner filter
#: does not fail — it answers about EVERYBODY and calls the result "yours".
_SELF_TOKENS = frozenset({"me", "mine", "myself", "self", "current_user"})


def _coerce_uuid(
    name: str, value: Any, *, actor_user_id: uuid.UUID | None = None
) -> list[uuid.UUID]:
    out = []
    for raw in _as_list(value):
        token = str(raw).strip()
        if token.lower() in _SELF_TOKENS:
            if actor_user_id is None:
                raise Validation(
                    f"{name}={raw!r} can only mean the person asking on a "
                    "filter that identifies them."
                )
            out.append(actor_user_id)
            continue
        try:
            out.append(uuid.UUID(token))
        except (ValueError, AttributeError, TypeError):
            raise Validation(
                f"{name}={raw!r} is not an id. Look the record up by name "
                "first and use the id from that result."
            ) from None
    return out


def _coerce_money(spec: FilterSpec, name: str, value: Any) -> Decimal:
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise Validation(f"{name}={value!r} is not an amount.") from None
    ceiling = spec.money_max or MONEY_MAX_18_2
    if abs(amount) > ceiling:
        raise Validation(
            f"{name}={value!r} is larger than this column can hold ({ceiling})."
        )
    return amount


def _coerce_date(name: str, value: Any) -> date:
    raw = str(value).strip()[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise Validation(
            f"{name}={value!r} is not a date. Use YYYY-MM-DD."
        ) from None


def _coerce_datetime(name: str, value: Any) -> datetime:
    """A date is accepted and read as midnight UTC. The column is an INSTANT,
    and handing a bare date to a timestamptz comparison is how a boundary quietly
    lands in the wrong day."""
    raw = str(value).strip()
    try:
        if len(raw) <= 10:
            return datetime.combine(date.fromisoformat(raw), datetime.min.time(), UTC)
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        raise Validation(
            f"{name}={value!r} is not a date or timestamp. Use YYYY-MM-DD."
        ) from None


_TRUE = {"true", "yes", "1", "y", "t"}
_FALSE = {"false", "no", "0", "n", "f"}


def _coerce_bool(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    token = str(value).strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    raise Validation(f"{name}={value!r} is not true or false.")


def _coerce_int(spec: FilterSpec, name: str, value: Any) -> int:
    try:
        n = int(str(value).strip())
    except (ValueError, TypeError):
        raise Validation(f"{name}={value!r} is not a whole number.") from None
    if spec.minimum is not None and n < spec.minimum:
        raise Validation(f"{name}={n} is below the minimum {spec.minimum}.")
    if spec.maximum is not None and n > spec.maximum:
        raise Validation(f"{name}={n} is above the maximum {spec.maximum}.")
    return n


def coerce_filters(
    entity: str, raw: Any, *, actor_user_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Turn the model's filter object into the service's real arguments.

    Every failure is a REFUSAL naming the field and its choices, never a
    silent drop. A dropped filter is the worst outcome available here: the
    query still runs, returns the whole population, and the answer describes it
    as though it were the narrow slice that was asked for.
    """
    spec = entity_spec(entity)
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, dict):
        raise Validation(
            f"filters must be an object of field → value, not {type(raw).__name__}."
        )
    out: dict[str, Any] = {}
    for name, value in raw.items():
        if value in (None, "", []):
            continue
        f = spec.filters.get(name)
        if f is None:
            raise Validation(
                f"{entity} cannot be filtered by {name!r}. Available filters: "
                f"{', '.join(sorted(spec.filters))}."
            )
        if f.kind == "enum":
            out[name] = _coerce_enum(f, name, value)
        elif f.kind == "uuid":
            out[name] = _coerce_uuid(name, value, actor_user_id=actor_user_id)
        elif f.kind == "str":
            out[name] = [str(v).strip() for v in _as_list(value)]
        elif f.kind == "text":
            out[name] = str(value).strip()
        elif f.kind == "bool":
            out[name] = _coerce_bool(name, value)
        elif f.kind == "int":
            out[name] = _coerce_int(f, name, value)
        elif f.kind == "money":
            out[name] = _coerce_money(f, name, value)
        elif f.kind == "date":
            # The lead service parses its own date bounds from strings (it has
            # to: they are local days turned into UTC instants). Validate the
            # shape here so a malformed date is refused rather than ignored,
            # then hand the string on unchanged.
            parsed = _coerce_date(name, value)
            out[name] = parsed if entity == "opportunities" else parsed.isoformat()
        elif f.kind == "datetime":
            out[name] = _coerce_datetime(name, value)
        else:  # pragma: no cover — unreachable while kinds are exhaustive
            raise Validation(f"{name}: unsupported filter kind {f.kind!r}.")
    return out


# ── Advertisement (the same table, as JSON Schema) ───────────────────────────

_JSON_LEAF = {
    "enum": {"type": "string"},
    "uuid": {"type": "string"},
    "str": {"type": "string"},
    "text": {"type": "string"},
    "bool": {"type": "boolean"},
    "int": {"type": "integer"},
    "money": {"type": "number"},
    "date": {"type": "string"},
    "datetime": {"type": "string"},
}


def _filter_property(f: FilterSpec) -> dict[str, Any]:
    leaf: dict[str, Any] = dict(_JSON_LEAF[f.kind])
    if f.choices:
        leaf["enum"] = list(f.choices)
    if f.kind in ("date", "datetime"):
        leaf["description"] = f.describe
        return leaf
    if f.kind == "int":
        if f.minimum is not None:
            leaf["minimum"] = f.minimum
        if f.maximum is not None:
            leaf["maximum"] = f.maximum
    if f.multi:
        return {
            "description": f.describe,
            "oneOf": [leaf, {"type": "array", "items": leaf}],
        }
    leaf["description"] = f.describe
    return leaf


def filters_schema(entity: str) -> dict[str, Any]:
    """The `filters` object for one entity, as JSON Schema."""
    spec = entity_spec(entity)
    return {
        "type": "object",
        "description": (
            f"Which {spec.label} to include. Omit for all of them. Every value "
            "is validated — an unknown field or an impossible value is refused, "
            "never ignored."
        ),
        "properties": {n: _filter_property(f) for n, f in spec.filters.items()},
        "additionalProperties": False,
    }


def entity_spec(entity: str) -> EntitySpec:
    spec = ENTITIES.get(str(entity or "").strip().lower())
    if spec is None:
        raise Validation(
            f"Unknown entity {entity!r}. Available: {', '.join(sorted(ENTITIES))}."
        )
    return spec


def entity_property() -> dict[str, Any]:
    return {
        "type": "string",
        "enum": sorted(ENTITIES),
        "description": "Which records to read.",
    }


def group_by_property() -> dict[str, Any]:
    """Every dimension EITHER entity can be grouped by, with the entity that
    owns each one named — the schema cannot express "these choices depend on
    that argument", so the description carries what the enum cannot, and the
    executor refuses a mismatch by name."""
    lines = "; ".join(
        f"{name}: {', '.join(spec.group_by)}" for name, spec in sorted(ENTITIES.items())
    )
    choices = sorted({g for spec in ENTITIES.values() for g in spec.group_by})
    return {
        "type": "string",
        "enum": choices,
        "description": f"What to break the numbers down by — {lines}.",
    }


def sort_property() -> dict[str, Any]:
    lines = "; ".join(
        f"{name}: {', '.join(spec.sort)}" for name, spec in sorted(ENTITIES.items())
    )
    choices = sorted({s for spec in ENTITIES.values() for s in spec.sort})
    return {
        "type": "string",
        "enum": choices,
        "description": f"Order the records by — {lines}.",
    }
def composable_filters_schema() -> dict[str, Any]:
    """The `filters` argument of the composable tools.

    `anyOf` rather than `oneOf`: several filters (a free-text `q`, an owner, a
    promise flag) are legitimate on BOTH entities, and `oneOf` demands exactly
    one branch match — so the shared filters would have been rejected as
    ambiguous by every validator in the chain. The executor resolves the entity
    from its own argument and refuses a filter the chosen entity does not have,
    by name.
    """
    return {
        "description": (
            "Which records to include. The available fields depend on `entity` "
            "— see each branch. Omit for everything in scope."
        ),
        "anyOf": [filters_schema(name) for name in sorted(ENTITIES)],
    }
